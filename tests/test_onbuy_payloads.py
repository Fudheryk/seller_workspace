from decimal import Decimal

import pytest

from projects.seller_workspace.services.onbuy.payloads import (
    OnBuyPayloadError,
    listing_update_payload,
    product_create_payload,
)


def test_update_payload_requires_a_real_numeric_quantity():
    with pytest.raises(OnBuyPayloadError):
        listing_update_payload(
            country_code="gb", seller_sku="SKU-1", price=Decimal("19.99"),
            quantity=1, quantity_reliable=False,
        )


def test_documented_update_payload_is_built_only_from_validated_inputs():
    payload = listing_update_payload(
        country_code="gb", seller_sku="SKU-1", price=Decimal("19.99"),
        quantity=1, quantity_reliable=True,
    )
    assert payload == {
        "country_code": "gb",
        "listings": [{"sku": "SKU-1", "price": 19.99, "stock": 1}],
    }


def test_product_creation_stays_fail_closed_until_test_contract_is_validated():
    with pytest.raises(OnBuyPayloadError):
        product_create_payload({})

