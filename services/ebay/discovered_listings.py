from __future__ import annotations

import json
import time
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from projects.seller_workspace.core.database import DATABASE, connect_database, sqlite3

MARKETPLACES = {
    "EBAY_AU",
    "EBAY_FR",
    "EBAY_DE",
    "EBAY_GB",
    "EBAY_US",
    "EBAY_UNKNOWN",
}
CHANNELS = {"api", "seller_hub_csv"}
API_MODELS = {"unknown", "trading", "inventory"}
REMOTE_STATES = {"active", "ended", "unknown"}
LINK_STATUSES = {"linked", "untracked", "conflict", "ignored"}


class DiscoveredListingError(ValueError):
    pass


@dataclass(frozen=True)
class ReconciledListingLinks:
    linked: int = 0
    untracked: int = 0
    conflicts: int = 0
    unchanged: int = 0


@dataclass(frozen=True)
class DiscoveredListingObservation:
    shop_id: int
    marketplace_id: str
    ebay_id: str
    channel: str
    title: str = ""
    sku: str = ""
    available_quantity: int | None = None
    listing_format: str = ""
    currency: str = ""
    current_price: Decimal | str | None = None
    category_name: str = ""
    category_id: str = ""
    image_url: str = ""
    ebay_account_id: int | None = None
    api_model: str = "unknown"
    remote_state: str = "active"
    product_id: int | None = None
    force_conflict: bool = False
    raw: dict | None = None


@dataclass(frozen=True)
class DiscoveredListing:
    shop_id: int
    marketplace_id: str
    ebay_id: str
    title: str
    sku: str
    available_quantity: int | None
    listing_format: str
    currency: str
    current_price: str | None
    category_name: str
    category_id: str
    ebay_account_id: int | None
    api_model: str
    remote_state: str
    product_id: int | None
    link_status: str
    seen_via_api: bool
    seen_via_csv: bool
    last_seen_api_at: int | None
    last_seen_csv_at: int | None
    updated_at: int
    conflict: dict | None = None
    image_url: str = ""
    created_at: int = 0

    def to_dict(self) -> dict:
        return {
            "shopId": self.shop_id,
            "marketplaceId": self.marketplace_id,
            "ebayId": self.ebay_id,
            "title": self.title,
            "sku": self.sku,
            "availableQuantity": self.available_quantity,
            "format": self.listing_format,
            "currency": self.currency,
            "currentPrice": self.current_price,
            "categoryName": self.category_name,
            "categoryId": self.category_id,
            "imageUrl": self.image_url,
            "ebayAccountId": self.ebay_account_id,
            "apiModel": self.api_model,
            "remoteState": self.remote_state,
            "productId": self.product_id,
            "linkStatus": self.link_status,
            "seenViaApi": self.seen_via_api,
            "seenViaCsv": self.seen_via_csv,
            "lastSeenApiAt": self.last_seen_api_at,
            "lastSeenCsvAt": self.last_seen_csv_at,
            "updatedAt": self.updated_at,
            "createdAt": self.created_at or None,
            "conflict": self.conflict,
        }


DISCOVERED_LISTINGS_SCHEMA = """
CREATE TABLE IF NOT EXISTS ebayDiscoveredListings (
    shopId INTEGER NOT NULL,
    ebayId TEXT NOT NULL,
    marketplaceId TEXT NOT NULL,
    ebayAccountId INTEGER,
    title TEXT NOT NULL DEFAULT '',
    sku TEXT NOT NULL DEFAULT '',
    availableQuantity INTEGER,
    listingFormat TEXT NOT NULL DEFAULT '',
    currency TEXT NOT NULL DEFAULT '',
    currentPrice TEXT,
    categoryName TEXT NOT NULL DEFAULT '',
    categoryId TEXT NOT NULL DEFAULT '',
    imageUrl TEXT NOT NULL DEFAULT '',
    apiModel TEXT NOT NULL DEFAULT 'unknown'
        CHECK(apiModel IN ('unknown', 'trading', 'inventory')),
    remoteState TEXT NOT NULL DEFAULT 'unknown'
        CHECK(remoteState IN ('active', 'ended', 'unknown')),
    productId INTEGER,
    linkStatus TEXT NOT NULL DEFAULT 'untracked'
        CHECK(linkStatus IN ('linked', 'untracked', 'conflict', 'ignored')),
    seenViaApi INTEGER NOT NULL DEFAULT 0 CHECK(seenViaApi IN (0, 1)),
    seenViaCsv INTEGER NOT NULL DEFAULT 0 CHECK(seenViaCsv IN (0, 1)),
    lastSeenApiAt INTEGER,
    lastSeenCsvAt INTEGER,
    rawApiJson TEXT,
    rawCsvJson TEXT,
    conflictJson TEXT,
    created INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    updated INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    PRIMARY KEY(shopId, ebayId),
    FOREIGN KEY(shopId) REFERENCES shops(id)
);
CREATE INDEX IF NOT EXISTS idx_ebayDiscoveredListings_filter
    ON ebayDiscoveredListings(shopId, marketplaceId, linkStatus, remoteState);
CREATE INDEX IF NOT EXISTS idx_ebayDiscoveredListings_product
    ON ebayDiscoveredListings(shopId, productId);
"""


