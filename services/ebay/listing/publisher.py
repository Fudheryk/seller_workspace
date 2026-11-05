from __future__ import annotations

import base64
import hashlib
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit

from projects.seller_workspace.services.ebay.listing.description_engine import (
    coerce_description_video_urls,
    render_ebay_description,
    render_inventory_item_description,
)
from projects.seller_workspace.services.ebay.listing.models import ListingContractError, PreparedListingDraft
from projects.seller_workspace.services.ebay.listing.product_identifiers import (
    BRAND_ASPECT_NAMES,
    MPN_ASPECT_NAMES,
    PRODUCT_IDENTIFIER_UNAVAILABLE,
    aspect_name,
    aspect_value,
)
from projects.seller_workspace.services.ebay.listing.repository import StoredListingDraft
from projects.seller_workspace.services.ebay.listing.seller_config import SellerMarketplaceConfig

MAX_SKU_LENGTH = 50
CANONICAL_SKU_PREFIX = "W3I-"
_CANONICAL_SKU_TOKEN_LENGTH = 16


@dataclass(frozen=True)
class PublicationDryRun:
    sku: str
    inventory_item_payload: dict
    offer_payload: dict
    writes_performed: int = 0
    fallback_return_policy_id: str = ""

    def to_dict(self) -> dict:
        return {
            "sku": self.sku,
            "inventory_item_payload": self.inventory_item_payload,
            "offer_payload": self.offer_payload,
            "writes_performed": self.writes_performed,
            "fallback_return_policy_id": self.fallback_return_policy_id,
        }


def generate_inventory_sku(identity_key: object) -> str:
    """Return the canonical provider- and marketplace-neutral Inventory SKU.

    ``identity_key`` identifies the application's immutable sellable unit (for
    example ``draft:836`` or ``listing:4589``), never a supplier product.  The
    opaque token deliberately prevents provider IDs, URLs and marketplace IDs
    from becoming part of the durable eBay routing key.
    """

    identity = str(identity_key or "").strip()
    if not identity:
        raise ListingContractError("inventory identity key is required")
    digest = hashlib.sha256(f"w3-inventory-v1\0{identity}".encode("utf-8")).digest()
    token = base64.b32encode(digest).decode("ascii").rstrip("=")
    return f"{CANONICAL_SKU_PREFIX}{token[:_CANONICAL_SKU_TOKEN_LENGTH]}"


def is_canonical_inventory_sku(value: object) -> bool:
    sku = str(value or "").strip().upper()
    return bool(re.fullmatch(r"W3I-[A-Z2-7]{16}", sku))


def build_inventory_item_payload(
    draft: PreparedListingDraft,
    image_urls: tuple[str, ...] | list[str],
    *,
    quantity: int,
    condition: str,
    video_ids: tuple[str, ...] | list[str] | None = None,
) -> dict:
    """Build the complete replace-style Inventory Item payload without I/O."""

    if quantity < 0:
        raise ListingContractError("inventory quantity must not be negative")
    normalized_condition = condition.strip().upper()
    if not normalized_condition:
        raise ListingContractError("inventory condition is required")
    urls = [_https_url(url) for url in image_urls]
    if not urls:
        raise ListingContractError("at least one eBay image URL is required")
    aspects = {aspect.name: [aspect.value] for aspect in draft.proposal.aspects if aspect.value is not None}
    product = {
        "title": draft.proposal.title,
        "description": render_inventory_item_description(draft.proposal),
        "aspects": aspects,
        "imageUrls": urls,
    }
    brand = aspect_value(draft, BRAND_ASPECT_NAMES)
    mpn = aspect_value(draft, MPN_ASPECT_NAMES)
    mpn_aspect_name = aspect_name(draft, MPN_ASPECT_NAMES)
    if brand and not mpn:
        # Safety net for CLI accept: eBay validates Brand/MPN as a pair.
        mpn = PRODUCT_IDENTIFIER_UNAVAILABLE.get(draft.marketplace_id)
        if mpn and mpn_aspect_name:
            aspects[mpn_aspect_name] = [mpn]
    if brand:
        product["brand"] = brand
    if brand and mpn:
        product["mpn"] = mpn
    ids = [
        str(item).strip()
        for item in (video_ids or ())
        if str(item).strip()
    ]
    if ids:
        product["videoIds"] = ids[:1]
    return {
        "availability": {"shipToLocationAvailability": {"quantity": quantity}},
        "condition": normalized_condition,
        "product": product,
    }


