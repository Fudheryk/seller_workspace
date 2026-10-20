import sqlite3
from decimal import Decimal

import pytest

from projects.seller_workspace.services.ebay.client import EbayConfigurationError, EbaySellingSummary
from projects.seller_workspace.services.ebay.discovered_listings import initialize_discovered_listings_table
from projects.seller_workspace.services.ebay.exchange_rates import EurReferenceRates
from projects.seller_workspace.services.ebay.selling_limit import (
    assert_listing_updates_within_selling_limit,
    assert_new_listing_within_selling_limit,
    get_selling_limit_settings,
    initialize_selling_limit_schema,
    refresh_ebay_selling_limit,
    save_selling_limit_guard,
)


RATES = EurReferenceRates(
    "2026-10-08", {"EUR": Decimal("1"), "GBP": Decimal("0.8"), "USD": Decimal("1.2")}
)


class PrivilegeClient:
    def get_json(self, path):
        assert path == "/sell/account/v1/privilege/"
        return {"sellingLimit": {"amount": {"value": "100000", "currency": "GBP"}, "quantity": 10000}}


class SellingSummaryClient:
    def get_selling_summary(self):
        return EbaySellingSummary(Decimal("7452.89"), "GBP", 9174)


class BillionPrivilegeClient:
    def get_json(self, path):
        assert path == "/sell/account/v1/privilege/"
        return {
            "sellingLimit": {
                "amount": {"value": "1000000000", "currency": "GBP"},
                "quantity": 1000000000,
            }
        }


def database(tmp_path):
    path = tmp_path / "selling-limit.db"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE shops (id INTEGER PRIMARY KEY)")
        conn.execute("INSERT INTO shops VALUES (1)")
    initialize_discovered_listings_table(path)
    initialize_selling_limit_schema(path)
    return path


def test_ebay_limit_defaults_guard_to_95_percent(tmp_path):
    path = database(tmp_path)
    payload = refresh_ebay_selling_limit(
        1, database=path, client=PrivilegeClient(),
        trading_client=SellingSummaryClient(), rates=RATES,
    )
    assert payload["guardAmount"] == "95000"
    assert payload["currency"] == "GBP"
    assert payload["ebayLimit"]["amount"] == "100000"
    assert payload["usage"]["amountUsed"] == "92547.11"
    assert payload["usage"]["amountRemaining"] == "7452.89"
    assert payload["usage"]["quantityUsed"] == 826
    assert payload["usage"]["quantityRemaining"] == 9174


def test_real_ebay_limit_is_not_capped_at_legacy_100k(tmp_path):
    path = database(tmp_path)

    payload = refresh_ebay_selling_limit(
        1, database=path, client=BillionPrivilegeClient(),
        trading_client=SellingSummaryClient(), rates=RATES,
    )

    assert payload["maximumAmount"] == "1000000000"
    assert payload["guardAmount"] == "950000000"


def test_legacy_100k_guard_is_lifted_to_95_percent_of_real_limit(tmp_path):
    path = database(tmp_path)
    with sqlite3.connect(path) as conn:
        conn.execute(
            """UPDATE ebayShopSellingLimits
               SET guardAmount='100000', guardCurrency='GBP', guardUserConfigured=1
               WHERE shopId=1"""
        )

    payload = refresh_ebay_selling_limit(
        1, database=path, client=BillionPrivilegeClient(),
        trading_client=SellingSummaryClient(), rates=RATES, force=True,
    )

    assert payload["maximumAmount"] == "1000000000"
    assert payload["guardAmount"] == "950000000"


def test_price_and_stock_increases_are_blocked_before_global_guard(tmp_path):
    path = database(tmp_path)
    with sqlite3.connect(path) as conn:
        conn.execute(
            """INSERT INTO ebayDiscoveredListings
               (shopId, ebayId, marketplaceId, currentPrice, currency, availableQuantity, remoteState)
               VALUES (1, '123', 'EBAY_DE', '100', 'EUR', 1, 'active')"""
        )
    save_selling_limit_guard(1, "500", database=path)
    with pytest.raises(EbayConfigurationError, match="projected 560.00 GBP exceeds 500.00 GBP"):
        assert_listing_updates_within_selling_limit(
            1, [("Revise", "123", 1, "700")], database=path, rates=RATES
        )
    assert_listing_updates_within_selling_limit(
        1, [("Revise", "123", 0, "700")], database=path, rates=RATES
    )


def test_new_live_listing_uses_same_account_wide_guard(tmp_path):
    path = database(tmp_path)
    save_selling_limit_guard(1, "500", database=path)
    with pytest.raises(EbayConfigurationError, match="blocked publication"):
        assert_new_listing_within_selling_limit(
            1, 1, "700", "EUR", database=path, rates=RATES
        )
    assert_new_listing_within_selling_limit(1, 0, "700", "EUR", database=path, rates=RATES)
    assert get_selling_limit_settings(1, database=path, rates=RATES)["catalogExposureEstimate"] == "0.00"
