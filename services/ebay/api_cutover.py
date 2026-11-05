from __future__ import annotations
from projects.seller_workspace.core.database import connect_database

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path

from projects.seller_workspace.core.database import DATABASE, sqlite3
from projects.seller_workspace.services.ebay.accounts import get_shop_connection
from projects.seller_workspace.services.ebay.api_migration import get_api_migration_state
from projects.seller_workspace.services.ebay.discovered_listings import get_discovered_listing
from projects.seller_workspace.services.ebay.review_queue import API_MIGRATION_SOURCE, list_review_items
from projects.seller_workspace.services.ebay.shop_mode import get_shop_integration_mode


class ApiCutoverError(ValueError):
    pass


@dataclass(frozen=True)
class CutoverCheck:
    code: str
    passed: bool
    detail: str
    blocking: bool = True

    def to_dict(self) -> dict:
        return {
            "code": self.code,
            "passed": self.passed,
            "blocking": self.blocking,
            "detail": self.detail,
        }


@dataclass(frozen=True)
class ApiCutoverDryRun:
    shop_id: int
    pilot_ebay_id: str
    allowed: bool
    before: dict
    after: dict
    changes: tuple[dict, ...]
    checks: tuple[CutoverCheck, ...]
    writes_performed: int = 0

    def to_dict(self) -> dict:
        return {
            "shopId": self.shop_id,
            "pilotEbayId": self.pilot_ebay_id,
            "allowed": self.allowed,
            "before": self.before,
            "after": self.after,
            "changes": list(self.changes),
            "checks": [check.to_dict() for check in self.checks],
            "writesPerformed": self.writes_performed,
        }


@dataclass(frozen=True)
class ApiCutoverPilot:
    shop_id: int
    ebay_id: str
    marketplace_id: str
    api_model: str
    status: str
    expected_quantity: int | None = None
    expected_price: str | None = None
    previous_max_updates_per_run: int = 1

    def to_dict(self) -> dict:
        return {
            "shopId": self.shop_id,
            "ebayId": self.ebay_id,
            "marketplaceId": self.marketplace_id,
            "apiModel": self.api_model,
            "status": self.status,
            "expectedQuantity": self.expected_quantity,
            "expectedPrice": self.expected_price,
            "previousMaxUpdatesPerRun": self.previous_max_updates_per_run,
        }


CUTOVER_PILOT_SCHEMA = """
CREATE TABLE IF NOT EXISTS ebayApiCutoverPilots (
    shopId INTEGER PRIMARY KEY,
    ebayId TEXT NOT NULL,
    marketplaceId TEXT NOT NULL,
    apiModel TEXT NOT NULL CHECK(apiModel IN ('trading', 'inventory')),
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK(status IN (
            'pending', 'awaiting_verification', 'verified', 'failed', 'rolled_back'
        )),
    expectedQuantity INTEGER,
    expectedPrice TEXT,
    submittedAt INTEGER,
    verifiedAt INTEGER,
    lastError TEXT,
    previousMaxUpdatesPerRun INTEGER NOT NULL DEFAULT 1,
    created INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    updated INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    FOREIGN KEY(shopId) REFERENCES shops(id)
);
"""


def initialize_cutover_pilot_table(database: str | Path = DATABASE) -> None:
    with connect_database(database) as conn:
        conn.executescript(CUTOVER_PILOT_SCHEMA)
        _ensure_column(
            conn,
            "ebayApiCutoverPilots",
            "previousMaxUpdatesPerRun",
            "INTEGER NOT NULL DEFAULT 1",
        )


