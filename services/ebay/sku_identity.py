from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from projects.seller_workspace.core.database import DATABASE, connect_database
from projects.seller_workspace.services.ebay.listing.models import ListingContractError
from projects.seller_workspace.services.ebay.listing.publisher import generate_inventory_sku, is_canonical_inventory_sku


SKU_IDENTITY_SCHEMA = """
CREATE TABLE IF NOT EXISTS ebaySkuIdentities (
    shopId INTEGER NOT NULL,
    listingRowId INTEGER NOT NULL,
    ebayId TEXT NOT NULL,
    canonicalSku TEXT NOT NULL,
    remoteSku TEXT,
    remoteState TEXT NOT NULL CHECK(remoteState IN (
        'canonical', 'legacy_alias', 'not_available'
    )),
    created INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    updated INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    PRIMARY KEY (shopId, listingRowId),
    UNIQUE (canonicalSku)
);
CREATE INDEX IF NOT EXISTS idx_ebaySkuIdentities_shop_ebay
    ON ebaySkuIdentities(shopId, ebayId);
"""


@dataclass(frozen=True)
class SkuIdentity:
    shop_id: int
    listing_row_id: int
    ebay_id: str
    canonical_sku: str
    remote_sku: str | None
    remote_state: str


@dataclass(frozen=True)
class SkuIdentitySummary:
    total: int
    canonical_remote: int
    legacy_remote_aliases: int
    remote_unavailable: int


def initialize_sku_identity_schema(*, database: str | Path = DATABASE) -> None:
    with connect_database(database) as conn:
        conn.executescript(SKU_IDENTITY_SCHEMA)


def reconcile_shop_sku_identities(
    shop_id: int, *, database: str | Path = DATABASE
) -> SkuIdentitySummary:
    """Give every listing one provider-neutral SKU without changing eBay.

    Existing remote SKUs remain immutable routing aliases.  This is deliberate:
    eBay has no in-place Inventory SKU rename operation, and replacing a live
    offer can create listing fees and lose Item history.  New publications use
    their canonical SKU remotely from the outset.
    """

    if shop_id <= 0:
        raise ListingContractError("shop_id must be greater than zero")
    initialize_sku_identity_schema(database=database)
    with connect_database(database) as conn:
        has_routes = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='ebayListingRoutes'"
        ).fetchone() is not None
        route_join = (
            "LEFT JOIN ebayListingRoutes route "
            "ON route.shopId=listing.shopId "
            "AND route.ebayId=CAST(listing.ebayId AS TEXT)"
            if has_routes
            else ""
        )
        route_sku = "route.sku" if has_routes else "NULL"
        rows = conn.execute(
            f"""
            SELECT listing.rowid, CAST(listing.ebayId AS TEXT), {route_sku}
            FROM listings listing
            {route_join}
            WHERE listing.shopId=?
            ORDER BY listing.rowid
            """,
            (shop_id,),
        ).fetchall()
        for listing_id, ebay_id, remote_sku in rows:
            remote = str(remote_sku or "").strip() or None
            existing = conn.execute(
                """SELECT canonicalSku FROM ebaySkuIdentities
                   WHERE shopId=? AND listingRowId=?""",
                (shop_id, int(listing_id)),
            ).fetchone()
            canonical = (
                str(existing[0])
                if existing
                else (
                    remote
                    if is_canonical_inventory_sku(remote)
                    else generate_inventory_sku(f"listing:{int(listing_id)}")
                )
            )
            if not existing:
                canonical = _allocate_unique_canonical_sku(
                    conn,
                    canonical,
                    shop_id=shop_id,
                    listing_id=int(listing_id),
                    ebay_id=str(ebay_id),
                )

            state = (
                "not_available"
                if remote is None
                else "canonical"
                if remote == canonical
                else "legacy_alias"
            )
            conn.execute(
                """
                INSERT INTO ebaySkuIdentities (
                    shopId, listingRowId, ebayId, canonicalSku,
                    remoteSku, remoteState
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(shopId, listingRowId) DO UPDATE SET
                    ebayId=excluded.ebayId,
                    remoteSku=excluded.remoteSku,
                    remoteState=CASE
                        WHEN excluded.remoteSku IS NULL THEN 'not_available'
                        WHEN excluded.remoteSku=ebaySkuIdentities.canonicalSku THEN 'canonical'
                        ELSE 'legacy_alias' END,
                    updated=strftime('%s', 'now')
                WHERE ebaySkuIdentities.ebayId<>excluded.ebayId
                   OR COALESCE(ebaySkuIdentities.remoteSku, '')
                      <>COALESCE(excluded.remoteSku, '')
                   OR ebaySkuIdentities.remoteState<>excluded.remoteState
                """,
                (shop_id, int(listing_id), str(ebay_id), canonical, remote, state),
            )
        summary = conn.execute(
            """
            SELECT COUNT(*),
                   SUM(remoteState='canonical'),
                   SUM(remoteState='legacy_alias'),
                   SUM(remoteState='not_available')
            FROM ebaySkuIdentities WHERE shopId=?
            """,
            (shop_id,),
        ).fetchone()
    return SkuIdentitySummary(
        total=int(summary[0] or 0),
        canonical_remote=int(summary[1] or 0),
        legacy_remote_aliases=int(summary[2] or 0),
        remote_unavailable=int(summary[3] or 0),
    )