def initialize_discovered_listings_table(database: str | Path = DATABASE) -> None:
    with connect_database(database) as conn:
        conn.executescript(DISCOVERED_LISTINGS_SCHEMA)
        columns = {
            str(row[1])
            for row in conn.execute("PRAGMA table_info(ebayDiscoveredListings)").fetchall()
        }
        if "imageUrl" not in columns:
            conn.execute(
                "ALTER TABLE ebayDiscoveredListings "
                "ADD COLUMN imageUrl TEXT NOT NULL DEFAULT ''"
            )


def _published_workflow_category_id(conn, shop_id: int, ebay_id: str) -> str:
    """Return the validated category for a listing published by this application.

    Inventory discovery does not expose a category.  The durable listing draft is
    therefore the authoritative local fallback, but only after its pending offer
    has acquired the matching live eBay listing ID.
    """

    try:
        row = conn.execute(
            """
            SELECT draft.currentSnapshotJson
            FROM ebayPendingReviewOffers AS pending
            JOIN ebayListingDrafts AS draft ON draft.id=pending.listingDraftId
            WHERE draft.shopId=?
              AND CAST(pending.listingId AS TEXT)=?
              AND pending.status IN ('PENDING_REVIEW', 'PUBLISHED_LIVE')
            ORDER BY pending.updated DESC
            LIMIT 1
            """,
            (int(shop_id), str(ebay_id)),
        ).fetchone()
    except sqlite3.OperationalError:
        return ""
    if row is None:
        return ""
    try:
        snapshot = json.loads(row[0]) if row[0] else {}
    except (TypeError, json.JSONDecodeError):
        return ""
    if not isinstance(snapshot, dict):
        return ""
    category = snapshot.get("category")
    if not isinstance(category, dict):
        return ""
    return str(category.get("selected_category_id") or "").strip()


def resolve_discovered_listing_category_id(
    shop_id: int,
    ebay_id: str,
    *,
    database: str | Path = DATABASE,
) -> str:
    """Resolve and persist a missing discovery category without calling eBay."""

    initialize_discovered_listings_table(database)
    with connect_database(database) as conn:
        row = conn.execute(
            "SELECT categoryId FROM ebayDiscoveredListings WHERE shopId=? AND ebayId=?",
            (int(shop_id), str(ebay_id)),
        ).fetchone()
        discovered = str(row[0] or "").strip() if row else ""
        if discovered:
            return discovered
        category_id = _published_workflow_category_id(conn, shop_id, ebay_id)
        if category_id and row is not None:
            conn.execute(
                """
                UPDATE ebayDiscoveredListings
                SET categoryId=?, updated=strftime('%s', 'now')
                WHERE shopId=? AND ebayId=? AND trim(COALESCE(categoryId, ''))=''
                """,
                (category_id, int(shop_id), str(ebay_id)),
            )
        return category_id


def purge_ended_listing_references(
    shop_id: int,
    ebay_id: str,
    *,
    protection_reason: str = "remote_ended_or_missing",
    database: str | Path = DATABASE,
) -> dict:
    """Remove operational references and retain a durable ended-item tombstone."""

    item_id = str(ebay_id).strip()
    if int(shop_id) <= 0 or not item_id.isdigit():
        raise DiscoveredListingError("shop_id and numeric ebay_id are required")
    deleted: dict[str, int] = {}
    product_ids: list[int] = []
    with connect_database(database) as conn:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "listings" in tables:
            product_ids = [
                int(row[0])
                for row in conn.execute(
                    "SELECT DISTINCT productId FROM listings WHERE shopId=? AND CAST(ebayId AS TEXT)=?",
                    (int(shop_id), item_id),
                ).fetchall()
                if row[0] is not None
            ]
        for table in (
            "listings",
            "ebayListingRoutes",
            "ebayDiscoveredListings",
            "ebayListingSyncState",
            "ebayListingCompliance",
            "ebayListingAdvertisingRates",
            "ebayConfirmedListingAssociations",
            "ebayListingRegenerations",
            "ebayManualListings",
        ):
            if table not in tables:
                continue
            cursor = conn.execute(
                f"DELETE FROM {table} WHERE shopId=? AND CAST(ebayId AS TEXT)=?",
                (int(shop_id), item_id),
            )
            deleted[table] = max(0, int(cursor.rowcount))
        if "ebayListingDrafts" in tables:
            cursor = conn.execute(
                "UPDATE ebayListingDrafts SET targetEbayId=NULL, updated=strftime('%s','now') "
                "WHERE shopId=? AND targetEbayId=?",
                (int(shop_id), item_id),
            )
            deleted["ebayListingDrafts.targetEbayId"] = max(0, int(cursor.rowcount))
        if "ebayActivityEvents" in tables:
            cursor = conn.execute(
                """DELETE FROM ebayActivityEvents
                   WHERE shopId=? AND source IN ('supplier_scrape','initial_supplier_scrape')
                     AND json_valid(detailsJson)
                     AND json_extract(detailsJson, '$.ebayId')=?""",
                (int(shop_id), item_id),
            )
            deleted["supplierScrapeAuditEvents"] = max(0, int(cursor.rowcount))
        if product_ids and "ebayInitialScrapeRequests" in tables:
            placeholders = ",".join("?" for _ in product_ids)
            cursor = conn.execute(
                f"""DELETE FROM ebayInitialScrapeRequests
                    WHERE shopId=? AND productId IN ({placeholders})
                      AND NOT EXISTS (
                          SELECT 1 FROM listings listing
                          WHERE listing.shopId=ebayInitialScrapeRequests.shopId
                            AND listing.productId=ebayInitialScrapeRequests.productId
                      )""",
                (int(shop_id), *product_ids),
            )
            deleted["ebayInitialScrapeRequests"] = max(0, int(cursor.rowcount))
    # Never delete the isolation marker with the operational rows. Without
    # this tombstone, an obsolete importer can recreate an ended Item ID and
    # put it back into automatic synchronization.
    from projects.seller_workspace.services.ebay.listing_protection import protect_listing

    protect_listing(
        int(shop_id),
        item_id,
        protection_reason,
        source="seller_listing_audit",
        details={"operationalReferencesPurged": True},
        database=database,
    )
    return {"ebayId": item_id, "productIds": product_ids, "deleted": deleted}