def apply_api_cutover(
    shop_id: int,
    pilot_ebay_id: str,
    confirmation: str,
    *,
    database: str | Path = DATABASE,
) -> ApiCutoverPilot:
    """Atomically switch the local writer to API while gating it to one Item ID.

    This performs local configuration writes only. It never calls eBay and it
    keeps scheduled synchronization disabled until the pilot is verified.
    """

    expected_confirmation = f"CUTOVER-SHOP-{shop_id}-ITEM-{pilot_ebay_id}"
    if confirmation != expected_confirmation:
        raise ApiCutoverError(
            f"cutover requires confirmation {expected_confirmation}"
        )
    plan = build_api_cutover_dry_run(
        shop_id, pilot_ebay_id, database=database
    )
    failed = [check.code for check in plan.checks if check.blocking and not check.passed]
    if failed:
        raise ApiCutoverError(
            "cutover dry-run is blocked: " + ", ".join(failed)
        )
    listing = get_discovered_listing(shop_id, str(pilot_ebay_id), database=database)
    if listing is None:  # pragma: no cover - guaranteed by the dry-run
        raise ApiCutoverError("pilot listing disappeared after dry-run")
    initialize_cutover_pilot_table(database)
    with connect_database(database) as conn:
        conn.execute("BEGIN IMMEDIATE")
        account = conn.execute(
            """
            SELECT enabled, updateMode, maxUpdatesPerRun
            FROM shopEbayAccounts WHERE shopId=?
            """,
            (shop_id,),
        ).fetchone()
        migration = conn.execute(
            "SELECT state FROM ebayShopApiMigrations WHERE shopId=?",
            (shop_id,),
        ).fetchone()
        if (
            not account
            or account[:2] != (0, "csv")
            or not migration
            or migration[0] != "ready_for_cutover"
        ):
            raise ApiCutoverError("shop state changed after dry-run; generate a new plan")
        conn.execute(
            """
            UPDATE ebayShopIntegrationModes
            SET mode='api', updated=strftime('%s', 'now') WHERE shopId=?
            """,
            (shop_id,),
        )
        conn.execute(
            """
            UPDATE shopEbayAccounts
            SET enabled=1, updateMode='api', maxUpdatesPerRun=1,
                updated=strftime('%s', 'now')
            WHERE shopId=?
            """,
            (shop_id,),
        )
        conn.execute(
            """
            UPDATE ebayShopApiMigrations
            SET state='api', updated=strftime('%s', 'now') WHERE shopId=?
            """,
            (shop_id,),
        )
        if _table_exists(conn, "ebayAutomaticSyncSettings"):
            conn.execute(
                """
                UPDATE ebayAutomaticSyncSettings
                SET automaticPriceUpdateEnabled=0, nextDueAt=NULL,
                    updated=strftime('%s', 'now') WHERE shopId=?
                """,
                (shop_id,),
            )
        conn.execute(
            """
            INSERT INTO ebayApiCutoverPilots (
                shopId, ebayId, marketplaceId, apiModel, status,
                previousMaxUpdatesPerRun
            ) VALUES (?, ?, ?, ?, 'pending', ?)
            ON CONFLICT(shopId) DO UPDATE SET
                ebayId=excluded.ebayId, marketplaceId=excluded.marketplaceId,
                apiModel=excluded.apiModel, status='pending',
                expectedQuantity=NULL, expectedPrice=NULL, submittedAt=NULL,
                verifiedAt=NULL, lastError=NULL,
                previousMaxUpdatesPerRun=excluded.previousMaxUpdatesPerRun,
                updated=strftime('%s', 'now')
            """,
            (
                shop_id, str(pilot_ebay_id), listing.marketplace_id,
                listing.api_model, int(account[2]),
            ),
        )
        seed_reconciled_trading_routes(conn, shop_id)
        _seed_listing_sync_state(conn, shop_id)
    pilot = get_api_cutover_pilot(shop_id, database=database)
    if pilot is None:  # pragma: no cover - guarded by the transaction
        raise RuntimeError("cutover pilot was not persisted")
    return pilot


def get_api_cutover_pilot(
    shop_id: int, *, database: str | Path = DATABASE
) -> ApiCutoverPilot | None:
    with connect_database(database) as conn:
        if not _table_exists(conn, "ebayApiCutoverPilots"):
            return None
        row = conn.execute(
            """
            SELECT shopId, ebayId, marketplaceId, apiModel, status,
                   expectedQuantity, expectedPrice, previousMaxUpdatesPerRun
            FROM ebayApiCutoverPilots WHERE shopId=?
            """,
            (shop_id,),
        ).fetchone()
    if row is None:
        return None
    return ApiCutoverPilot(
        shop_id=int(row[0]), ebay_id=str(row[1]), marketplace_id=str(row[2]),
        api_model=str(row[3]), status=str(row[4]),
        expected_quantity=int(row[5]) if row[5] is not None else None,
        expected_price=str(row[6]) if row[6] is not None else None,
        previous_max_updates_per_run=int(row[7]),
    )


