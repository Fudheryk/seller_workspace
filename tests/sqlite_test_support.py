from __future__ import annotations

import sqlite3
from pathlib import Path

from projects.seller_workspace.services.ebay.listing_daily_metrics import upsert_daily_metric


def store_daily_metric(
    conn,
    ebay_id: str,
    day: str,
    metric: str,
    value,
    quality: str = "observed",
    *,
    source: str = "api",
    updated: int = 1,
    shop_id: int = 1,
) -> None:
    upsert_daily_metric(
        conn, shop_id, ebay_id, day, metric, value, quality, source, updated,
    )


def store_daily_metrics(conn, rows) -> None:
    for row in rows:
        store_daily_metric(conn, *row)


def ensure_core_parent_tables(
    database: str | Path,
    *,
    shop_ids: tuple[int, ...] = (),
    product_ids: tuple[int, ...] = (),
) -> None:
    """Create only the FK parent tables explicitly requested by a test."""

    with sqlite3.connect(database) as conn:
        if shop_ids:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS shops (
                    id INTEGER PRIMARY KEY
                )
                """
            )
            conn.executemany(
                "INSERT OR IGNORE INTO shops(id) VALUES (?)",
                [(int(shop_id),) for shop_id in shop_ids],
            )

        if product_ids:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS products (
                    id INTEGER PRIMARY KEY
                )
                """
            )
            conn.executemany(
                "INSERT OR IGNORE INTO products(id) VALUES (?)",
                [(int(product_id),) for product_id in product_ids],
            )
