from decimal import Decimal
import sqlite3

from projects.seller_workspace.services.ebay.listing_economics import (
    get_marketplace_profit_settings,
    list_marketplace_profit_settings,
    save_marketplace_profit_settings,
    save_shop_profit_settings,
)
from projects.seller_workspace.services.ebay.listing_pricing import apply_listing_markups
from projects.seller_workspace.services.ebay.service import _apply_price_change_guard
from projects.seller_workspace.tests.sqlite_test_support import ensure_core_parent_tables


def test_marketplace_profit_settings_override_shop_fallback(tmp_path):
    database = tmp_path / "database.db"
    ensure_core_parent_tables(database, shop_ids=(1, 11))
    legacy = save_shop_profit_settings(
        1, "12", "0.35", "2", margin_coefficient="0.5", margin_base="7",
        database=database,
    )
    german = save_marketplace_profit_settings(
        1, "ebay_de", "11", "0.45", "4", margin_coefficient="0.7",
        margin_base="9", database=database,
    )

    assert german.marketplace_id == "EBAY_DE"
    assert german.ebay_variable_fee_rate == Decimal("11.0")
    assert get_marketplace_profit_settings(1, "EBAY_DE", database=database) == german
    assert get_marketplace_profit_settings(1, "EBAY_FR", database=database) == legacy


def test_marketplace_profit_settings_can_disable_legacy_fallback(tmp_path):
    database = tmp_path / "database.db"
    ensure_core_parent_tables(database, shop_ids=(1, 11))
    save_shop_profit_settings(1, "12", "0.35", "2", database=database)
    save_marketplace_profit_settings(1, "EBAY_GB", "13", "0.30", "3", database=database)

    assert get_marketplace_profit_settings(
        1, "EBAY_FR", fallback_to_shop=False, database=database
    ) is None
    values = list_marketplace_profit_settings(1, database=database)
    assert list(values) == ["EBAY_GB"]
    assert values["EBAY_GB"].default_advertising_rate == Decimal("3.0")


def test_managed_listing_price_uses_its_route_marketplace(tmp_path):
    database = tmp_path / "database.db"
    with sqlite3.connect(database) as conn:
        conn.executescript(
            """
            CREATE TABLE shops (id INTEGER PRIMARY KEY);
            CREATE TABLE products (id INTEGER PRIMARY KEY, price REAL);
            CREATE TABLE listings (
                shopId INTEGER, productId INTEGER, ebayId TEXT, margin REAL
            );
            CREATE TABLE ebayListingRoutes (
                shopId INTEGER, ebayId TEXT, ebayAccountId INTEGER,
                marketplaceId TEXT, apiModel TEXT, offerId TEXT, sku TEXT
            );
            INSERT INTO shops VALUES (1);
            INSERT INTO products VALUES (1, 100), (2, 100);
            INSERT INTO listings VALUES (1, 1, '111', 3), (1, 2, '222', 3);
            INSERT INTO ebayListingRoutes VALUES
                (1, '111', NULL, 'EBAY_DE', 'trading', NULL, NULL),
                (1, '222', NULL, 'EBAY_FR', 'trading', NULL, NULL);
            """
        )
    save_marketplace_profit_settings(
        1, "EBAY_DE", "10", "0", "2", margin_coefficient="0.5",
        margin_base="7", database=database,
    )
    save_marketplace_profit_settings(
        1, "EBAY_FR", "15", "0", "5", margin_coefficient="0.5",
        margin_base="7", database=database,
    )

    result = apply_listing_markups(
        1, ["111", "222"], managed=True, database=database
    )

    prices = {item["ebayId"]: item["targetPrice"] for item in result["listings"]}
    assert prices == {"111": "178.41", "222": "196.25"}

    allowed, warnings = _apply_price_change_guard(
        1,
        [("Revise", "111", 1, "120"), ("Revise", "222", 1, "120")],
        database=database,
    )
    assert allowed == [("Revise", "111", 1, "120")]
    assert len(warnings) == 1
    assert "listing 222" in warnings[0]
