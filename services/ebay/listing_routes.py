from __future__ import annotations
from projects.seller_workspace.core.database import connect_database

from dataclasses import dataclass
from pathlib import Path

from projects.seller_workspace.core.database import DATABASE, connect_database, sqlite3
from projects.seller_workspace.services.ebay.listing.models import ListingContractError
from projects.seller_workspace.services.ebay.listing.schema import SchemaChangeResult, backup_sqlite_database


@dataclass(frozen=True)
class EbayListingRoute:
    shop_id: int
    ebay_id: str
    ebay_account_id: int | None
    marketplace_id: str
    api_model: str
    offer_id: str | None = None
    sku: str | None = None


ROUTE_SCHEMA = """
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
CREATE INDEX IF NOT EXISTS idx_ebayListingRoutes_account_marketplace
    ON ebayListingRoutes(ebayAccountId, marketplaceId, apiModel);
CREATE UNIQUE INDEX IF NOT EXISTS idx_ebayListingRoutes_offer
    ON ebayListingRoutes(ebayAccountId, offerId) WHERE offerId IS NOT NULL;
"""


def initialize_ebay_listing_routes_schema(
    *, database: str | Path = DATABASE,
    backup_dir: str | Path = "projects/seller_workspace/runtime/backups/ebay-listing-routes-schema",
) -> SchemaChangeResult:
    """Create durable API routing and classify known historical listings."""

    path = Path(database)
    path.parent.mkdir(parents=True, exist_ok=True)
    with connect_database(path) as conn:
        existed = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='ebayListingRoutes'"
        ).fetchone() is not None
    backup = None if existed else backup_sqlite_database(path, backup_dir)
    with connect_database(path) as conn:
        conn.executescript(ROUTE_SCHEMA)
        # Inventory listings published by this application are authoritative.
        if _table_exists(conn, "ebayPendingReviewOffers"):
            conn.execute(
                """
                INSERT INTO ebayListingRoutes (
                    shopId, ebayId, ebayAccountId, marketplaceId, apiModel, offerId, sku
                )
                SELECT listing.shopId, CAST(pending.listingId AS TEXT),
                       pending.ebayAccountId, pending.marketplaceId, 'inventory',
                       pending.offerId, pending.sku
                FROM ebayPendingReviewOffers pending
                JOIN listings listing
                  ON CAST(listing.ebayId AS TEXT) = CAST(pending.listingId AS TEXT)
                WHERE pending.listingId IS NOT NULL AND pending.offerId IS NOT NULL
                ON CONFLICT(shopId, ebayId) DO UPDATE SET
                    ebayAccountId=excluded.ebayAccountId,
                    marketplaceId=excluded.marketplaceId,
                    apiModel='inventory', offerId=excluded.offerId, sku=excluded.sku,
                    updated=strftime('%s', 'now')
                """
            )
        account_expr = _account_expression(conn)
        # Three shop #1 listings predate the Inventory workflow and are German.
        conn.execute(
            f"""
            INSERT INTO ebayListingRoutes
                (shopId, ebayId, ebayAccountId, marketplaceId, apiModel)
            SELECT 1, CAST(listing.ebayId AS TEXT), {account_expr}, 'EBAY_DE', 'trading'
            FROM listings listing
            WHERE listing.shopId = 1
              AND CAST(listing.ebayId AS TEXT) IN
                  ('395678373177', '395678373178', '395678373179')
            ON CONFLICT(shopId, ebayId) DO NOTHING
            """
        )
        # Preserve the historical one-shop/one-site behavior for every remaining row.
        if _table_exists(conn, "shops") and _table_exists(conn, "platforms"):
            conn.execute(
                f"""
                INSERT INTO ebayListingRoutes
                    (shopId, ebayId, ebayAccountId, marketplaceId, apiModel)
                SELECT listing.shopId, CAST(listing.ebayId AS TEXT), {account_expr},
                       CASE lower(platform.domain)
                         WHEN 'ebay.fr' THEN 'EBAY_FR'
                         WHEN 'ebay.de' THEN 'EBAY_DE'
                         WHEN 'ebay.co.uk' THEN 'EBAY_GB'
                         WHEN 'ebay.com' THEN 'EBAY_US'
                       END,
                       'trading'
                FROM listings listing
                JOIN shops shop ON shop.id = listing.shopId
                JOIN platforms platform ON platform.id = shop.platformId
                WHERE listing.ebayId IS NOT NULL
                  AND lower(platform.domain) IN
                      ('ebay.fr', 'ebay.de', 'ebay.co.uk', 'ebay.com')
                ON CONFLICT(shopId, ebayId) DO NOTHING
                """
            )
    return SchemaChangeResult("017-ebay-listing-routes", backup)


