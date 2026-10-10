from __future__ import annotations

import time
from decimal import Decimal
from pathlib import Path

from projects.seller_workspace.core.database import DATABASE, sqlite3
from projects.seller_workspace.services.ebay.activity import record_activity_event

UNAVAILABLE_LISTING_PRICE = Decimal("9.99")


def _canonical_price(value) -> str:
    return format(Decimal(str(value)).quantize(Decimal("0.01")), "f")


def filter_changed_listing_rows(
    shop_id: int,
    rows,
    *,
    database: str | Path = DATABASE,
):
    """Keep rows whose canonical price or stock differs from the last eBay success."""

    values = list(rows or [])
    if not values:
        return []
    with sqlite3.connect(database) as conn:
        sync_state = {
            str(ebay_id): (int(quantity), str(price), int(last_synced_at))
            for ebay_id, quantity, price, last_synced_at in conn.execute(
                """
                SELECT ebayId, quantity, price, lastSyncedAt
                FROM ebayListingSyncState
                WHERE shopId = ?
                """,
                (shop_id,),
            )
        }
        live_state = {}
        try:
            live_state = {
                str(ebay_id): (quantity, price, int(seen_at))
                for ebay_id, quantity, price, seen_at in conn.execute(
                    """SELECT ebayId, availableQuantity, currentPrice, lastSeenApiAt
                       FROM ebayDiscoveredListings
                       WHERE shopId=? AND remoteState='active' AND lastSeenApiAt IS NOT NULL""",
                    (shop_id,),
                )
            }
        except sqlite3.OperationalError:
            pass
    state = {}
    for ebay_id, (quantity, price, synced_at) in sync_state.items():
        live = live_state.get(ebay_id)
        if live and live[2] > synced_at:
            live_quantity = int(live[0]) if live[0] is not None else quantity
            live_price = _canonical_price(live[1]) if live[1] is not None else price
            state[ebay_id] = (live_quantity, live_price)
        else:
            state[ebay_id] = (quantity, price)
    changed = []
    for row in values:
        ebay_id = str(row[1])
        quantity = int(row[2])
        price = _canonical_price(row[3])
        if quantity <= 0:
            # Stock-zero listings use one explicit low sentinel price so they
            # do not consume an avoidable share of the seller's listing limit.
            # As soon as stock returns, the caller supplies the normal price
            # calculated from the listing rule again.
            sentinel = _canonical_price(UNAVAILABLE_LISTING_PRICE)
            if price != sentinel:
                row = (*row[:3], sentinel, *row[4:])
            price = sentinel
        previous = state.get(ebay_id)
        if previous != (quantity, price):
            changed.append(row)
    return changed


def record_listing_sync_success(
    shop_id: int,
    rows,
    updated_item_ids,
    *,
    now: int | None = None,
    database: str | Path = DATABASE,
) -> int:
    """Persist only ItemIDs confirmed by eBay so failed rows remain eligible."""

    successful_ids = {str(item_id) for item_id in updated_item_ids or []}
    successful_rows = {
        str(row[1]): (int(row[2]), _canonical_price(row[3])) for row in rows or [] if str(row[1]) in successful_ids
    }
    if not successful_rows:
        return 0
    synced_at = int(time.time()) if now is None else int(now)
    with sqlite3.connect(database) as conn:
        previous = {
            str(ebay_id): (int(quantity), str(price))
            for ebay_id, quantity, price in conn.execute(
                "SELECT ebayId, quantity, price FROM ebayListingSyncState WHERE shopId=?",
                (shop_id,),
            ).fetchall()
        }
        conn.executemany(
            """
            INSERT INTO ebayListingSyncState (
                shopId, ebayId, quantity, price, lastSyncedAt
            ) VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(shopId, ebayId) DO UPDATE SET
                quantity = excluded.quantity,
                price = excluded.price,
                lastSyncedAt = excluded.lastSyncedAt,
                updated = excluded.lastSyncedAt
            """,
            [(shop_id, ebay_id, quantity, price, synced_at) for ebay_id, (quantity, price) in successful_rows.items()],
        )
        contexts = _activity_contexts(conn, shop_id, successful_rows)
    for ebay_id, (quantity, price) in successful_rows.items():
        previous_value = previous.get(ebay_id)
        context = contexts.get(ebay_id, {})
        common = {
            "subject_type": "ebay_listing",
            "subject_id": ebay_id,
            "marketplace_id": context.get("marketplace_id", ""),
            "source": "automatic_sync",
            "actor": "system",
            "details": {"reference": context.get("reference", "")},
            "created_at": synced_at,
            "database": database,
        }
        if previous_value is None or previous_value[0] != quantity:
            record_activity_event(
                shop_id,
                "stock",
                "stock_updated",
                context.get("title") or "Stock updated",
                before={"quantity": previous_value[0]} if previous_value else None,
                after={"quantity": quantity},
                source_key=f"listing_sync:{shop_id}:{ebay_id}:{synced_at}:stock",
                **common,
            )
        if previous_value is None or previous_value[1] != price:
            record_activity_event(
                shop_id,
                "price",
                "price_updated",
                context.get("title") or "Price updated",
                before={"price": previous_value[1]} if previous_value else None,
                after={"price": price},
                source_key=f"listing_sync:{shop_id}:{ebay_id}:{synced_at}:price",
                **common,
            )
    return len(successful_rows)


def _activity_contexts(conn, shop_id: int, successful_rows: dict) -> dict[str, dict[str, str]]:
    if not successful_rows:
        return {}
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not {"listings", "products"} <= tables:
        return {}
    has_routes = "ebayListingRoutes" in tables
    marketplace = "COALESCE(route.marketplaceId, '')" if has_routes else "''"
    route_join = (
        "LEFT JOIN ebayListingRoutes route ON route.shopId=listing.shopId "
        "AND route.ebayId=CAST(listing.ebayId AS TEXT)"
        if has_routes
        else ""
    )
    placeholders = ",".join("?" for _ in successful_rows)
    rows = conn.execute(
        f"""
        SELECT CAST(listing.ebayId AS TEXT), product.title, product.reference, {marketplace}
        FROM listings listing
        JOIN products product ON product.id=listing.productId
        {route_join}
        WHERE listing.shopId=? AND CAST(listing.ebayId AS TEXT) IN ({placeholders})
        """,
        (shop_id, *successful_rows),
    ).fetchall()
    return {
        str(row[0]): {
            "title": str(row[1] or ""),
            "reference": str(row[2] or ""),
            "marketplace_id": str(row[3] or ""),
        }
        for row in rows
    }
