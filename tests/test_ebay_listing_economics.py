import sqlite3
from decimal import Decimal

import pytest

from projects.seller_workspace.services.ebay.listing.models import ListingContractError
from projects.seller_workspace.services.ebay.listing_economics import (
    ShopProfitSettings,
    calculate_minimum_price,
    calculate_net_margin,
    calculate_required_net_margin,
    estimate_profit,
    advertising_rate_drift,
    get_listing_advertising_rates,
    get_listing_advertising_settings,
    get_product_draft_advertising_rate,
    get_shop_profit_settings,
    minimum_selling_price,
    save_listing_advertising_rate,
    save_product_draft_advertising_rate,
    save_shop_profit_settings,
)
from projects.seller_workspace.tests.sqlite_test_support import ensure_core_parent_tables


def test_profit_estimate_includes_advertising_variable_and_fixed_fees():
    settings = ShopProfitSettings(1, Decimal("12"), Decimal("0.35"), Decimal("3"))

    result = estimate_profit("18.40", "34.95", "EUR", settings)

    assert result["value"] == "10.96"
    assert result["marginPercent"] == "31.4"
    assert result["fees"] == {
        "advertisingRate": "3",
        "advertising": "1.05",
        "ebayVariableFeeRate": "12",
        "ebayVariableFee": "4.19",
        "ebayFixedFee": "0.35",
        "total": "5.59",
    }


def test_profit_settings_and_listing_advertising_override_are_persisted(tmp_path):
    database = tmp_path / "economics.db"
    ensure_core_parent_tables(database, shop_ids=(1, 11))

    settings = save_shop_profit_settings(1, "12,5", "0.35", "2", database=database)
    save_listing_advertising_rate(1, "398339327597", "4.5", database=database)
    save_product_draft_advertising_rate(1, 12, "3.5", listing_draft_id=8, database=database)

    assert get_shop_profit_settings(1, database=database) == settings
    assert get_listing_advertising_rates(1, ["398339327597"], database=database) == {"398339327597": Decimal("4.5")}
    assert get_product_draft_advertising_rate(1, 12, database=database) == Decimal("3.5")


def test_listing_advertising_settings_distinguish_managed_and_override(tmp_path):
    database = tmp_path / "economics.db"
    ensure_core_parent_tables(database, shop_ids=(1,))
    save_listing_advertising_rate(
        1, "111", "2", source="shop_settings", database=database
    )
    save_listing_advertising_rate(
        1, "222", "3.5", source="listing_override", database=database
    )

    assert get_listing_advertising_settings(1, ["111", "222"], database=database) == {
        "111": {"rate": Decimal("2.0"), "source": "shop_settings", "managed": True},
        "222": {"rate": Decimal("3.5"), "source": "listing_override", "managed": False},
    }


@pytest.mark.parametrize(
    "values",
    [("101", "0.35", "2"), ("12", "-1", "2"), ("12", "0.35", "nan")],
)
def test_invalid_profit_settings_are_rejected(tmp_path, values):
    with pytest.raises(ListingContractError):
        save_shop_profit_settings(1, *values, database=tmp_path / "invalid.db")


def test_profit_is_explicitly_unavailable_without_configured_fees():
    assert estimate_profit("10", "20", "EUR", None) == {
        "available": False,
        "reason": "profit_settings_missing",
    }


def test_minimum_selling_price_covers_supplier_cost_and_ebay_fees():
    settings = ShopProfitSettings(1, Decimal("10"), Decimal("0.35"), Decimal("2"))

    assert minimum_selling_price("80", settings) == Decimal("91.31")
    assert minimum_selling_price("80", settings, advertising_rate=Decimal("4.5")) == Decimal("93.98")
    assert minimum_selling_price("80", None) is None
    assert minimum_selling_price("bad", settings) is None


def test_calculate_minimum_price_uses_progressive_net_margin():
    settings = ShopProfitSettings(1, Decimal("10"), Decimal("0.35"), Decimal("2"))

    assert calculate_required_net_margin("20", settings) == Decimal("17.00")
    assert calculate_required_net_margin("100", settings) == Decimal("57.00")
    assert calculate_required_net_margin("160", settings) == Decimal("87.00")
    assert calculate_minimum_price("20", settings) == Decimal("42.44")
    assert calculate_minimum_price("100", settings) == Decimal("178.81")
    assert calculate_minimum_price("300", settings) == Decimal("519.72")
    assert calculate_net_margin("20", "42.44", settings) == Decimal("17.00")
    assert calculate_net_margin("100", "178.81", settings) == Decimal("57.00")
    estimate = estimate_profit("100", "178.81", "EUR", settings)
    assert estimate["requiredNetMargin"] == "57.00"
    assert estimate["meetsMinimumNetMargin"] is True


def test_progressive_margin_coefficients_round_trip_and_change_the_price(tmp_path):
    database = tmp_path / "economics.db"
    ensure_core_parent_tables(database, shop_ids=(1, 11))
    settings = save_shop_profit_settings(
        1,
        "10",
        "0.35",
        "2",
        margin_coefficient="0.4",
        margin_base="10",
        database=database,
    )

    stored = get_shop_profit_settings(1, database=database)
    assert stored == settings
    assert stored.margin_coefficient == Decimal("0.40")
    assert stored.margin_base == Decimal("10.00")
    assert calculate_required_net_margin("20", stored) == Decimal("18.00")
    assert calculate_minimum_price("20", stored) == Decimal("43.58")


def test_advertising_rate_drift_is_the_shop_setting_mismatch(tmp_path):
    database = tmp_path / "economics.db"
    ensure_core_parent_tables(database, shop_ids=(1, 11))
    save_shop_profit_settings(1, "10", "0.35", "2", database=database)
    with sqlite3.connect(database) as conn:
        conn.execute("""
            CREATE TABLE ebayDiscoveredListings (
                shopId INTEGER, ebayId TEXT, marketplaceId TEXT, remoteState TEXT
            )
            """)
        conn.execute(
            "INSERT INTO ebayDiscoveredListings VALUES (1, '111', 'EBAY_FR', 'active'), (1, '222', '', 'active')"
        )
    save_listing_advertising_rate(1, "111", "13.2", database=database)

    assert advertising_rate_drift(1, database=database) == [("111", "EBAY_FR"), ("222", "")]
    save_listing_advertising_rate(1, "111", "2", database=database)
    save_listing_advertising_rate(1, "222", "2", database=database)
    assert advertising_rate_drift(1, database=database) == []

    save_listing_advertising_rate(
        1, "111", "4", source="listing_override", database=database
    )
    assert advertising_rate_drift(1, database=database) == []

    save_listing_advertising_rate(
        1, "111", "3", source="ads_automation", database=database
    )
    assert advertising_rate_drift(1, database=database) == []
