from __future__ import annotations

from pathlib import Path
from typing import Callable

from projects.seller_workspace.core.database import DATABASE
from projects.seller_workspace.services.ebay.accounts import get_valid_access_token
from projects.seller_workspace.services.ebay.client import EbayApiError, EbayClient
from projects.seller_workspace.services.ebay.config import load_ebay_config
from projects.seller_workspace.services.ebay.inventory_client import EbayInventoryClient
from projects.seller_workspace.services.ebay.listing.optimization_campaign import (
    SourceListing,
    synchronize_source_listings,
)
from projects.seller_workspace.services.ebay.listing_audit_export import load_shop_listings
from projects.seller_workspace.services.ebay.service import get_ebay_marketplace_site_id


def synchronize_shop_optimization_source(
    shop_id: int,
    *,
    page_size: int = 100,
    max_fallback: int = 25,
    database: str | Path = DATABASE,
    progress: Callable[[int, int], None] | None = None,
) -> dict:
    """Read live content efficiently and persist one deduplicated optimization source."""

    if shop_id <= 0 or not 1 <= page_size <= 200 or max_fallback < 0:
        raise ValueError("invalid synchronization limits")
    database_value = str(database)
    bases = load_shop_listings(shop_id, database=database_value)
    if not bases:
        raise ValueError(f"no active eBay listing found for shop {shop_id}")
    clients: dict[str, EbayClient] = {}
    inventories: dict[str, EbayInventoryClient] = {}

    def token(force_refresh: bool = False) -> str:
        return get_valid_access_token(
            shop_id, force_refresh=force_refresh, database=database_value
        )

    def client(marketplace_id: str) -> EbayClient:
        if marketplace_id not in clients:
            clients[marketplace_id] = EbayClient(
                load_ebay_config(shop_id, get_ebay_marketplace_site_id(marketplace_id)),
                token_provider=token,
            )
        return clients[marketplace_id]

    def inventory(marketplace_id: str) -> EbayInventoryClient:
        if marketplace_id not in inventories:
            inventories[marketplace_id] = EbayInventoryClient(token)
        return inventories[marketplace_id]

    live_values = client(bases[0].marketplace_id).get_active_listing_contents(
        entries_per_page=page_size
    )
    wanted = {base.ebay_id for base in bases}
    live_by_id = {value.item_id: value for value in live_values if value.item_id in wanted}
    wanted_skus: dict[str, set[str]] = {}
    for base in bases:
        live = live_by_id.get(base.ebay_id)
        sku = (live.sku if live else "") or base.sku
        if sku:
            wanted_skus.setdefault(base.marketplace_id, set()).add(sku)
    inventory_by_key: dict[tuple[str, str], dict] = {}
    for marketplace_id, skus in sorted(wanted_skus.items()):
        for document in inventory(marketplace_id).get_inventory_items(marketplace_id):
            sku = str(document.get("sku") or "").strip()
            if sku in skus:
                inventory_by_key[(marketplace_id, sku)] = document

    missing = []
    for base in bases:
        live = live_by_id.get(base.ebay_id)
        if live is None:
            missing.append(base.ebay_id)
    if len(missing) > max_fallback:
        raise ValueError(
            f"bulk read incomplete: {len(missing)} GetItem calls required "
            f"(limit {max_fallback}); nothing persisted"
        )

    source_rows = []
    skipped_listings: list[dict[str, str]] = []
    fallback_count = 0
    for index, base in enumerate(bases, start=1):
        live = live_by_id.get(base.ebay_id)
        sku = (live.sku if live else "") or base.sku
        aspects = _inventory_aspects(inventory_by_key.get((base.marketplace_id, sku)))
        if live is None:
            try:
                live = client(base.marketplace_id).get_listing_content(base.ebay_id)
                fallback_count += 1
            except EbayApiError as exc:
                message = str(exc)
                if not any(
                    code in message for code in ("21920396", "21920397", "21920398")
                ):
                    raise
                skipped_listings.append({
                    "ebayId": base.ebay_id,
                    "marketplaceId": base.marketplace_id,
                    "reason": message,
                })
                if progress:
                    progress(index, len(bases))
                continue
        if not aspects:
            aspects = {}
            for name, value in live.aspects:
                aspects.setdefault(name, []).append(value)
        source_rows.append(SourceListing(
            ebay_id=base.ebay_id,
            marketplace_id=base.marketplace_id,
            category_id=live.category_id or base.db_category_id,
            category_name=live.category_name or base.db_category_name,
            sku=live.sku or sku,
            title=live.title,
            description_html=live.description_html,
            aspects=aspects,
        ))
        if progress:
            progress(index, len(bases))
    result = synchronize_source_listings(shop_id, source_rows, database=database)
    result["getItemFallbackCount"] = fallback_count
    result["skippedListingCount"] = len(skipped_listings)
    result["skippedListings"] = skipped_listings
    return result


def _inventory_aspects(document: dict | None) -> dict[str, list[str]]:
    product = document.get("product") if isinstance(document, dict) else None
    raw = product.get("aspects") if isinstance(product, dict) else None
    if not isinstance(raw, dict):
        return {}
    return {
        str(name).strip(): [str(value).strip() for value in values if str(value).strip()]
        for name, values in raw.items()
        if str(name).strip() and isinstance(values, list)
    }