def rollback_api_cutover(
    shop_id: int,
    confirmation: str,
    *,
    database: str | Path = DATABASE,
) -> ApiCutoverPilot:
    """Atomically restore the manual CSV writer without making an eBay call."""

    pilot = get_api_cutover_pilot(shop_id, database=database)
    if pilot is None:
        raise ApiCutoverError(f"shop {shop_id} has no API cutover pilot")
    expected = f"ROLLBACK-SHOP-{shop_id}-ITEM-{pilot.ebay_id}"
    if confirmation != expected:
        raise ApiCutoverError(f"rollback requires confirmation {expected}")
    if pilot.status == "rolled_back":
        return pilot
    with connect_database(database) as conn:
        conn.execute("BEGIN IMMEDIATE")
        if _table_exists(conn, "ebayAutomaticSyncSettings"):
            automatic = conn.execute(
                """
                SELECT automaticPriceUpdateEnabled, lastStatus
                FROM ebayAutomaticSyncSettings WHERE shopId=?
                """,
                (shop_id,),
            ).fetchone()
            if automatic and (automatic[0] or automatic[1] == "running"):
                raise ApiCutoverError(
                    "disable automatic synchronization and wait for the active run"
                )
        cursor = conn.execute(
            """
            UPDATE shopEbayAccounts
            SET enabled=0, updateMode='csv', maxUpdatesPerRun=?,
                updated=strftime('%s', 'now')
            WHERE shopId=? AND enabled=1 AND updateMode='api'
            """,
            (pilot.previous_max_updates_per_run, shop_id),
        )
        if cursor.rowcount != 1:
            raise ApiCutoverError("shop API writer is not in the expected cutover state")
        conn.execute(
            """
            UPDATE ebayShopIntegrationModes
            SET mode='manual_csv', updated=strftime('%s', 'now') WHERE shopId=?
            """,
            (shop_id,),
        )
        conn.execute(
            """
            UPDATE ebayShopApiMigrations
            SET state='manual_csv', updated=strftime('%s', 'now') WHERE shopId=?
            """,
            (shop_id,),
        )
        conn.execute(
            """
            UPDATE ebayApiCutoverPilots
            SET status='rolled_back', updated=strftime('%s', 'now')
            WHERE shopId=?
            """,
            (shop_id,),
        )
    rolled_back = get_api_cutover_pilot(shop_id, database=database)
    if rolled_back is None:  # pragma: no cover
        raise RuntimeError("cutover rollback state disappeared")
    return rolled_back


def enforce_api_cutover_pilot(
    shop_id: int,
    rows,
    *,
    database: str | Path = DATABASE,
):
    """Allow exactly the selected pilot once; block all writes while verifying."""

    values = list(rows or [])
    with connect_database(database) as conn:
        if not _table_exists(conn, "ebayApiCutoverPilots"):
            return values
    pilot = get_api_cutover_pilot(shop_id, database=database)
    if pilot is None or pilot.status in {"verified", "rolled_back"}:
        return values
    if pilot.status == "awaiting_verification":
        raise ApiCutoverError(
            f"shop {shop_id} pilot {pilot.ebay_id} is awaiting remote verification"
        )
    if pilot.status != "pending":
        raise ApiCutoverError(
            f"shop {shop_id} cutover pilot is {pilot.status}; API writes are blocked"
        )
    item_ids = [str(row[1]) for row in values]
    if item_ids != [pilot.ebay_id]:
        raise ApiCutoverError(
            f"first API run is restricted to pilot Item ID {pilot.ebay_id}"
        )
    return values


def mark_cutover_pilot_submitted(
    shop_id: int,
    ebay_id: str,
    quantity: int,
    price,
    *,
    database: str | Path = DATABASE,
) -> None:
    initialize_cutover_pilot_table(database)
    with connect_database(database) as conn:
        cursor = conn.execute(
            """
            UPDATE ebayApiCutoverPilots
            SET status='awaiting_verification', expectedQuantity=?,
                expectedPrice=?, submittedAt=strftime('%s', 'now'),
                updated=strftime('%s', 'now')
            WHERE shopId=? AND ebayId=? AND status='pending'
            """,
            (int(quantity), str(price), shop_id, str(ebay_id)),
        )
    if cursor.rowcount != 1:
        raise ApiCutoverError("unable to mark the cutover pilot as submitted")


