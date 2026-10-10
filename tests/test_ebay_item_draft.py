from dataclasses import replace
from decimal import Decimal

import pytest

from projects.seller_workspace.services.ebay.listing.item_draft import (
    ITEM_DRAFT_SCOPE,
    LISTING_WRITE_SCOPE,
    build_item_draft_preparation,
    has_item_draft_compatible_scope,
    require_item_draft_scope,
)
from projects.seller_workspace.services.ebay.listing.models import (
    AspectProposal,
    CategoryResolution,
    ListingContractError,
    ListingProposal,
    PreparedListingDraft,
)
from projects.seller_workspace.services.ebay.listing.repository import StoredListingDraft, StoredProductSource
from projects.seller_workspace.services.ebay.listing.shop_pricing import ShopListingPricing


def draft():
    return PreparedListingDraft(
        "EBAY_FR",
        "B0GGRD8XZ6",
        CategoryResolution("15280", "treadmill", "title"),
        ListingProposal(
            "Tapis de course pliable",
            "Un tapis de course pliable.",
            (AspectProposal("Marque", "Vannect", "source"), AspectProposal("Couleur", "Noir", "source")),
            ("https://images.example/main.jpg",),
            "https://images.example/main.jpg",
        ),
    )


def stored(status="VALIDATED_DRAFT"):
    snapshot = draft().to_dict()
    return StoredListingDraft(2, 1, "EBAY_FR", "B0GGRD8XZ6", snapshot, snapshot, status, 1, 1, 1)


def source(raw=None):
    return StoredProductSource(
        1,
        2,
        "amazon",
        "B0GGRD8XZ6",
        "https://www.amazon.co.uk/dp/B0GGRD8XZ6",
        raw or {"source_price": "99.995", "source_currency": "EUR"},
        {},
        "CANONICALIZED",
        1,
        1,
    )


def pricing():
    return ShopListingPricing(1, Decimal("3"), "EUR", 1, 1)


def test_builds_create_item_draft_payload_with_shop_margin():
    prepared = build_item_draft_preparation(stored(), draft(), source(), pricing())

    assert prepared.writes_performed == 0
    assert prepared.source_price == Decimal("99.995")
    assert prepared.selling_price == Decimal("299.99")
    assert prepared.payload["pricingSummary"]["price"] == {"currency": "EUR", "value": "299.99"}
    assert prepared.payload["categoryId"] == "15280"
    assert prepared.payload["format"] == "FIXED_PRICE"
    assert prepared.payload["product"]["brand"] == "Vannect"
    assert prepared.payload["product"]["aspects"][0] == {"name": "Marque", "values": ["Vannect"]}


def test_uses_marketplace_currency_while_reusing_shop_margin():
    gb_draft = replace(draft(), marketplace_id="EBAY_GB")
    gb_stored = replace(stored(), marketplace_id="EBAY_GB", current_snapshot=gb_draft.to_dict())
    gb_source = source({"source_price": "20", "source_currency": "GBP"})

    prepared = build_item_draft_preparation(gb_stored, gb_draft, gb_source, pricing())

    assert prepared.default_margin == Decimal("3")
    assert prepared.selling_price == Decimal("60.00")
    assert prepared.selling_currency == "GBP"
    assert prepared.payload["pricingSummary"]["price"]["currency"] == "GBP"


def test_rejects_cross_currency_price_without_explicit_conversion():
    with pytest.raises(ListingContractError, match="automatic exchange-rate conversion is not configured"):
        build_item_draft_preparation(
            stored(), draft(), source({"source_price": "20", "source_currency": "GBP"}), pricing()
        )


def test_requires_review_and_captured_price():
    with pytest.raises(ListingContractError, match="VALIDATED_DRAFT"):
        build_item_draft_preparation(stored("NEEDS_REVIEW"), draft(), source(), pricing())
    with pytest.raises(ListingContractError, match="capture the supplier page again"):
        build_item_draft_preparation(stored(), draft(), source({"source_currency": "GBP"}), pricing())
    with pytest.raises(ListingContractError, match="does not belong"):
        build_item_draft_preparation(stored(), draft(), source(), replace(pricing(), shop_id=11))


def test_requires_dedicated_item_draft_scope():
    require_item_draft_scope(f"basic {ITEM_DRAFT_SCOPE}")
    require_item_draft_scope(f"basic {LISTING_WRITE_SCOPE}")
    assert has_item_draft_compatible_scope(LISTING_WRITE_SCOPE) is True
    with pytest.raises(ListingContractError, match="Listing write scope"):
        require_item_draft_scope("https://api.ebay.com/oauth/api_scope sell.inventory")