def save_inventory_listing_route(
    route: EbayListingRoute, *, database: str | Path = DATABASE
) -> None:
    if route.api_model != "inventory" or not route.offer_id or not route.sku:
        raise ListingContractError("an Inventory listing route requires offerId and SKU")
    with connect_database(database) as conn:
        conn.execute(
            """
            INSERT INTO ebayListingRoutes
                (shopId, ebayId, ebayAccountId, marketplaceId, apiModel, offerId, sku)
            VALUES (?, ?, ?, ?, 'inventory', ?, ?)
            ON CONFLICT(shopId, ebayId) DO UPDATE SET
                ebayAccountId=excluded.ebayAccountId,
                marketplaceId=excluded.marketplaceId,
                apiModel='inventory', offerId=excluded.offerId, sku=excluded.sku,
                updated=strftime('%s', 'now')
            """,
            (route.shop_id, route.ebay_id, route.ebay_account_id,
             route.marketplace_id, route.offer_id, route.sku),
        )


def save_trading_listing_route(
    route: EbayListingRoute, *, database: str | Path = DATABASE
) -> None:
    """Persist a discovered legacy route without downgrading Inventory state."""

    if route.api_model != "trading" or not str(route.marketplace_id).startswith("EBAY_"):
        raise ListingContractError("a Trading listing route requires a known marketplace")
    with connect_database(database) as conn:
        conn.executescript(ROUTE_SCHEMA)
        conn.execute(
            """
            INSERT INTO ebayListingRoutes
                (shopId, ebayId, ebayAccountId, marketplaceId, apiModel, sku)
            VALUES (?, ?, ?, ?, 'trading', ?)
            ON CONFLICT(shopId, ebayId) DO UPDATE SET
                ebayAccountId=excluded.ebayAccountId,
                marketplaceId=excluded.marketplaceId,
                sku=COALESCE(excluded.sku, ebayListingRoutes.sku),
                updated=strftime('%s', 'now')
            WHERE ebayListingRoutes.apiModel='trading'
            """,
            (
                route.shop_id, route.ebay_id, route.ebay_account_id,
                route.marketplace_id, route.sku,
            ),
        )


def get_listing_routes(
    shop_id: int, ebay_ids, *, database: str | Path = DATABASE
) -> dict[str, EbayListingRoute]:
    values = sorted({str(value) for value in ebay_ids})
    if not values:
        return {}
    placeholders = ",".join("?" for _ in values)
    with connect_database(database) as conn:
        rows = conn.execute(
            f"""SELECT shopId, ebayId, ebayAccountId, marketplaceId, apiModel, offerId, sku
                FROM ebayListingRoutes
                WHERE shopId = ? AND ebayId IN ({placeholders})""",
            (shop_id, *values),
        ).fetchall()
    return {
        str(row[1]): EbayListingRoute(
            int(row[0]), str(row[1]), int(row[2]) if row[2] is not None else None,
            str(row[3]), str(row[4]), str(row[5]) if row[5] is not None else None,
            str(row[6]) if row[6] is not None else None,
        )
        for row in rows
    }


def get_shop_listing_routes(
    shop_id: int, *, api_model: str | None = None,
    database: str | Path = DATABASE,
) -> tuple[EbayListingRoute, ...]:
    sql = """SELECT shopId, ebayId, ebayAccountId, marketplaceId, apiModel, offerId, sku
             FROM ebayListingRoutes WHERE shopId = ?"""
    params: tuple[object, ...] = (shop_id,)
    if api_model is not None:
        sql += " AND apiModel = ?"
        params += (api_model,)
    sql += " ORDER BY marketplaceId, ebayId"
    with connect_database(database) as conn:
        rows = conn.execute(sql, params).fetchall()
    return tuple(
        EbayListingRoute(
            int(row[0]), str(row[1]), int(row[2]) if row[2] is not None else None,
            str(row[3]), str(row[4]), str(row[5]) if row[5] is not None else None,
            str(row[6]) if row[6] is not None else None,
        )
        for row in rows
    )


def reconcile_trading_listing_route_marketplace(
    shop_id: int,
    ebay_id: str,
    marketplace_id: str,
    *,
    database: str | Path = DATABASE,
) -> bool:
    """Repair a legacy Trading route from an authoritative active API observation.

    Inventory routes are deliberately immutable here because their marketplace,
    offer and SKU form one API routing unit. Historical Trading routes, however,
    were initially derived from the shop's former single default marketplace and
    can safely adopt the marketplace returned for the seller's active listing.
    """

    normalized_id = str(ebay_id).strip()
    normalized_marketplace = str(marketplace_id).strip().upper()
    if shop_id <= 0 or not normalized_id.isdigit():
        raise ListingContractError("shop_id and numeric ebay_id are required")
    if not normalized_marketplace.startswith("EBAY_") or normalized_marketplace == "EBAY_UNKNOWN":
        raise ListingContractError("a known eBay marketplace is required")
    with connect_database(database) as conn:
        cursor = conn.execute(
            """
            UPDATE ebayListingRoutes
            SET marketplaceId=?, updated=strftime('%s', 'now')
            WHERE shopId=? AND ebayId=? AND apiModel='trading'
              AND marketplaceId<>?
            """,
            (normalized_marketplace, shop_id, normalized_id, normalized_marketplace),
        )
    return cursor.rowcount == 1


def _table_exists(conn, table: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone() is not None


def _account_expression(conn) -> str:
    if not _table_exists(conn, "shopEbayAccounts"):
        return "NULL"
    return "(SELECT ebayAccountId FROM shopEbayAccounts WHERE shopId=listing.shopId)"