def build_api_cutover_dry_run(
    shop_id: int,
    pilot_ebay_id: str,
    *,
    database: str | Path = DATABASE,
) -> ApiCutoverDryRun:
    """Describe a one-listing CSV-to-API cutover without changing local or eBay state.

    Inputs: one internal shop ID and one existing eBay Item ID selected by the
    operator. Output: before/after snapshots, exact intended local changes and
    blocking checks. This function performs no eBay request and no database write.
    """

    if shop_id <= 0:
        raise ApiCutoverError("shop_id must be greater than zero")
    normalized_item_id = str(pilot_ebay_id).strip()
    if not normalized_item_id.isdigit():
        raise ApiCutoverError("pilot_ebay_id must be numeric")

    migration = get_api_migration_state(shop_id, database=database)
    connection = get_shop_connection(shop_id, database=str(database))
    mode = get_shop_integration_mode(
        shop_id,
        has_oauth_connection=connection is not None,
        database=database,
    )
    listing = get_discovered_listing(
        shop_id, normalized_item_id, database=database
    )
    _, blocking_review_count = list_review_items(
        shop_id,
        source=API_MIGRATION_SOURCE,
        status="open",
        limit=1,
        database=database,
    )
    automatic_enabled = _automatic_sync_enabled(shop_id, database)

    checks = (
        CutoverCheck(
            "migration_ready",
            migration.state == "ready_for_cutover",
            f"migration state is {migration.state}",
        ),
        CutoverCheck(
            "oauth_connected",
            connection is not None,
            "seller OAuth account is connected" if connection else
            "seller OAuth account is not connected",
        ),
        CutoverCheck(
            "api_writer_disabled",
            bool(connection and not connection.enabled),
            "API writer is disabled before cutover" if connection and not connection.enabled
            else "API writer must be disabled before cutover",
        ),
        CutoverCheck(
            "csv_writer_active",
            mode.mode == "manual_csv" and bool(
                connection and connection.update_mode == "csv"
            ),
            f"current integration/update mode is {mode.mode}/"
            f"{connection.update_mode if connection else 'none'}",
        ),
        CutoverCheck(
            "review_clear",
            blocking_review_count == 0,
            f"{blocking_review_count} open migration Review item(s)",
        ),
        CutoverCheck(
            "pilot_reconciled",
            bool(listing and listing.seen_via_csv and listing.seen_via_api),
            "pilot was observed through CSV and API" if listing and
            listing.seen_via_csv and listing.seen_via_api else
            "pilot must be observed through CSV and API",
        ),
        CutoverCheck(
            "pilot_route_safe",
            bool(
                listing
                and listing.remote_state == "active"
                and listing.link_status != "conflict"
                and listing.marketplace_id != "EBAY_UNKNOWN"
                and listing.api_model in {"trading", "inventory"}
            ),
            _pilot_route_detail(listing),
        ),
        CutoverCheck(
            "automatic_sync_paused",
            not automatic_enabled,
            "automatic synchronization remains disabled for the pilot",
        ),
    )
    allowed = all(check.passed for check in checks if check.blocking)
    before = {
        "integrationMode": mode.mode,
        "migrationState": migration.state,
        "apiEnabled": bool(connection and connection.enabled),
        "updateMode": connection.update_mode if connection else None,
        "maxUpdatesPerRun": connection.max_updates_per_run if connection else None,
        "automaticSyncEnabled": automatic_enabled,
        "csvExportAvailable": True,
    }
    after = {
        "integrationMode": "api",
        "migrationState": "api",
        "apiEnabled": True,
        "updateMode": "api",
        "maxUpdatesPerRun": 1,
        "automaticSyncEnabled": False,
        "csvExportAvailable": True,
        "firstRunItemIds": [normalized_item_id],
    }
    changes = tuple(
        _change(table, field, before_value, after_value)
        for table, field, before_value, after_value in (
            (
                "ebayShopIntegrationModes", "mode",
                before["integrationMode"], after["integrationMode"],
            ),
            (
                "ebayShopApiMigrations", "state",
                before["migrationState"], after["migrationState"],
            ),
            (
                "shopEbayAccounts", "enabled",
                before["apiEnabled"], after["apiEnabled"],
            ),
            (
                "shopEbayAccounts", "updateMode",
                before["updateMode"], after["updateMode"],
            ),
            (
                "shopEbayAccounts", "maxUpdatesPerRun",
                before["maxUpdatesPerRun"], after["maxUpdatesPerRun"],
            ),
        )
        if before_value != after_value
    )
    return ApiCutoverDryRun(
        shop_id=shop_id,
        pilot_ebay_id=normalized_item_id,
        allowed=allowed,
        before=before,
        after=after,
        changes=changes,
        checks=checks,
    )


def _automatic_sync_enabled(shop_id: int, database: str | Path) -> bool:
    with connect_database(database) as conn:
        table = conn.execute(
            """
            SELECT 1 FROM sqlite_master
            WHERE type='table' AND name='ebayAutomaticSyncSettings'
            """
        ).fetchone()
        if table is None:
            return False
        row = conn.execute(
            """
            SELECT automaticPriceUpdateEnabled
            FROM ebayAutomaticSyncSettings WHERE shopId=?
            """,
            (shop_id,),
        ).fetchone()
    return bool(row and row[0])


