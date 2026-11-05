from decimal import Decimal

import pytest

from projects.seller_workspace.services.marketplaces.contracts import (
    ContractError,
    MarketplaceRef,
    Money,
    OfferPrice,
    SellerListing,
)
from projects.seller_workspace.services.marketplaces.pricing import PricingPolicy, calculate_price


def test_offer_price_requires_one_currency():
    with pytest.raises(ContractError):
        OfferPrice(Money(Decimal("10"), "GBP"), Money(Decimal("2"), "EUR"), None)


def test_unreliable_availability_is_not_a_sellable_quantity():
    with pytest.raises(ContractError):
        SellerListing(
            1,
            2,
            MarketplaceRef("ONBUY", "gb", "GBP", "en-GB", 2000),
            "test",
            "SKU-1",
            available=True,
            quantity=1,
            quantity_reliable=False,
        )


def test_pricing_fails_closed_when_onbuy_costs_are_unknown():
    result = calculate_price(
        Decimal("50"),
        "GBP",
        PricingPolicy(marketplace_fee_rate=None, fee_tax_rate=None, shipping_cost=None),
    )
    assert result.validated is False
    assert result.reason == "UNKNOWN_COSTS:marketplace_fee_rate,fee_tax_rate,shipping_cost"


def test_pricing_applies_discount_and_five_pound_floor():
    result = calculate_price(
        Decimal("50"),
        "GBP",
        PricingPolicy(
            marketplace_fee_rate=Decimal("0.13"),
            fee_tax_rate=Decimal("0.20"),
            shipping_cost=Decimal("3"),
        ),
    )
    assert result.validated is True
    assert result.supplier_cost == Decimal("46.50")
    assert result.expected_profit >= Decimal("5")


def test_cross_currency_pricing_requires_a_dated_rate():
    result = calculate_price(
        Decimal("50"),
        "EUR",
        PricingPolicy(
            marketplace_fee_rate=Decimal("0.13"),
            fee_tax_rate=Decimal("0.20"),
            shipping_cost=Decimal("3"),
        ),
        exchange_rate=Decimal("0.85"),
    )
    assert result.validated is False
    assert "dated_exchange_rate" in result.reason

