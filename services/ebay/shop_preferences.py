from __future__ import annotations
from projects.seller_workspace.core.database import connect_database

from dataclasses import dataclass
from pathlib import Path

from projects.seller_workspace.core.database import DATABASE, sqlite3
from projects.seller_workspace.services.ebay.listing.models import SUPPORTED_MARKETPLACES, ListingContractError


@dataclass(frozen=True)
class EbayShopPreferences:
    shop_id: int
    default_marketplace_id: str | None = None


def initialize_shop_preferences_table(database: str | Path = DATABASE) -> None:
    with connect_database(database) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS ebayShopPreferences (
                shopId INTEGER PRIMARY KEY,
                defaultMarketplaceId TEXT,
                created INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
                updated INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
                FOREIGN KEY(shopId) REFERENCES shops(id)
            )
            """
        )


def get_shop_preferences(
    shop_id: int,
    *,
    database: str | Path = DATABASE,
) -> EbayShopPreferences:
    if shop_id <= 0:
        raise ListingContractError("shop_id must be greater than zero")
    initialize_shop_preferences_table(database)
    with connect_database(database) as conn:
        row = conn.execute(
            "SELECT defaultMarketplaceId FROM ebayShopPreferences WHERE shopId = ?",
            (shop_id,),
        ).fetchone()
    return EbayShopPreferences(
        shop_id=shop_id,
        default_marketplace_id=str(row[0]) if row and row[0] else None,
    )


def save_default_marketplace(
    shop_id: int,
    marketplace_id: str,
    *,
    available_marketplace_ids: set[str] | frozenset[str],
    database: str | Path = DATABASE,
) -> EbayShopPreferences:
    if shop_id <= 0:
        raise ListingContractError("shop_id must be greater than zero")
    normalized = str(marketplace_id).strip().upper()
    available = {str(value).strip().upper() for value in available_marketplace_ids}
    if normalized not in SUPPORTED_MARKETPLACES:
        raise ListingContractError("unsupported default marketplace")
    if normalized not in available:
        raise ListingContractError("default marketplace must be discovered or imported first")
    initialize_shop_preferences_table(database)
    with connect_database(database) as conn:
        if conn.execute("SELECT 1 FROM shops WHERE id = ?", (shop_id,)).fetchone() is None:
            raise ListingContractError(f"shop {shop_id} does not exist")
        conn.execute(
            """
            INSERT INTO ebayShopPreferences (shopId, defaultMarketplaceId)
            VALUES (?, ?)
            ON CONFLICT(shopId) DO UPDATE SET
                defaultMarketplaceId=excluded.defaultMarketplaceId,
                updated=strftime('%s', 'now')
            """,
            (shop_id, normalized),
        )
    return get_shop_preferences(shop_id, database=database)