def reconcile_discovered_listing_links(
    shop_id: int,
    *,
    reconciled_at: int | None = None,
    database: str | Path = DATABASE,
) -> ReconciledListingLinks:
    """Project the historical product/listing mapping into discovered listings.

    ``products`` and ``listings`` remain authoritative. This function performs
    no supplier-specific processing and no eBay network call. Ignored and
    pre-existing conflict rows are deliberately left untouched.
    """

    if int(shop_id) <= 0:
        raise DiscoveredListingError("shop_id must be a positive integer")
    initialize_discovered_listings_table(database)
    timestamp = int(time.time()) if reconciled_at is None else int(reconciled_at)
    counts = {"linked": 0, "untracked": 0, "conflicts": 0, "unchanged": 0}
    with connect_database(database) as conn:
        mappings: dict[str, set[int]] = {}
        try:
            rows = conn.execute(
                """
                SELECT CAST(ebayId AS TEXT), productId
                FROM listings
                WHERE shopId=? AND ebayId IS NOT NULL
                  AND TRIM(CAST(ebayId AS TEXT)) <> ''
                """,
                (int(shop_id),),
            ).fetchall()
        except sqlite3.OperationalError:
            rows = []
        for ebay_id, product_id in rows:
            if product_id is not None:
                mappings.setdefault(str(ebay_id), set()).add(int(product_id))

        discovered = conn.execute(
            """
            SELECT ebayId, productId, linkStatus
            FROM ebayDiscoveredListings
            WHERE shopId=?
            """,
            (int(shop_id),),
        ).fetchall()
        for ebay_id, current_product_id, current_status in discovered:
            if current_status in {"ignored", "conflict"}:
                counts["unchanged"] += 1
                continue
            product_ids = mappings.get(str(ebay_id), set())
            if len(product_ids) > 1:
                conflict = json.dumps(
                    {
                        "reason": "duplicate_historical_mapping",
                        "productIds": sorted(product_ids),
                        "reconciledAt": timestamp,
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                )
                conn.execute(
                    """
                    UPDATE ebayDiscoveredListings
                    SET productId=NULL, linkStatus='conflict', conflictJson=?, updated=?
                    WHERE shopId=? AND ebayId=?
                    """,
                    (conflict, timestamp, int(shop_id), str(ebay_id)),
                )
                counts["conflicts"] += 1
                continue
            product_id = next(iter(product_ids), None)
            status = "linked" if product_id is not None else "untracked"
            if current_product_id == product_id and current_status == status:
                counts["unchanged"] += 1
                continue
            conn.execute(
                """
                UPDATE ebayDiscoveredListings
                SET productId=?, linkStatus=?, conflictJson=NULL, updated=?
                WHERE shopId=? AND ebayId=?
                """,
                (product_id, status, timestamp, int(shop_id), str(ebay_id)),
            )
            counts[status] += 1
    from projects.seller_workspace.services.ebay.listing_series import (
        initialize_listing_series_schema,
        register_listing_series_member,
    )

    initialize_listing_series_schema(database)
    with connect_database(database) as conn:
        linked_rows = conn.execute(
            """
            SELECT discovered.ebayId, discovered.productId,
                   discovered.marketplaceId, discovered.created,
                   CASE WHEN discovered.remoteState='ended'
                        THEN discovered.updated ELSE NULL END
            FROM ebayDiscoveredListings discovered
            LEFT JOIN ebayListingSeriesMembers member
              ON member.shopId=discovered.shopId
             AND member.ebayId=discovered.ebayId
            WHERE discovered.shopId=?
              AND discovered.productId IS NOT NULL
              AND discovered.linkStatus='linked'
              AND (
                  member.ebayId IS NULL
                  OR member.productId IS NOT discovered.productId
                  OR member.marketplaceId<>discovered.marketplaceId
                  OR (discovered.remoteState='ended' AND member.endedAt IS NULL)
              )
            """,
            (int(shop_id),),
        ).fetchall()
    for ebay_id, product_id, marketplace_id, started_at, ended_at in linked_rows:
        register_listing_series_member(
            int(shop_id),
            str(ebay_id),
            product_id=int(product_id),
            marketplace_id=str(marketplace_id or "EBAY_UNKNOWN"),
            relation_reason="association",
            started_at=started_at,
            ended_at=ended_at,
            database=database,
            _schema_initialized=True,
        )
    return ReconciledListingLinks(**counts)


def get_custom_label_candidates(
    shop_id: int,
    custom_labels,
    *,
    database: str | Path = DATABASE,
) -> dict[str, dict]:
    """Return safe, unique product suggestions for exact Custom Label matches.

    Suggestions are restricted to products in the shop's existing catalogs and
    exclude products already linked to another listing for that shop. Returning
    a candidate never creates an association.
    """

    if int(shop_id) <= 0:
        raise DiscoveredListingError("shop_id must be a positive integer")
    labels = sorted({str(value).strip() for value in custom_labels if isinstance(value, str) and str(value).strip()})
    if not labels:
        return {}
    placeholders = ",".join("?" for _ in labels)
    try:
        with connect_database(database) as conn:
            rows = conn.execute(
                f"""
                SELECT product.reference, product.id, product.title, product.url
                FROM products product
                JOIN catalogProduct catalogProduct
                  ON catalogProduct.productId = product.id
                JOIN catalogs catalog ON catalog.id = catalogProduct.catalogId
                WHERE catalog.shopId = ?
                  AND product.reference IN ({placeholders})
                  AND NOT EXISTS (
                      SELECT 1 FROM listings listing
                      WHERE listing.shopId = ? AND listing.productId = product.id
                  )
                ORDER BY product.id
                """,
                (int(shop_id), *labels, int(shop_id)),
            ).fetchall()
    except sqlite3.OperationalError:
        return {}
    grouped: dict[str, list[tuple]] = {}
    for row in rows:
        grouped.setdefault(str(row[0]), []).append(row)
    return {
        reference: {
            "kind": "custom_label_exact",
            "customLabel": reference,
            "productId": int(matches[0][1]),
            "reference": reference,
            "title": str(matches[0][2] or ""),
            "sourceUrl": str(matches[0][3] or ""),
            "requiresConfirmation": True,
        }
        for reference, matches in grouped.items()
        if len({int(row[1]) for row in matches}) == 1
    }


def upsert_discovered_listing(
    observation: DiscoveredListingObservation,
    *,
    observed_at: int | None = None,
    database: str | Path = DATABASE,
) -> DiscoveredListing:
    _validate_observation(observation)
    initialize_discovered_listings_table(database)
    timestamp = int(time.time()) if observed_at is None else int(observed_at)
    price = _price_text(observation.current_price)
    with connect_database(database) as conn:
        existing = conn.execute(
            """
            SELECT marketplaceId, ebayAccountId, title, sku, availableQuantity,
                   listingFormat, currency, currentPrice, categoryName, categoryId,
                   apiModel, remoteState, productId, linkStatus, imageUrl
            FROM ebayDiscoveredListings WHERE shopId=? AND ebayId=?
            """,
            (observation.shop_id, observation.ebay_id),
        ).fetchone()
        product_id = observation.product_id
        if product_id is None:
            product_id = _existing_product_id(conn, observation.shop_id, observation.ebay_id)
        stored_marketplace = str(existing[0]) if existing else ""
        observed_marketplace = observation.marketplace_id
        marketplace_conflict = bool(
            existing
            and stored_marketplace != observed_marketplace
            and stored_marketplace != "EBAY_UNKNOWN"
            and observed_marketplace != "EBAY_UNKNOWN"
        )
        conflict = None
        if marketplace_conflict or observation.force_conflict:
            conflict = {
                "reason": ("marketplace_mismatch" if marketplace_conflict else "remote_route_inconsistent"),
                "storedMarketplaceId": str(existing[0]) if existing else None,
                "observedMarketplaceId": observation.marketplace_id,
                "channel": observation.channel,
                "observedAt": timestamp,
            }
        link_status = _link_status(existing, product_id, conflict is not None)
        marketplace_id = (
            stored_marketplace
            if marketplace_conflict
            or (observed_marketplace == "EBAY_UNKNOWN" and stored_marketplace)
            else observed_marketplace
        )
        existing_values = existing or (None,) * 15
        workflow_category_id = ""
        if (
            not str(observation.category_id or "").strip()
            and not str(existing_values[9] or "").strip()
        ):
            workflow_category_id = _published_workflow_category_id(
                conn, observation.shop_id, observation.ebay_id
            )
        remote_state = observation.remote_state
        if remote_state == "active":
            protection_table = conn.execute(
                """
                SELECT 1 FROM sqlite_master
                WHERE type='table' AND name='ebayListingProtections'
                """
            ).fetchone()
            if protection_table:
                protection = conn.execute(
                    """
                    SELECT reason, detailsJson
                    FROM ebayListingProtections
                    WHERE shopId=? AND ebayId=?
                    """,
                    (observation.shop_id, observation.ebay_id),
                ).fetchone()
                if protection and protection[0] == "ebay_policy_violation":
                    try:
                        details = json.loads(protection[1] or "{}")
                    except (TypeError, ValueError):
                        details = {}
                    if (
                        isinstance(details, dict)
                        and details.get("restrictionSubstatus") == "removed"
                    ):
                        remote_state = "ended"

        values = {
            "account": observation.ebay_account_id or existing_values[1],
            "title": observation.title or existing_values[2] or "",
            "sku": observation.sku or existing_values[3] or "",
            "quantity": (
                observation.available_quantity if observation.available_quantity is not None else existing_values[4]
            ),
            "format": observation.listing_format or existing_values[5] or "",
            "currency": observation.currency or existing_values[6] or "",
            "price": price if price is not None else existing_values[7],
            "category_name": observation.category_name or existing_values[8] or "",
            "category_id": observation.category_id or existing_values[9] or workflow_category_id,
            "image_url": observation.image_url or existing_values[14] or "",
            "api_model": (
                observation.api_model if observation.api_model != "unknown" else existing_values[10] or "unknown"
            ),
            "remote_state": remote_state,
        }
        raw_json = json.dumps(observation.raw or {}, ensure_ascii=False, sort_keys=True)
        api_seen = timestamp if observation.channel == "api" else None
        csv_seen = timestamp if observation.channel == "seller_hub_csv" else None
        conn.execute(
            """
            INSERT INTO ebayDiscoveredListings (
                shopId, ebayId, marketplaceId, ebayAccountId, title, sku,
                availableQuantity, listingFormat, currency, currentPrice,
                categoryName, categoryId, imageUrl, apiModel, remoteState, productId,
                linkStatus, seenViaApi, seenViaCsv, lastSeenApiAt,
                lastSeenCsvAt, rawApiJson, rawCsvJson, conflictJson, updated, created
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(shopId, ebayId) DO UPDATE SET
                marketplaceId=excluded.marketplaceId,
                ebayAccountId=excluded.ebayAccountId,
                title=excluded.title, sku=excluded.sku,
                availableQuantity=excluded.availableQuantity,
                listingFormat=excluded.listingFormat, currency=excluded.currency,
                currentPrice=excluded.currentPrice,
                categoryName=excluded.categoryName, categoryId=excluded.categoryId,
                imageUrl=excluded.imageUrl,
                apiModel=excluded.apiModel, remoteState=excluded.remoteState,
                productId=excluded.productId, linkStatus=excluded.linkStatus,
                seenViaApi=MAX(ebayDiscoveredListings.seenViaApi, excluded.seenViaApi),
                seenViaCsv=MAX(ebayDiscoveredListings.seenViaCsv, excluded.seenViaCsv),
                lastSeenApiAt=COALESCE(excluded.lastSeenApiAt, ebayDiscoveredListings.lastSeenApiAt),
                lastSeenCsvAt=COALESCE(excluded.lastSeenCsvAt, ebayDiscoveredListings.lastSeenCsvAt),
                rawApiJson=COALESCE(excluded.rawApiJson, ebayDiscoveredListings.rawApiJson),
                rawCsvJson=COALESCE(excluded.rawCsvJson, ebayDiscoveredListings.rawCsvJson),
                conflictJson=excluded.conflictJson, updated=excluded.updated
            """,
            (
                observation.shop_id,
                observation.ebay_id,
                marketplace_id,
                values["account"],
                values["title"],
                values["sku"],
                values["quantity"],
                values["format"],
                values["currency"],
                values["price"],
                values["category_name"],
                values["category_id"],
                values["image_url"],
                values["api_model"],
                values["remote_state"],
                product_id,
                link_status,
                int(observation.channel == "api"),
                int(observation.channel == "seller_hub_csv"),
                api_seen,
                csv_seen,
                raw_json if observation.channel == "api" else None,
                raw_json if observation.channel == "seller_hub_csv" else None,
                json.dumps(conflict, ensure_ascii=False) if conflict else None,
                timestamp,
                timestamp,
            ),
        )
    from projects.seller_workspace.services.ebay.performance_collection import record_listing_observation

    record_listing_observation(
        observation.shop_id,
        observation.ebay_id,
        {
            "sale_price": values["price"],
            "title": values["title"],
            "category_id": values["category_id"],
            "category_name": values["category_name"],
            "aspects": (
                json.dumps(observation.raw.get("aspects"), ensure_ascii=False, sort_keys=True)
                if isinstance(observation.raw, dict) and observation.raw.get("aspects")
                else None
            ),
        },
        observed_at=timestamp,
        source=observation.channel,
        database=database,
    )
    result = get_discovered_listing(observation.shop_id, observation.ebay_id, database=database)
    if result is None:  # pragma: no cover - guarded by the successful upsert
        raise RuntimeError("discovered listing was not persisted")
    return result


def get_discovered_listing(shop_id: int, ebay_id: str, *, database: str | Path = DATABASE) -> DiscoveredListing | None:
    initialize_discovered_listings_table(database)
    with connect_database(database) as conn:
        row = conn.execute(
            _SELECT + " WHERE shopId=? AND ebayId=?",
            (shop_id, str(ebay_id)),
        ).fetchone()
    return _row_to_listing(row) if row else None


def list_discovered_listings(
    shop_id: int,
    *,
    marketplace_id: str | None = None,
    link_status: str | None = None,
    remote_state: str | None = None,
    issues_only: bool = False,
    search: str = "",
    availability: str = "all",
    stock_mode: str | None = None,
    supplier_host: str | None = None,
    ebay_ids: list[str] | tuple[str, ...] | None = None,
    limit: int = 100,
    offset: int = 0,
    database: str | Path = DATABASE,
) -> tuple[list[DiscoveredListing], int]:
    if limit < 1 or limit > 200:
        raise DiscoveredListingError("limit must be between 1 and 200")
    if offset < 0:
        raise DiscoveredListingError("offset cannot be negative")
    initialize_discovered_listings_table(database)
    # The filters LEFT JOIN the protection table even when no listing is
    # protected. Test databases and freshly enrolled shops may not have run
    # that independent schema initializer yet.
    from projects.seller_workspace.services.ebay.listing_protection import (
        initialize_listing_protection_table,
    )

    initialize_listing_protection_table(database)
    where, params = _discovered_listing_filters(
        shop_id,
        marketplace_id=marketplace_id,
        link_status=link_status,
        remote_state=remote_state,
        issues_only=issues_only,
        search=search,
        availability=availability,
        stock_mode=stock_mode,
        supplier_host=supplier_host,
        ebay_ids=ebay_ids,
    )
    with connect_database(database) as conn:
        total = int(conn.execute("SELECT COUNT(*) FROM ebayDiscoveredListings" + where, params).fetchone()[0])
        rows = conn.execute(
            _SELECT + where + " ORDER BY updated DESC, ebayId DESC LIMIT ? OFFSET ?",
            (*params, limit, offset),
        ).fetchall()
    return [_row_to_listing(row) for row in rows], total


def list_discovered_listing_ids(
    shop_id: int,
    *,
    marketplace_id: str | None = None,
    link_status: str | None = None,
    remote_state: str | None = None,
    issues_only: bool = False,
    search: str = "",
    availability: str = "all",
    stock_mode: str | None = None,
    supplier_host: str | None = None,
    ebay_ids: list[str] | tuple[str, ...] | None = None,
    limit: int = 5000,
    database: str | Path = DATABASE,
) -> list[str]:
    if limit < 1 or limit > 5000:
        raise DiscoveredListingError("ids limit must be between 1 and 5000")
    initialize_discovered_listings_table(database)
    where, params = _discovered_listing_filters(
        shop_id,
        marketplace_id=marketplace_id,
        link_status=link_status,
        remote_state=remote_state,
        issues_only=issues_only,
        search=search,
        availability=availability,
        stock_mode=stock_mode,
        supplier_host=supplier_host,
        ebay_ids=ebay_ids,
    )
    with connect_database(database) as conn:
        rows = conn.execute(
            "SELECT ebayId FROM ebayDiscoveredListings"
            + where
            + " ORDER BY updated DESC, ebayId DESC LIMIT ?",
            (*params, limit),
        ).fetchall()
    return [str(row[0]) for row in rows]


def _discovered_listing_filters(
    shop_id: int,
    *,
    marketplace_id: str | None = None,
    link_status: str | None = None,
    remote_state: str | None = None,
    issues_only: bool = False,
    search: str = "",
    availability: str = "all",
    stock_mode: str | None = None,
    supplier_host: str | None = None,
    ebay_ids: list[str] | tuple[str, ...] | None = None,
) -> tuple[str, list[object]]:
    if marketplace_id is not None and marketplace_id not in MARKETPLACES:
        raise DiscoveredListingError("unsupported marketplaceId")
    if link_status is not None and link_status not in LINK_STATUSES:
        raise DiscoveredListingError("unsupported linkStatus")
    if remote_state is not None and remote_state not in REMOTE_STATES:
        raise DiscoveredListingError("unsupported remoteState")
    if availability not in {"all", "available", "unavailable", "waiting"}:
        raise DiscoveredListingError(
            "availability must be all, available, unavailable or waiting"
        )
    if stock_mode not in {None, "Suiveur", "Auto", "Toujours"}:
        raise DiscoveredListingError("unsupported stock mode")
    if supplier_host is not None:
        supplier_host = supplier_host.strip().lower()
        if (
            not supplier_host
            or len(supplier_host) > 253
            or any(not (character.isascii() and (character.isalnum() or character in ".-")) for character in supplier_host)
        ):
            raise DiscoveredListingError("unsupported supplier host")
    clauses = ["shopId=?"]
    params: list[object] = [shop_id]
    if ebay_ids is not None:
        normalized_ids = list(dict.fromkeys(str(value).strip() for value in ebay_ids))
        if len(normalized_ids) > 200 or any(not value.isdigit() for value in normalized_ids):
            raise DiscoveredListingError("itemIds must contain at most 200 numeric eBay IDs")
        if normalized_ids:
            placeholders = ",".join("?" for _ in normalized_ids)
            clauses.append(f"ebayId IN ({placeholders})")
            params.extend(normalized_ids)
        else:
            clauses.append("1=0")
    if marketplace_id:
        clauses.append("marketplaceId=?")
        params.append(marketplace_id)
    if link_status:
        clauses.append("linkStatus=?")
        params.append(link_status)
    if remote_state:
        clauses.append("remoteState=?")
        params.append(remote_state)
        if remote_state == "active":
            # eBay can keep returning a listing in the Active List feed after
            # its Inventory API has explicitly rejected it as policy-removed
            # (25097).  The explicit write error is the stronger signal: keep
            # the discovery evidence, but surface the item only in Restricted.
            clauses.append(
                """NOT EXISTS (
                    SELECT 1
                    FROM ebayListingProtections protection
                    WHERE protection.shopId = ebayDiscoveredListings.shopId
                      AND protection.ebayId = ebayDiscoveredListings.ebayId
                      AND protection.reason = 'ebay_policy_violation'
                )"""
            )
    else:
        clauses.append("remoteState <> 'ended'")
    if issues_only:
        clauses.append("(linkStatus='conflict' OR conflictJson IS NOT NULL)")
    if stock_mode:
        clauses.append(
            """EXISTS (
                SELECT 1
                FROM listings listing
                LEFT JOIN quantities quantity ON quantity.id = listing.quantityId
                WHERE listing.shopId = ebayDiscoveredListings.shopId
                  AND CAST(listing.ebayId AS TEXT) = ebayDiscoveredListings.ebayId
                  AND COALESCE(NULLIF(quantity.label, ''), 'Suiveur') = ?
            )"""
        )
        params.append(stock_mode)
    if supplier_host:
        supplier_conditions = [
            "LOWER(product.url) LIKE ?",
            "LOWER(product.url) LIKE ?",
            "LOWER(product.url) LIKE ?",
            "LOWER(product.url) LIKE ?",
        ]
        if supplier_host == "aliexpress.com":
            supplier_conditions.extend(
                (
                    "LOWER(product.url) LIKE 'https://w3line.pro%/productid/%'",
                    "LOWER(product.url) LIKE 'https://michevre.chickenkiller.com%/productid/%'",
                )
            )
        supplier_clause = f"""EXISTS (
                SELECT 1
                FROM listings listing
                JOIN products product ON product.id = listing.productId
                WHERE listing.shopId = ebayDiscoveredListings.shopId
                  AND CAST(listing.ebayId AS TEXT) = ebayDiscoveredListings.ebayId
                  AND ({' OR '.join(supplier_conditions)})
            )"""
        host_patterns = (
            f"https://{supplier_host}/%",
            f"https://{supplier_host}:%/%",
            f"https://%.{supplier_host}/%",
            f"https://%.{supplier_host}:%/%",
        )
        clauses.append(supplier_clause)
        params.extend(host_patterns)
    if search.strip():
        clauses.append("(title LIKE ? OR sku LIKE ? OR ebayId LIKE ?)")
        term = f"%{search.strip()}%"
        params.extend((term, term, term))
    if availability == "waiting":
        clauses.append(_validation_required_exists_sql())
    elif availability in {"available", "unavailable"}:
        comparison = "> 0" if availability == "available" else "<= 0"
        clauses.append(
            f"""EXISTS (
                SELECT 1
                FROM listings listing
                JOIN products product ON product.id = listing.productId
                LEFT JOIN quantities quantity ON quantity.id = listing.quantityId
                WHERE listing.shopId = ebayDiscoveredListings.shopId
                  AND CAST(listing.ebayId AS TEXT) = ebayDiscoveredListings.ebayId
                  AND COALESCE(product.quantity, 0) {comparison}
                  AND IFNULL(quantity.label, '') <> 'Validation req.'
            )"""
        )
    return " WHERE " + " AND ".join(clauses), params


def _validation_required_exists_sql() -> str:
    return """EXISTS (
                SELECT 1
                FROM listings listing
                JOIN quantities quantity ON quantity.id = listing.quantityId
                WHERE listing.shopId = ebayDiscoveredListings.shopId
                  AND CAST(listing.ebayId AS TEXT) = ebayDiscoveredListings.ebayId
                  AND quantity.label = 'Validation req.'
            )"""


def backfill_legacy_discovered_listings(
    shop_id: int,
    *,
    database: str | Path = DATABASE,
) -> dict[str, int]:
    """Replay legacy manual imports and the latest API audit into the shared model."""

    if shop_id <= 0:
        raise DiscoveredListingError("shop_id must be greater than zero")
    initialize_discovered_listings_table(database)
    counts = {"sellerHubCsv": 0, "apiAudit": 0}
    with connect_database(database) as conn:
        manual_rows = []
        if _table_exists(conn, "ebayManualListings"):
            manual_rows = conn.execute(
                """
                SELECT marketplaceId, ebayId, title, customLabel,
                       availableQuantity, listingFormat, currency, currentPrice,
                       categoryName, categoryId, productId, rawJson, importedAt
                FROM ebayManualListings WHERE shopId=?
                """,
                (shop_id,),
            ).fetchall()
        audit_row = None
        if _table_exists(conn, "ebayShopEnrollmentDiscovery"):
            audit_row = conn.execute(
                """
                SELECT listingAuditJson, lastCompletedAt
                FROM ebayShopEnrollmentDiscovery WHERE shopId=?
                """,
                (shop_id,),
            ).fetchone()
        account_row = None
        if _table_exists(conn, "shopEbayAccounts"):
            account_row = conn.execute(
                "SELECT ebayAccountId FROM shopEbayAccounts WHERE shopId=?",
                (shop_id,),
            ).fetchone()
    for row in manual_rows:
        raw = _json_object(row[11])
        upsert_discovered_listing(
            DiscoveredListingObservation(
                shop_id=shop_id,
                marketplace_id=str(row[0]),
                ebay_id=str(row[1]),
                channel="seller_hub_csv",
                title=str(row[2] or ""),
                sku=str(row[3] or ""),
                available_quantity=row[4],
                listing_format=str(row[5] or ""),
                currency=str(row[6] or ""),
                current_price=row[7],
                category_name=str(row[8] or ""),
                category_id=str(row[9] or ""),
                product_id=row[10],
                raw=raw,
            ),
            observed_at=int(row[12]) if row[12] is not None else None,
            database=database,
        )
        counts["sellerHubCsv"] += 1
    audit_payload = _json_object(audit_row[0]) if audit_row else {}
    account_id = int(account_row[0]) if account_row else None
    audit_timestamp = int(audit_row[1]) if audit_row and audit_row[1] is not None else None
    for entry in audit_payload.get("entries", []):
        if not isinstance(entry, dict) or not str(entry.get("ebayId") or "").isdigit():
            continue
        state = str(entry.get("state") or "new")
        upsert_discovered_listing(
            DiscoveredListingObservation(
                shop_id=shop_id,
                marketplace_id=_marketplace_or_unknown(entry.get("marketplaceId")),
                ebay_id=str(entry["ebayId"]),
                channel="api",
                title=str(entry.get("title") or ""),
                sku=str(entry.get("sku") or ""),
                available_quantity=entry.get("quantityAvailable"),
                listing_format=str(entry.get("format") or ""),
                currency=str(entry.get("currency") or ""),
                current_price=entry.get("currentPrice"),
                category_name=str(entry.get("categoryName") or ""),
                category_id=str(entry.get("categoryId") or ""),
                image_url=str(entry.get("imageUrl") or ""),
                ebay_account_id=account_id,
                api_model=str(entry.get("apiModel") or "unknown"),
                remote_state=(
                    "ended"
                    if state == "ended_or_missing"
                    or (
                        state == "EBAY_RESTRICTION_ACTIVE"
                        and entry.get("restrictionSubstatus") == "removed"
                    )
                    else "active"
                ),
                force_conflict=state == "inconsistent",
                raw=entry,
            ),
            observed_at=audit_timestamp,
            database=database,
        )
        counts["apiAudit"] += 1
    return counts


_SELECT = """
SELECT shopId, marketplaceId, ebayId, title, sku, availableQuantity,
       listingFormat, currency, currentPrice, categoryName, categoryId,
       ebayAccountId, apiModel, remoteState, productId, linkStatus,
       seenViaApi, seenViaCsv, lastSeenApiAt, lastSeenCsvAt, updated,
       conflictJson, imageUrl, created
FROM ebayDiscoveredListings
"""


def _row_to_listing(row) -> DiscoveredListing:
    conflict = json.loads(row[21]) if row[21] else None
    return DiscoveredListing(
        shop_id=int(row[0]),
        marketplace_id=str(row[1]),
        ebay_id=str(row[2]),
        title=str(row[3]),
        sku=str(row[4]),
        available_quantity=row[5],
        listing_format=str(row[6]),
        currency=str(row[7]),
        current_price=str(row[8]) if row[8] is not None else None,
        category_name=str(row[9]),
        category_id=str(row[10]),
        image_url=str(row[22] or ""),
        ebay_account_id=int(row[11]) if row[11] is not None else None,
        api_model=str(row[12]),
        remote_state=str(row[13]),
        product_id=int(row[14]) if row[14] is not None else None,
        link_status=str(row[15]),
        seen_via_api=bool(row[16]),
        seen_via_csv=bool(row[17]),
        last_seen_api_at=int(row[18]) if row[18] is not None else None,
        last_seen_csv_at=int(row[19]) if row[19] is not None else None,
        updated_at=int(row[20]),
        conflict=conflict,
        created_at=int(row[23]) if row[23] is not None else 0,
    )


def _link_status(existing, product_id: int | None, conflict: bool) -> str:
    if conflict:
        return "conflict"
    if existing and str(existing[13]) == "ignored":
        return "ignored"
    return "linked" if product_id is not None else "untracked"


def _existing_product_id(conn, shop_id: int, ebay_id: str) -> int | None:
    try:
        row = conn.execute(
            "SELECT productId FROM listings WHERE shopId=? AND CAST(ebayId AS TEXT)=? LIMIT 1",
            (shop_id, ebay_id),
        ).fetchone()
    except sqlite3.OperationalError:
        return None
    return int(row[0]) if row and row[0] is not None else None


def _table_exists(conn, table: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone() is not None


def _json_object(value) -> dict:
    if not value:
        return {}
    try:
        parsed = json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _marketplace_or_unknown(value) -> str:
    normalized = str(value or "").strip().upper()
    return normalized if normalized in MARKETPLACES else "EBAY_UNKNOWN"


def _price_text(value: Decimal | str | None) -> str | None:
    if value is None or str(value).strip() == "":
        return None
    try:
        parsed = Decimal(str(value))
    except Exception as exc:
        raise DiscoveredListingError("current_price must be numeric") from exc
    if parsed < 0:
        raise DiscoveredListingError("current_price cannot be negative")
    return format(parsed, "f")


def _validate_observation(observation: DiscoveredListingObservation) -> None:
    if observation.shop_id <= 0:
        raise DiscoveredListingError("shop_id must be greater than zero")
    if observation.marketplace_id not in MARKETPLACES:
        raise DiscoveredListingError("unsupported marketplace_id")
    if not observation.ebay_id.isdigit():
        raise DiscoveredListingError("ebay_id must be numeric")
    if observation.channel not in CHANNELS:
        raise DiscoveredListingError("unsupported discovery channel")
    if observation.api_model not in API_MODELS:
        raise DiscoveredListingError("unsupported api_model")
    if observation.remote_state not in REMOTE_STATES:
        raise DiscoveredListingError("unsupported remote_state")
    if observation.available_quantity is not None and observation.available_quantity < 0:
        raise DiscoveredListingError("available_quantity cannot be negative")
