from datetime import datetime, timezone

from projects.seller_workspace.services.ebay.stock_strategy import (
    MarketplaceStockSettings,
    add_business_days_monday_to_saturday,
    auto_stock_should_be_available,
    get_marketplace_stock_settings,
    save_marketplace_stock_settings,
)


def test_marketplace_stock_settings_default_and_override(tmp_path):
    database = tmp_path / "stock.db"
    defaults = get_marketplace_stock_settings(1, "EBAY_FR", database=database)
    assert defaults.shipping_delay_business_days == 5
    assert defaults.minimum_auto_stock_confidence == 8
    assert defaults.default_stock_mode == "Suiveur"

    saved = save_marketplace_stock_settings(1, "EBAY_FR", 6, 10, "Auto", database=database)
    assert saved.to_dict() == {
        "marketplaceId": "EBAY_FR",
        "shippingDelayBusinessDays": 6,
        "minimumAutoStockConfidence": 10,
        "defaultStockMode": "Auto",
    }


def test_business_days_include_saturday_and_exclude_sunday():
    friday = datetime(2026, 9, 25, tzinfo=timezone.utc)
    assert add_business_days_monday_to_saturday(friday, 1).weekday() == 5
    assert add_business_days_monday_to_saturday(friday, 2).weekday() == 0


def test_auto_stock_requires_confidence_and_return_inside_shipping_window():
    now = int(datetime(2026, 9, 25, tzinfo=timezone.utc).timestamp())
    settings = MarketplaceStockSettings(1, "EBAY_FR", 5, 8)
    unavailable_since = now - (10 * 86400)

    assert auto_stock_should_be_available(
        unavailable_since=unavailable_since,
        average_unavailable_days=13,
        confidence_index=8,
        settings=settings,
        now=now,
    ) is True
    assert auto_stock_should_be_available(
        unavailable_since=unavailable_since,
        average_unavailable_days=20,
        confidence_index=8,
        settings=settings,
        now=now,
    ) is False
    assert auto_stock_should_be_available(
        unavailable_since=unavailable_since,
        average_unavailable_days=13,
        confidence_index=6,
        settings=settings,
        now=now,
    ) is False
