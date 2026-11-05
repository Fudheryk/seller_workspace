from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit

from projects.seller_workspace.core.database import DATABASE
from projects.seller_workspace.services.ebay.listing.description_engine import (
    render_ebay_description,
    video_urls_from_canonical_payload,
)
from projects.seller_workspace.services.ebay.listing.vevor_supplier_layout import supplier_layout_from_payload
from projects.seller_workspace.services.ebay.listing.models import ListingContractError, PreparedListingDraft
from projects.seller_workspace.services.ebay.listing.repository import StoredListingDraft, StoredProductSource
from projects.seller_workspace.services.ebay.listing.shop_pricing import (
    ShopListingPricing,
    calculate_shop_selling_price,
)

ITEM_DRAFT_SCOPE = "https://api.ebay.com/oauth/api_scope/sell.item.draft"
LISTING_WRITE_SCOPE = "https://api.ebay.com/oauth/api_scope/sell.listing"
ITEM_DRAFT_COMPATIBLE_SCOPES = frozenset({ITEM_DRAFT_SCOPE, LISTING_WRITE_SCOPE})
_ASPECT_NORMALIZER = re.compile(r"[^a-z0-9]+")
MARKETPLACE_CURRENCIES = {
    "EBAY_FR": "EUR",
    "EBAY_DE": "EUR",
    "EBAY_GB": "GBP",
    "EBAY_US": "USD",
}


@dataclass(frozen=True)
class ItemDraftPreparation:
    payload: dict
    source_price: Decimal
    source_currency: str
    default_margin: Decimal
    selling_price: Decimal
    selling_currency: str
    writes_performed: int = 0

    def to_dict(self) -> dict:
        return {
            "payload": self.payload,
            "pricing": {
                "source_price": format(self.source_price, "f"),
                "source_currency": self.source_currency,
                "default_margin": format(self.default_margin, "f"),
                "selling_price": format(self.selling_price, "f"),
                "selling_currency": self.selling_currency,
                "formula": "source_price * shop_default_margin",
            },
            "writes_performed": self.writes_performed,
        }


def build_item_draft_preparation(
    stored: StoredListingDraft,
    draft: PreparedListingDraft,
    source: StoredProductSource,
    pricing: ShopListingPricing,
    *,
    condition: str = "NEW",
    database: str | Path = DATABASE,
) -> ItemDraftPreparation:
    """Build one createItemDraft payload without calling eBay."""

    if stored.status != "VALIDATED_DRAFT":
        raise ListingContractError("createItemDraft requires a VALIDATED_DRAFT")
    if stored.shop_id != pricing.shop_id:
        raise ListingContractError("shop pricing does not belong to the listing draft shop")
    if stored.marketplace_id != draft.marketplace_id or stored.source_id != draft.source_id:
        raise ListingContractError("stored draft identity does not match its current snapshot")
    if source.source_id != stored.source_id:
        raise ListingContractError("source capture does not belong to the listing draft")

    source_price = _positive_decimal(source.raw_payload.get("source_price"), "source capture price")
    source_currency = _currency(source.raw_payload.get("source_currency"), "source capture currency")
    selling_currency = marketplace_currency(stored.marketplace_id)
    if source_currency != selling_currency:
        raise ListingContractError(
            f"source currency {source_currency} does not match {stored.marketplace_id} "
            f"currency {selling_currency}; automatic exchange-rate conversion is not configured"
        )
    selling_price = _selling_price_for_shop_default(
        source_price, pricing, marketplace_id=stored.marketplace_id, database=database
    )
    image_urls = [_https_url(url) for url in draft.proposal.images]
    if not image_urls:
        raise ListingContractError("at least one product image is required")

    product = {
        "title": draft.proposal.title,
        "description": render_ebay_description(
            draft.proposal,
            template_name=draft.description_template,
            marketplace_id=draft.marketplace_id,
            video_urls=video_urls_from_canonical_payload(source.canonical_payload),
            supplier_layout=supplier_layout_from_payload(source.canonical_payload),
            category_id=draft.category.selected_category_id,
        ),
        "imageUrls": image_urls,
        "aspects": [
            {"name": aspect.name, "values": [aspect.value]}
            for aspect in draft.proposal.aspects
            if aspect.value is not None
        ],
    }
    brand = _aspect_value(draft, {"brand", "marque", "marke"})
    if brand:
        product["brand"] = brand

    normalized_condition = condition.strip().upper()
    if not normalized_condition:
        raise ListingContractError("item draft condition is required")
    payload = {
        "categoryId": draft.category.selected_category_id,
        "condition": normalized_condition,
        "format": "FIXED_PRICE",
        "pricingSummary": {
            "price": {
                "currency": selling_currency,
                "value": format(selling_price, "f"),
            }
        },
        "product": product,
    }
    return ItemDraftPreparation(
        payload=payload,
        source_price=source_price,
        source_currency=source_currency,
        default_margin=pricing.default_margin,
        selling_price=selling_price,
        selling_currency=selling_currency,
    )


