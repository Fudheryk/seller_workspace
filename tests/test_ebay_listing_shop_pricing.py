from decimal import Decimal

import pytest

from projects.seller_workspace.services.ebay.listing.models import ListingContractError
from projects.seller_workspace.services.ebay.listing.shop_pricing import (
    calculate_shop_listing_price,
    calculate_shop_selling_price,
    get_shop_listing_pricing,
    upsert_shop_listing_pricing,
)
from projects.seller_workspace.tests.sqlite_test_support import ensure_core_parent_tables


def test_shop_pricing_round_trips_gsheet_values(tmp_path):
    database = tmp_path / "database.db"
    ensure_core_parent_tables(database, shop_ids=(1, 11))

    stored = upsert_shop_listing_pricing(1, "1,5", "eur", database=database)

    assert stored.default_margin == Decimal("1.5")
    assert stored.currency_code == "EUR"
    assert stored.default_pricing_mode == "percent"
    assert stored.default_amount is None
    assert get_shop_listing_pricing(1, database=database) == stored
    assert calculate_shop_listing_price("19.99", stored.default_margin) == Decimal("29.99")


def test_shop_pricing_stores_fixed_and_managed_defaults(tmp_path):
    database = tmp_path / "database.db"
    ensure_core_parent_tables(database, shop_ids=(1, 11))

    stored = upsert_shop_listing_pricing(
        1, "3", "eur", default_pricing_mode="fixe", default_amount="12,5", database=database
    )

    assert stored.default_pricing_mode == "amount"
    assert stored.default_amount == Decimal("12.50")
    assert calculate_shop_selling_price("20", stored) == Decimal("32.50")

    managed = upsert_shop_listing_pricing(
        1, "3", "EUR", default_pricing_mode="managed", database=database
    )
    assert managed.default_pricing_mode == "managed"
    with pytest.raises(ListingContractError, match="profit settings"):
        calculate_shop_selling_price("20", managed)


def test_shop_pricing_rejects_fixed_without_amount(tmp_path):
    with pytest.raises(ListingContractError, match="fixed euro markup"):
        upsert_shop_listing_pricing(
            1, "3", "EUR", default_pricing_mode="amount", database=tmp_path / "database.db"
        )


@pytest.mark.parametrize("margin", ["", "1", "0", "nan"])
def test_shop_pricing_rejects_invalid_margin(tmp_path, margin):
    with pytest.raises(ListingContractError, match="margin"):
        upsert_shop_listing_pricing(1, margin, "EUR", database=tmp_path / "database.db")
