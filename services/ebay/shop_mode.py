from __future__ import annotations
from projects.seller_workspace.core.database import connect_database

from dataclasses import dataclass
from pathlib import Path

from projects.seller_workspace.core.database import DATABASE, sqlite3

MANUAL_CSV = "manual_csv"
API = "api"
VALID_MODES = {MANUAL_CSV, API}


@dataclass(frozen=True)
class EbayShopIntegrationMode:
    shop_id: int
    mode: str
    explicitly_configured: bool


def initialize_shop_mode_table(database: str | Path = DATABASE) -> None:
    with connect_database(database) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS ebayShopIntegrationModes (
                shopId INTEGER PRIMARY KEY,
                mode TEXT NOT NULL CHECK(mode IN ('manual_csv', 'api')),
                created INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
                updated INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
                FOREIGN KEY(shopId) REFERENCES shops(id)
            )
            """
        )


def get_shop_integration_mode(
    shop_id: int,
    *,
    has_oauth_connection: bool = False,
    database: str | Path = DATABASE,
) -> EbayShopIntegrationMode:
    """Return the explicit mode, or a backward-compatible inferred mode."""

    initialize_shop_mode_table(database)
    with connect_database(database) as conn:
        row = conn.execute(
            "SELECT mode FROM ebayShopIntegrationModes WHERE shopId = ?",
            (shop_id,),
        ).fetchone()
    if row:
        return EbayShopIntegrationMode(shop_id, str(row[0]), True)
    inferred = API if has_oauth_connection else MANUAL_CSV
    return EbayShopIntegrationMode(shop_id, inferred, False)


def configure_shop_integration_mode(
    shop_id: int,
    mode: str,
    *,
    database: str | Path = DATABASE,
) -> EbayShopIntegrationMode:
    if shop_id <= 0:
        raise ValueError("shop_id must be greater than zero")
    normalized = str(mode).strip().lower()
    if normalized not in VALID_MODES:
        raise ValueError(f"mode must be one of: {', '.join(sorted(VALID_MODES))}")
    initialize_shop_mode_table(database)
    with connect_database(database) as conn:
        shop = conn.execute("SELECT 1 FROM shops WHERE id = ?", (shop_id,)).fetchone()
        if shop is None:
            raise ValueError(f"shop {shop_id} does not exist")
        conn.execute(
            """
            INSERT INTO ebayShopIntegrationModes (shopId, mode)
            VALUES (?, ?)
            ON CONFLICT(shopId) DO UPDATE SET
                mode=excluded.mode, updated=strftime('%s', 'now')
            """,
            (shop_id, normalized),
        )
    return EbayShopIntegrationMode(shop_id, normalized, True)