def _pilot_route_detail(listing) -> str:
    if listing is None:
        return "pilot Item ID is absent from the unified listing catalog"
    return (
        f"marketplace={listing.marketplace_id}, apiModel={listing.api_model}, "
        f"remoteState={listing.remote_state}, linkStatus={listing.link_status}"
    )


def _change(table: str, field: str, before, after) -> dict:
    return {"table": table, "field": field, "before": before, "after": after}


def _table_exists(conn, table: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone() is not None


def _ensure_column(conn, table: str, column: str, definition: str) -> None:
    columns = {str(row[1]) for row in conn.execute(f"PRAGMA table_info({table})")}
    if column not in columns:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def _seed_listing_sync_state(conn, shop_id: int) -> int:
    """Record the reconciled remote baseline without creating Activity events."""

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS ebayListingSyncState (
            shopId INTEGER NOT NULL,
            ebayId TEXT NOT NULL,
            quantity INTEGER NOT NULL,
            price TEXT NOT NULL,
            lastSyncedAt INTEGER NOT NULL,
            created INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
            updated INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
            PRIMARY KEY (shopId, ebayId),
            FOREIGN KEY (shopId) REFERENCES shops(id)
        )
        """
    )
    if not _table_exists(conn, "ebayDiscoveredListings"):
        return 0
    rows = conn.execute(
        """
        SELECT ebayId, availableQuantity, currentPrice,
               COALESCE(lastSeenApiAt, strftime('%s', 'now'))
        FROM ebayDiscoveredListings
        WHERE shopId=? AND seenViaApi=1 AND seenViaCsv=1
          AND remoteState='active' AND linkStatus='linked'
          AND marketplaceId IN ('EBAY_DE', 'EBAY_FR', 'EBAY_GB', 'EBAY_US')
          AND availableQuantity IS NOT NULL AND currentPrice IS NOT NULL
        """,
        (shop_id,),
    ).fetchall()
    values = []
    for ebay_id, quantity, price, observed_at in rows:
        try:
            canonical_price = format(
                Decimal(str(price)).quantize(Decimal("0.01")), "f"
            )
        except (InvalidOperation, ValueError):
            continue
        values.append(
            (shop_id, str(ebay_id), int(quantity), canonical_price, int(observed_at))
        )
    conn.executemany(
        """
        INSERT INTO ebayListingSyncState (
            shopId, ebayId, quantity, price, lastSyncedAt
        ) VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(shopId, ebayId) DO UPDATE SET
            quantity=excluded.quantity, price=excluded.price,
            lastSyncedAt=excluded.lastSyncedAt, updated=strftime('%s', 'now')
        """,
        values,
    )
    return len(values)


def seed_reconciled_trading_routes(conn, shop_id: int) -> int:
    """Persist unambiguous Trading routes discovered during reconciliation."""

    if not _table_exists(conn, "ebayDiscoveredListings"):
        return 0
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS ebayListingRoutes (
            shopId INTEGER NOT NULL,
            ebayId TEXT NOT NULL,
            ebayAccountId INTEGER,
            marketplaceId TEXT NOT NULL,
            apiModel TEXT NOT NULL CHECK(apiModel IN ('trading', 'inventory')),
            offerId TEXT,
            sku TEXT,
            created INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
            updated INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
            PRIMARY KEY (shopId, ebayId),
            CHECK(apiModel = 'trading' OR (offerId IS NOT NULL AND sku IS NOT NULL))
        );
        """
    )
    before = conn.total_changes
    conn.execute(
        """
        INSERT INTO ebayListingRoutes (
            shopId, ebayId, ebayAccountId, marketplaceId, apiModel, sku
        )
        SELECT shopId, ebayId, ebayAccountId, marketplaceId, 'trading',
               NULLIF(sku, '')
        FROM ebayDiscoveredListings
        WHERE shopId=? AND seenViaApi=1 AND seenViaCsv=1
          AND remoteState='active' AND linkStatus='linked'
          AND apiModel='trading'
          AND marketplaceId IN ('EBAY_DE', 'EBAY_FR', 'EBAY_GB', 'EBAY_US')
        ON CONFLICT(shopId, ebayId) DO UPDATE SET
            ebayAccountId=excluded.ebayAccountId,
            marketplaceId=excluded.marketplaceId,
            sku=COALESCE(excluded.sku, ebayListingRoutes.sku),
            updated=strftime('%s', 'now')
        WHERE ebayListingRoutes.apiModel='trading'
        """,
        (shop_id,),
    )
    return conn.total_changes - before
