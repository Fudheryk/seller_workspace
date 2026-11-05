from __future__ import annotations
from projects.seller_workspace.core.database import connect_database

from pathlib import Path

from projects.seller_workspace.core.database import DATABASE, sqlite3
from projects.seller_workspace.services.ebay.activity import record_activity_event


class RestockAlertError(ValueError):
    pass


def get_listing_restock_alerts(
    shop_id: int,
    ebay_ids,
    *,
    database: str | Path = DATABASE,
) -> dict[str, dict]:
    item_ids = tuple(dict.fromkeys(str(value).strip() for value in ebay_ids if str(value).strip()))
    if not item_ids:
        return {}
    placeholders = ",".join("?" for _ in item_ids)
    with connect_database(database) as conn:
        tables = {
            str(row[0])
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        # Manual Seller Hub imports can legitimately exist before a supplier
        # catalogue/products table is installed or associated.
        if "listings" not in tables or "products" not in tables:
            return {}
        has_marker = "stockPending" in {
            str(row[1]) for row in conn.execute("PRAGMA table_info(listings)").fetchall()
        }
        marker = "COALESCE(listing.stockPending, 0)" if has_marker else "0"
        rows = conn.execute(
            f"""SELECT CAST(listing.ebayId AS TEXT), {marker}, product.quantity, listing.productId
                 FROM listings listing
                 JOIN products product ON product.id=listing.productId
                 WHERE listing.shopId=? AND CAST(listing.ebayId AS TEXT) IN ({placeholders})""",
            (int(shop_id), *item_ids),
        ).fetchall()
    return {
        str(row[0]): {
            "enabled": bool(row[1]),
            "eligible": row[2] is not None and int(row[2]) <= 0,
            "productId": int(row[3]),
        }
        for row in rows
    }


def set_listing_restock_alert(
    shop_id: int,
    ebay_id: str,
    enabled: bool,
    *,
    database: str | Path = DATABASE,
) -> dict:
    item_id = str(ebay_id or "").strip()
    if shop_id <= 0 or not item_id:
        raise RestockAlertError("shopId and ebayId are required")
    with connect_database(database) as conn:
        row = conn.execute(
            """SELECT listing.productId, product.quantity, COALESCE(listing.stockPending, 0)
               FROM listings listing
               JOIN products product ON product.id=listing.productId
               WHERE listing.shopId=? AND CAST(listing.ebayId AS TEXT)=?""",
            (int(shop_id), item_id),
        ).fetchone()
        if row is None:
            raise RestockAlertError("listing is not linked to a supplier product")
        eligible = row[1] is not None and int(row[1]) <= 0
        if enabled and not eligible:
            raise RestockAlertError("restock alert is only available while the supplier product is out of stock")
        previous = bool(row[2])
        conn.execute(
            "UPDATE listings SET stockPending=? WHERE shopId=? AND CAST(ebayId AS TEXT)=?",
            (int(enabled), int(shop_id), item_id),
        )
    if previous != enabled:
        record_activity_event(
            shop_id,
            "stock",
            "restock_alert_enabled" if enabled else "restock_alert_disabled",
            "Restock email alert enabled" if enabled else "Restock email alert disabled",
            subject_type="ebay_listing",
            subject_id=item_id,
            source="web_listing_details",
            actor="user",
            before={"enabled": previous},
            after={"enabled": enabled},
            details={"productId": int(row[0])},
            database=database,
        )
    return {"enabled": bool(enabled), "eligible": eligible, "productId": int(row[0])}
