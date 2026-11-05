from __future__ import annotations
from projects.seller_workspace.core.database import connect_database

from pathlib import Path

from projects.seller_workspace.core.database import DATABASE, sqlite3
from projects.seller_workspace.services.ebay.activity import record_activity_event
from projects.seller_workspace.services.ebay.discovered_listings import get_discovered_listing
from projects.seller_workspace.services.ebay.listing.models import ListingContractError
from projects.seller_workspace.services.ebay.listing_protection import (
    OPERATOR_HOLD,
    get_listing_protection,
    protect_listing,
)


def ignore_untracked_listing(
    shop_id: int, ebay_id: str, *, database: str | Path = DATABASE
) -> None:
    listing = _listing(shop_id, ebay_id, database)
    if listing.remote_state != "active" or listing.link_status != "untracked":
        raise ListingContractError("only an active unmonitored listing can be ignored")
    with connect_database(database) as conn:
        conn.execute(
            """
            UPDATE ebayDiscoveredListings
            SET linkStatus='ignored', updated=strftime('%s', 'now')
            WHERE shopId=? AND ebayId=? AND linkStatus='untracked'
            """,
            (shop_id, str(ebay_id)),
        )
    _activity(shop_id, str(ebay_id), listing.marketplace_id, "listing_ignored", "Listing ignored", database)


def restore_ignored_listing(
    shop_id: int, ebay_id: str, *, database: str | Path = DATABASE
) -> None:
    listing = _listing(shop_id, ebay_id, database)
    if listing.remote_state != "active" or listing.link_status != "ignored":
        raise ListingContractError("only an active ignored listing can be restored")
    with connect_database(database) as conn:
        conn.execute(
            """
            UPDATE ebayDiscoveredListings
            SET linkStatus='untracked', updated=strftime('%s', 'now')
            WHERE shopId=? AND ebayId=? AND linkStatus='ignored'
            """,
            (shop_id, str(ebay_id)),
        )
    _activity(shop_id, str(ebay_id), listing.marketplace_id, "listing_restored", "Ignored listing restored", database)


def pause_linked_listing(
    shop_id: int, ebay_id: str, *, database: str | Path = DATABASE
) -> None:
    listing = _listing(shop_id, ebay_id, database)
    if listing.remote_state != "active" or listing.link_status != "linked":
        raise ListingContractError("only an active monitored listing can be paused")
    existing = get_listing_protection(shop_id, str(ebay_id), database=database)
    if existing is not None and existing.reason != OPERATOR_HOLD:
        raise ListingContractError("this listing is isolated by eBay state and cannot be paused")
    protect_listing(
        shop_id,
        str(ebay_id),
        OPERATOR_HOLD,
        source="seller_web",
        details={"reason": "operator_pause"},
        database=database,
    )
    _activity(shop_id, str(ebay_id), listing.marketplace_id, "listing_paused", "Listing monitoring paused", database)


def resume_linked_listing(
    shop_id: int, ebay_id: str, *, database: str | Path = DATABASE
) -> None:
    listing = _listing(shop_id, ebay_id, database)
    protection = get_listing_protection(shop_id, str(ebay_id), database=database)
    if protection is None or protection.reason != OPERATOR_HOLD:
        raise ListingContractError("this listing is not paused by the operator")
    with connect_database(database) as conn:
        conn.execute(
            "DELETE FROM ebayListingProtections WHERE shopId=? AND ebayId=? AND reason=?",
            (shop_id, str(ebay_id), OPERATOR_HOLD),
        )
    _activity(shop_id, str(ebay_id), listing.marketplace_id, "listing_resumed", "Listing monitoring resumed", database)


def _listing(shop_id: int, ebay_id: str, database: str | Path):
    if shop_id <= 0 or not str(ebay_id).strip().isdigit():
        raise ListingContractError("shopId and numeric ebayId are required")
    listing = get_discovered_listing(shop_id, str(ebay_id), database=database)
    if listing is None:
        raise ListingContractError("eBay listing was not discovered for this shop")
    return listing


def _activity(shop_id, ebay_id, marketplace_id, action, title, database):
    record_activity_event(
        shop_id,
        "association",
        action,
        title,
        subject_type="ebay_listing",
        subject_id=ebay_id,
        marketplace_id=marketplace_id,
        source="seller_web",
        actor="user",
        details={"ebayWritePerformed": False},
        database=database,
    )
