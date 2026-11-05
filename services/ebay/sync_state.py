from __future__ import annotations
from projects.seller_workspace.core.database import connect_database

import time
from dataclasses import dataclass
from decimal import Decimal
from enum import Enum
from pathlib import Path

from projects.seller_workspace.core.database import DATABASE, sqlite3
from projects.seller_workspace.services.ebay.activity import record_activity_event

UNAVAILABLE_LISTING_PRICE = Decimal("9.99")


def _canonical_price(value) -> str:
    return format(Decimal(str(value)).quantize(Decimal("0.01")), "f")



class SyncIntent(str, Enum):
    """Why Seller Workspace is considering an eBay listing update."""

    AUTOMATIC = "automatic"
    MANUAL_SELECTED = "manual_selected"
    MANUAL_ALL = "manual_all"


@dataclass(frozen=True)
class DesiredListingState:
    """State Seller Workspace wants eBay to have now."""

    quantity: int
    price: str


@dataclass(frozen=True)
class ObservedRemoteListingState:
    """State actually observed from eBay through a remote/API refresh."""

    quantity: int
    price: str
    observed_at: int


@dataclass(frozen=True)
class LastSubmittedListingState:
    """Last state successfully submitted to eBay by Seller Workspace.

    This is not proof of the current remote state: eBay can change quantity
    independently after a sale or another external event.
    """

    quantity: int
    price: str
    submitted_at: int


def load_last_submitted_listing_states(
    shop_id: int,
    *,
    database: str | Path = DATABASE,
) -> dict[str, LastSubmittedListingState]:
    """Return the last states confirmed after successful eBay submissions."""

    with connect_database(database) as conn:
        rows = conn.execute(
            """
            SELECT ebayId, quantity, price, lastSyncedAt
            FROM ebayListingSyncState
            WHERE shopId=?
            """,
            (int(shop_id),),
        ).fetchall()

    return {
        str(ebay_id): LastSubmittedListingState(
            quantity=int(quantity),
            price=str(price),
            submitted_at=int(last_synced_at),
        )
        for ebay_id, quantity, price, last_synced_at in rows
    }


def load_observed_remote_listing_states(
    shop_id: int,
    *,
    database: str | Path = DATABASE,
) -> dict[str, ObservedRemoteListingState]:
    """Return states actually observed from eBay.

    Only active listings carrying an API observation timestamp qualify as
    observed remote state.
    """

    try:
        with connect_database(database) as conn:
            rows = conn.execute(
                """
                SELECT ebayId, availableQuantity, currentPrice, lastSeenApiAt
                FROM ebayDiscoveredListings
                WHERE shopId=?
                  AND remoteState='active'
                  AND lastSeenApiAt IS NOT NULL
                """,
                (int(shop_id),),
            ).fetchall()
    except sqlite3.OperationalError:
        return {}

    result: dict[str, ObservedRemoteListingState] = {}

    for ebay_id, quantity, price, seen_at in rows:
        if quantity is None or price is None:
            # An incomplete observation is not authoritative enough to become
            # the complete remote commerce state.
            continue

        result[str(ebay_id)] = ObservedRemoteListingState(
            quantity=int(quantity),
            price=_canonical_price(price),
            observed_at=int(seen_at),
        )

    return result


def should_submit_listing_update(
    desired: DesiredListingState,
    observed_remote: ObservedRemoteListingState | None,
    last_submitted: LastSubmittedListingState | None,
    *,
    intent: SyncIntent | str = SyncIntent.AUTOMATIC,
) -> bool:
    """Decide whether desired state must be submitted to eBay.

    Manual synchronization is an explicit operator request and always submits
    the desired state. A previously observed remote quantity can become stale
    immediately after a sale, so it must not suppress that request.

    For automatic synchronization, remote state wins over last-submitted state
    only when it is newer than the last successful submission.
    """

    sync_intent = SyncIntent(intent)

    if sync_intent in {SyncIntent.MANUAL_SELECTED, SyncIntent.MANUAL_ALL}:
        return True

    remote_is_authoritative = (
        observed_remote is not None
        and (
            last_submitted is None
            or observed_remote.observed_at > last_submitted.submitted_at
        )
    )

    if remote_is_authoritative:
        return (
            observed_remote.quantity != desired.quantity
            or observed_remote.price != desired.price
        )

    if last_submitted is None:
        return True

    return (
        last_submitted.quantity != desired.quantity
        or last_submitted.price != desired.price
    )


def filter_changed_listing_rows(
    shop_id: int,
    rows,
    *,
    database: str | Path = DATABASE,
    intent: SyncIntent | str = SyncIntent.AUTOMATIC,
):
    """Keep rows whose desired state should be submitted to eBay.

    AUTOMATIC keeps delta-only behavior. Both manual intents deliberately
    reapply the requested state, including after a sale that happened more
    recently than the last inventory discovery.
    """

    values = list(rows or [])
    if not values:
        return []

    last_submitted = load_last_submitted_listing_states(
        shop_id,
        database=database,
    )
    observed_remote = load_observed_remote_listing_states(
        shop_id,
        database=database,
    )

    changed = []

    for original_row in values:
        row = original_row
        ebay_id = str(row[1])
        quantity = int(row[2])
        price = _canonical_price(row[3])

        if quantity <= 0:
            # Stock-zero listings use one explicit low sentinel price so they
            # do not consume an avoidable share of the seller's listing limit.
            sentinel = _canonical_price(UNAVAILABLE_LISTING_PRICE)
            if price != sentinel:
                row = (*row[:3], sentinel, *row[4:])
            price = sentinel

        desired = DesiredListingState(
            quantity=quantity,
            price=price,
        )

        if should_submit_listing_update(
            desired,
            observed_remote.get(ebay_id),
            last_submitted.get(ebay_id),
            intent=intent,
        ):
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
    with connect_database(database) as conn:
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
