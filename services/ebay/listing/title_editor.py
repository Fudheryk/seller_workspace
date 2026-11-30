from __future__ import annotations

import re
import time
import unicodedata
from pathlib import Path

from projects.seller_workspace.core.database import DATABASE, connect_database
from projects.seller_workspace.services.ebay.accounts import get_valid_access_token
from projects.seller_workspace.services.ebay.client import EbayClient
from projects.seller_workspace.services.ebay.config import load_ebay_config
from projects.seller_workspace.services.ebay.listing.listing_regeneration import (
    apply_listing_title_revision,
)
from projects.seller_workspace.services.ebay.listing.models import ListingContractError
from projects.seller_workspace.services.ebay.listing.pending_offer_client import (
    EbayPendingOfferClient,
)
from projects.seller_workspace.services.ebay.listing_protection import (
    assert_listings_writable,
)
from projects.seller_workspace.services.ebay.listing_routes import get_listing_routes
from projects.seller_workspace.services.ebay.performance_collection import (
    record_listing_observation,
)
from projects.seller_workspace.services.ebay.service import get_ebay_marketplace_site_id

MIN_INLINE_TITLE_LENGTH = 60
MAX_EBAY_TITLE_LENGTH = 80
_FORBIDDEN_VISIBLE_CHARACTERS = frozenset("!@*<>")
_EMOJI_RANGES = (
    (0x1F000, 0x1FAFF),
    (0x2600, 0x26FF),
    (0x2700, 0x27BF),
)


def normalize_inline_listing_title(value: object) -> str:
    title = unicodedata.normalize("NFC", str(value or ""))
    title = re.sub(r"\s+", " ", title).strip()
    if len(title) < MIN_INLINE_TITLE_LENGTH:
        raise ListingContractError(
            f"title must contain at least {MIN_INLINE_TITLE_LENGTH} characters"
        )
    if len(title) > MAX_EBAY_TITLE_LENGTH:
        raise ListingContractError(
            f"title must contain at most {MAX_EBAY_TITLE_LENGTH} characters"
        )
    forbidden = sorted({character for character in title if character in _FORBIDDEN_VISIBLE_CHARACTERS})
    if forbidden:
        raise ListingContractError(
            "title contains unsupported special characters: " + " ".join(forbidden)
        )
    for character in title:
        codepoint = ord(character)
        category = unicodedata.category(character)
        if category in {"Cc", "Cf", "Cs"} or any(
            start <= codepoint <= end for start, end in _EMOJI_RANGES
        ):
            raise ListingContractError("title contains an unsupported control character or emoji")
    return title


def _token_provider(shop_id: int, database: str | Path):
    def provider(force_refresh: bool = False) -> str:
        return get_valid_access_token(
            shop_id,
            force_refresh=force_refresh,
            database=str(database),
        )

    return provider


def _inventory_title(client: EbayPendingOfferClient, sku: str, marketplace_id: str) -> str:
    document = client.get_inventory_item(sku, marketplace_id)
    product = document.get("product") if isinstance(document, dict) else None
    return str(product.get("title") or "").strip() if isinstance(product, dict) else ""


def update_inline_listing_title(
    shop_id: int,
    ebay_id: object,
    title: object,
    *,
    database: str | Path = DATABASE,
) -> dict:
    item_id = str(ebay_id or "").strip()
    if shop_id <= 0 or not item_id.isdigit():
        raise ListingContractError("shopId and a numeric ebayId are required")
    normalized_title = normalize_inline_listing_title(title)
    assert_listings_writable(shop_id, [item_id], database=database)
    route = get_listing_routes(shop_id, [item_id], database=database).get(item_id)
    if route is None:
        raise ListingContractError("the listing has no safe eBay API route")

    token_provider = _token_provider(shop_id, database)
    inventory_client = None
    trading_client = None
    if route.api_model == "inventory":
        if not route.sku:
            raise ListingContractError("the Inventory listing has no SKU")
        inventory_client = EbayPendingOfferClient(token_provider)
        previous_title = _inventory_title(
            inventory_client, route.sku, route.marketplace_id
        )
    else:
        trading_client = EbayClient(
            load_ebay_config(
                shop_id,
                get_ebay_marketplace_site_id(route.marketplace_id),
            ),
            token_provider=token_provider,
        )
        previous_title = str(
            trading_client.get_listing_content(item_id).title or ""
        ).strip()
    if not previous_title:
        raise ListingContractError("the current eBay title could not be read")

    changed = previous_title != normalized_title
    if changed:
        apply_listing_title_revision(
            api_model=route.api_model,
            ebay_id=item_id,
            marketplace_id=route.marketplace_id,
            title=normalized_title,
            sku=route.sku,
            inventory_client=inventory_client,
            trading_client=trading_client,
        )
        if inventory_client is not None:
            verified_title = _inventory_title(
                inventory_client, str(route.sku), route.marketplace_id
            )
        else:
            verified_title = str(
                trading_client.get_listing_content(item_id).title or ""
            ).strip()
        if verified_title != normalized_title:
            raise ListingContractError(
                "eBay did not confirm the new title; the local title was not changed"
            )
    else:
        verified_title = previous_title

    observed_at = int(time.time())
    record_listing_observation(
        shop_id,
        item_id,
        {"title": previous_title},
        observed_at=observed_at,
        source="inline_title_before",
        database=database,
    )
    record_listing_observation(
        shop_id,
        item_id,
        {"title": verified_title},
        observed_at=observed_at + 1,
        source="inline_title_verified",
        database=database,
    )
    with connect_database(database) as conn:
        cursor = conn.execute(
            """
            UPDATE ebayDiscoveredListings
               SET title = ?, updated = strftime('%s', 'now')
             WHERE shopId = ? AND ebayId = ?
            """,
            (verified_title, shop_id, item_id),
        )
        if cursor.rowcount != 1:
            raise ListingContractError("the verified listing is missing from the local catalog")
    return {
        "ebayId": item_id,
        "marketplaceId": route.marketplace_id,
        "previousTitle": previous_title,
        "title": verified_title,
        "changed": changed,
        "length": len(verified_title),
    }