def build_offer_payload(
    draft: PreparedListingDraft,
    seller_config: SellerMarketplaceConfig,
    sku: str,
    *,
    price: Decimal | str | float,
    currency: str,
    quantity: int,
    image_urls: tuple[str, ...] | list[str] | None = None,
    video_urls: tuple[str, ...] | list[str] | None = None,
    supplier_layout: dict | None = None,
) -> dict:
    """Build all fields required before a fixed-price offer can be published."""

    if not seller_config.enabled:
        raise ListingContractError("seller marketplace configuration is disabled")
    if seller_config.marketplace_id != draft.marketplace_id:
        raise ListingContractError("seller configuration marketplace does not match the draft")
    if quantity < 0:
        raise ListingContractError("offer quantity must not be negative")
    amount = _positive_price(price)
    normalized_currency = currency.strip().upper()
    if not re.fullmatch(r"[A-Z]{3}", normalized_currency):
        raise ListingContractError("currency must be a three-letter ISO code")
    listing_images = tuple(image_urls) if image_urls is not None else draft.proposal.images
    return {
        "sku": sku,
        "marketplaceId": draft.marketplace_id,
        "format": "FIXED_PRICE",
        "availableQuantity": quantity,
        "categoryId": draft.category.selected_category_id,
        "merchantLocationKey": seller_config.inventory_location_key,
        "listingDuration": "GTC",
        "listingDescription": render_ebay_description(
            draft.proposal,
            template_name=draft.description_template,
            image_urls=listing_images,
            video_urls=coerce_description_video_urls(video_urls),
            marketplace_id=draft.marketplace_id,
            supplier_layout=supplier_layout,
            category_id=draft.category.selected_category_id,
        ),
        "listingPolicies": {
            "paymentPolicyId": seller_config.payment_policy_id,
            "fulfillmentPolicyId": seller_config.fulfillment_policy_id,
            "returnPolicyId": seller_config.return_policy_id,
        },
        "pricingSummary": {"price": {"currency": normalized_currency, "value": format(amount, "f")}},
    }


def build_publication_dry_run(
    stored: StoredListingDraft,
    draft: PreparedListingDraft,
    seller_config: SellerMarketplaceConfig,
    image_urls: tuple[str, ...] | list[str],
    *,
    quantity: int,
    condition: str,
    price: Decimal | str | float,
    currency: str,
    video_ids: tuple[str, ...] | list[str] | None = None,
    video_urls: tuple[str, ...] | list[str] | None = None,
    sku: str | None = None,
    supplier_layout: dict | None = None,
) -> PublicationDryRun:
    """Build both payloads and guarantee that no eBay write is performed."""

    if stored.status != "VALIDATED_DRAFT":
        raise ListingContractError("publication dry-run requires a VALIDATED_DRAFT")
    if stored.shop_id <= 0 or stored.marketplace_id != draft.marketplace_id or stored.source_id != draft.source_id:
        raise ListingContractError("stored draft identity does not match its current snapshot")
    sku = str(sku or "").strip() or generate_inventory_sku(f"draft:{stored.draft_id}")
    inventory_payload = build_inventory_item_payload(
        draft,
        image_urls,
        quantity=quantity,
        condition=condition,
        video_ids=video_ids,
    )
    offer_payload = build_offer_payload(
        draft,
        seller_config,
        sku,
        price=price,
        currency=currency,
        quantity=quantity,
        image_urls=image_urls,
        video_urls=video_urls,
        supplier_layout=supplier_layout,
    )
    return PublicationDryRun(
        sku, inventory_payload, offer_payload,
        fallback_return_policy_id=seller_config.fallback_return_policy_id,
    )


def _https_url(value: str) -> str:
    parsed = urlsplit(value)
    if parsed.scheme != "https" or not parsed.netloc:
        raise ListingContractError("publication image URL must be absolute HTTPS")
    return value


def _positive_price(value: Decimal | str | float) -> Decimal:
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ListingContractError("price must be a decimal number") from exc
    if not amount.is_finite() or amount <= 0:
        raise ListingContractError("price must be greater than zero")
    return amount