def _allocate_unique_canonical_sku(
    conn,
    preferred: str,
    *,
    shop_id: int,
    listing_id: int,
    ebay_id: str,
) -> str:
    """Allocate a stable provider-neutral SKU without touching the remote SKU."""

    candidates = [preferred]
    candidates.extend(
        generate_inventory_sku(
            f"shop:{shop_id}:listing:{listing_id}:item:{ebay_id}:attempt:{attempt}"
        )
        for attempt in range(1, 101)
    )
    for candidate in candidates:
        occupied = conn.execute(
            "SELECT 1 FROM ebaySkuIdentities WHERE canonicalSku=? LIMIT 1",
            (candidate,),
        ).fetchone()
        if occupied is None:
            return candidate
    raise ListingContractError(
        f"Cannot allocate unique SKU for listing {listing_id}"
    )


def get_canonical_skus(
    shop_id: int, ebay_ids, *, database: str | Path = DATABASE
) -> dict[str, str]:
    """Read canonical SKUs without reconciling or writing the whole shop.

    A legacy row that predates the identity table receives the same stable
    display candidate the write-side reconciler will use. Persistence remains
    the responsibility of publication, association and maintenance paths.
    """

    values = tuple(dict.fromkeys(str(value).strip() for value in ebay_ids if str(value).strip()))
    if not values:
        return {}
    placeholders = ",".join("?" for _ in values)
    with connect_database(database) as conn:
        has_identities = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='ebaySkuIdentities'"
        ).fetchone() is not None
        rows = (
            conn.execute(
                f"""SELECT ebayId, canonicalSku FROM ebaySkuIdentities
                    WHERE shopId=? AND ebayId IN ({placeholders})""",
                (shop_id, *values),
            ).fetchall()
            if has_identities
            else []
        )
        result = {str(row[0]): str(row[1]) for row in rows}
        missing = [value for value in values if value not in result]
        if not missing:
            return result
        missing_placeholders = ",".join("?" for _ in missing)
        has_routes = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='ebayListingRoutes'"
        ).fetchone() is not None
        route_join = (
            "LEFT JOIN ebayListingRoutes route "
            "ON route.shopId=listing.shopId "
            "AND route.ebayId=CAST(listing.ebayId AS TEXT)"
            if has_routes
            else ""
        )
        remote_sku = "route.sku" if has_routes else "NULL"
        legacy_rows = conn.execute(
            f"""
            SELECT listing.rowid, CAST(listing.ebayId AS TEXT), {remote_sku}
            FROM listings listing
            {route_join}
            WHERE listing.shopId=?
              AND CAST(listing.ebayId AS TEXT) IN ({missing_placeholders})
            """,
            (shop_id, *missing),
        ).fetchall()
    for listing_id, ebay_id, remote_sku in legacy_rows:
        remote = str(remote_sku or "").strip() or None
        result[str(ebay_id)] = (
            remote
            if is_canonical_inventory_sku(remote)
            else generate_inventory_sku(f"listing:{int(listing_id)}")
        )
    return result


def get_remote_sku(
    shop_id: int, ebay_id: str, *, database: str | Path = DATABASE
) -> str | None:
    """Return the immutable eBay routing SKU, never the display identity."""

    initialize_sku_identity_schema(database=database)
    with connect_database(database) as conn:
        row = conn.execute(
            """SELECT remoteSku FROM ebaySkuIdentities
               WHERE shopId=? AND ebayId=?""",
            (shop_id, str(ebay_id).strip()),
        ).fetchone()
    return str(row[0]) if row and row[0] else None
