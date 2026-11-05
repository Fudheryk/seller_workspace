from projects.seller_workspace.services.onbuy.mappings import map_check_winning


def test_winning_true_never_claims_that_no_competitor_exists():
    mapped = map_check_winning(
        {
            "results": [
                {
                    "sku": "SKU-1",
                    "price": "20.00",
                    "item_price": "20.00",
                    "delivery_price": "0.00",
                    "lead_price": "20.00",
                    "lead_item_price": "20.00",
                    "lead_delivery_price": "0.00",
                    "winning": True,
                }
            ]
        },
        currency="GBP",
        observed_at=100,
    )
    assert mapped["SKU-1"].state.value == "winning"
    assert not hasattr(mapped["SKU-1"], "competitor_count")
    assert mapped["SKU-1"].lead_offer.shipping_is_free is True


def test_false_with_lead_offer_means_competitor_ahead():
    mapped = map_check_winning(
        {
            "results": [
                {
                    "sku": "SKU-2",
                    "price": "25.00",
                    "item_price": "23.00",
                    "delivery_price": "2.00",
                    "lead_price": "21.00",
                    "lead_item_price": "18.00",
                    "lead_delivery_price": "3.00",
                    "winning": False,
                }
            ]
        },
        currency="GBP",
        observed_at=100,
    )
    assert mapped["SKU-2"].state.value == "competitor_ahead"
    assert str(mapped["SKU-2"].price_gap.amount) == "4.00"


def test_false_without_lead_offer_remains_unknown():
    mapped = map_check_winning(
        {"results": [{"sku": "SKU-3", "price": "25", "winning": False}]},
        currency="GBP",
        observed_at=100,
    )
    assert mapped["SKU-3"].state.value == "unknown"