def require_item_draft_scope(scopes: str) -> None:
    granted = set(scopes.split())
    if not ITEM_DRAFT_COMPATIBLE_SCOPES.intersection(granted):
        raise ListingContractError(
            "connected eBay account is missing an eBay Listing write scope; "
            "enable sell.listing on the eBay RuName, add it to EBAY_OAUTH_SCOPES, "
            "then reconnect the shop"
        )


def has_item_draft_compatible_scope(scopes: str) -> bool:
    """Accept the historic draft scope or eBay's currently assigned Listing write scope."""

    return bool(ITEM_DRAFT_COMPATIBLE_SCOPES.intersection(scopes.split()))


def marketplace_currency(marketplace_id: str) -> str:
    try:
        return MARKETPLACE_CURRENCIES[marketplace_id]
    except KeyError as exc:
        raise ListingContractError(f"unsupported marketplace currency: {marketplace_id}") from exc


def _selling_price_for_shop_default(
    source_price: Decimal,
    pricing: ShopListingPricing,
    *,
    marketplace_id: str,
    database: str | Path,
) -> Decimal:
    mode = str(pricing.default_pricing_mode or "percent").strip().lower()
    if mode == "managed":
        from projects.seller_workspace.services.ebay.listing_economics import (
            calculate_minimum_price,
            get_marketplace_profit_settings,
        )

        settings = get_marketplace_profit_settings(
            pricing.shop_id, marketplace_id, database=database
        )
        if settings is None:
            raise ListingContractError(
                "configure eBay fees and the progressive margin in Settings before publishing a managed price"
            )
        target = calculate_minimum_price(source_price, settings)
        if target is None or target <= 0:
            raise ListingContractError("unable to compute the managed minimum price")
        if target <= source_price:
            raise ListingContractError("managed eBay price must be greater than the supplier cost")
        return target
    return calculate_shop_selling_price(source_price, pricing)


def _positive_decimal(value: object, field: str) -> Decimal:
    try:
        parsed = Decimal(str(value).strip().replace(",", "."))
    except Exception as exc:
        raise ListingContractError(
            f"{field} is missing or invalid; capture the supplier page again with the current extension/server"
        ) from exc
    if not parsed.is_finite() or parsed <= 0:
        raise ListingContractError(f"{field} must be greater than zero")
    return parsed


def _currency(value: object, field: str) -> str:
    parsed = str(value or "").strip().upper()
    if not re.fullmatch(r"[A-Z]{3}", parsed):
        raise ListingContractError(f"{field} must be a three-letter ISO code")
    return parsed


def _https_url(value: str) -> str:
    parsed = urlsplit(value)
    if parsed.scheme != "https" or not parsed.netloc:
        raise ListingContractError("item draft image URL must be absolute HTTPS")
    return value


def _aspect_value(draft: PreparedListingDraft, names: set[str]) -> str | None:
    for aspect in draft.proposal.aspects:
        normalized = _ASPECT_NORMALIZER.sub(" ", _ascii_fold(aspect.name)).strip()
        if normalized in names and aspect.value:
            return aspect.value
    return None


def _ascii_fold(value: str) -> str:
    folded = unicodedata.normalize("NFKD", value.casefold())
    return "".join(character for character in folded if not unicodedata.combining(character))
