from decimal import Decimal

import pytest
import sqlite3

from projects.seller_workspace.services.ebay.listing.models import ListingContractError
from projects.seller_workspace.services.ebay.listing.shop_pricing import upsert_shop_listing_pricing
from projects.seller_workspace.services.ebay.listing_pricing import (
    apply_listing_markups,
    calculate_sale_price,
    ensure_listing_pricing_schema,
    get_listing_markups,
    implied_percent,
    listing_sale_price_sql,
    normalize_markup,
)
from projects.seller_workspace.shop.export import fetch_listing_products


def _database(tmp_path):
    database = tmp_path / "markup.db"
    with sqlite3.connect(database) as conn:
        conn.executescript(
            """
            CREATE TABLE shops (id INTEGER PRIMARY KEY);
            CREATE TABLE products (id INTEGER PRIMARY KEY, quantity INTEGER, title TEXT, price REAL);
            CREATE TABLE listings (
                shopId INTEGER, productId INTEGER, ebayId TEXT, quantityId INTEGER, margin REAL
            );
            CREATE TABLE shopParameters (shopId INTEGER, defaultQuantity INTEGER, shippingDelay INTEGER);
            CREATE TABLE quantities (id INTEGER, label TEXT);
            CREATE TABLE LastUnavailableTracking (
                productId INTEGER, idx_unavail INTEGER, max_updated INTEGER, restock INTEGER
            );
            CREATE TABLE shopFeatures (shopId INTEGER, featureId INTEGER, start INTEGER, end INTEGER);
            CREATE TABLE features (id INTEGER, functionName TEXT);
            INSERT INTO shops VALUES (1);
            INSERT INTO products VALUES (42, 2, 'Product', 119.90);
            INSERT INTO listings VALUES (1, 42, '111', 1, 3.0);
            INSERT INTO shopParameters VALUES (1, 1, 2);
            INSERT INTO quantities VALUES (1, 'Suiveur');
            """
        )
    return database


def test_percent_markup_is_applied_to_supplier_cost():
    assert calculate_sale_price("100", "percent", "50") == Decimal("150.00")
    assert calculate_sale_price("119.90", "percent", "200") == Decimal("359.70")
    assert implied_percent("100", "150") == Decimal("50.0")


def test_stock_modes_follow_supplier_default_or_auto_rules(tmp_path):
    database = _database(tmp_path)
    from projects.seller_workspace.services.ebay.discovered_listings import initialize_discovered_listings_table
    from projects.seller_workspace.services.ebay.initial_scrape import initialize_initial_scrape_schema
    from projects.seller_workspace.services.ebay.listing_protection import initialize_listing_protection_table

    initialize_discovered_listings_table(database)
    initialize_listing_protection_table(database)
    initialize_initial_scrape_schema(database)
    with sqlite3.connect(database) as conn:
        conn.execute(
            "INSERT INTO ebayInitialScrapeRequests (shopId, productId, reason, status) "
            "VALUES (1, 42, 'test', 'completed')"
        )
        conn.execute("INSERT INTO quantities VALUES (2, 'Toujours')")
        conn.execute("INSERT INTO quantities VALUES (3, 'Auto')")
        conn.execute("UPDATE products SET quantity=3 WHERE id=42")
        conn.execute("UPDATE shopParameters SET defaultQuantity=7 WHERE shopId=1")
        conn.execute("UPDATE listings SET quantityId=1")
        assert fetch_listing_products(conn.cursor(), 1)[0][2] == 3
        conn.execute("UPDATE listings SET quantityId=2")
        assert fetch_listing_products(conn.cursor(), 1)[0][2] == 7
        conn.execute("UPDATE listings SET quantityId=3")
        assert fetch_listing_products(conn.cursor(), 1)[0][2] == 3


def test_euro_and_fixed_markup_stay_above_cost():
    assert calculate_sale_price("22.94", "amount", "45.88") == Decimal("68.82")
    assert calculate_sale_price("22.94", "fixed", "68.82") == Decimal("68.82")
    with pytest.raises(ListingContractError, match="greater than 0"):
        normalize_markup("amount", "0")
    with pytest.raises(ListingContractError, match="greater than the supplier cost"):
        normalize_markup("fixed", "22.94", cost=Decimal("22.94"))
    with pytest.raises(ListingContractError, match="between 0.1 and 900"):
        normalize_markup("percent", "0.09")
    with pytest.raises(ListingContractError, match="between 0.1 and 900"):
        normalize_markup("percent", "900.1")


def test_listing_markup_round_trips_and_supports_undo(tmp_path):
    database = _database(tmp_path)
    upsert_shop_listing_pricing(1, "3", "EUR", database=database)
    ensure_listing_pricing_schema(database)
    markup = get_listing_markups(1, ["111"], database=database)["111"]
    assert markup.mode == "percent"
    assert markup.is_default is True
    assert markup.target_price == Decimal("359.70")

    updated = apply_listing_markups(
        1, ["111"], mode="amount", value="45.88", database=database
    )
    assert updated["listings"][0]["targetPrice"] == "165.78"
    stored = get_listing_markups(1, ["111"], database=database)["111"]
    assert stored.mode == "amount"
    assert stored.is_default is False

    apply_listing_markups(
        1, ["111"], restore=updated["previous"], database=database
    )
    restored = get_listing_markups(1, ["111"], database=database)["111"]
    assert restored.mode == "percent"
    assert restored.target_price == Decimal("359.70")


def test_managed_price_uses_shop_fees_and_refreshes_when_cost_changes(tmp_path):
    database = _database(tmp_path)
    from projects.seller_workspace.services.ebay.listing_economics import save_shop_profit_settings
    from projects.seller_workspace.services.ebay.listing_pricing import refresh_managed_listing_prices

    save_shop_profit_settings(1, "10", "0.35", "2", "17", database=database)
    with sqlite3.connect(database) as conn:
        conn.execute("UPDATE products SET price = 20 WHERE id = 42")
    applied = apply_listing_markups(1, ["111"], managed=True, database=database)
    assert applied["listings"][0]["managed"] is True
    assert applied["preview"]["toPrice"] == "42.44"
    stored = get_listing_markups(1, ["111"], database=database)["111"]
    assert stored.managed is True
    assert stored.target_price == Decimal("42.44")

    with sqlite3.connect(database) as conn:
        conn.execute("UPDATE products SET price = 100 WHERE id = 42")
    assert refresh_managed_listing_prices(1, database=database) == 1
    refreshed = get_listing_markups(1, ["111"], database=database)["111"]
    assert refreshed.target_price == Decimal("178.81")
    assert refreshed.managed is True


def test_price_stock_sync_brings_default_listings_into_conformity(tmp_path):
    database = _database(tmp_path)
    from projects.seller_workspace.services.ebay.listing_pricing import refresh_managed_listing_prices

    upsert_shop_listing_pricing(1, "3", "EUR", database=database)
    ensure_listing_pricing_schema(database)
    apply_listing_markups(1, ["111"], mode="amount", value="10", database=database)
    with sqlite3.connect(database) as conn:
        conn.execute("INSERT INTO products VALUES (43, 2, 'Other', 100)")
        conn.execute(
            "INSERT INTO listings (shopId, productId, ebayId, quantityId, margin) "
            "VALUES (1, 43, '222', 1, 3.0)"
        )
    upsert_shop_listing_pricing(1, "2", "EUR", database=database)

    assert refresh_managed_listing_prices(1, database=database) >= 1
    custom = get_listing_markups(1, ["111"], database=database)["111"]
    following = get_listing_markups(1, ["222"], database=database)["222"]
    assert custom.mode == "amount"
    assert custom.target_price == Decimal("129.90")
    assert following.mode == "percent"
    assert following.is_default is True
    assert following.target_price == Decimal("200.00")


def test_price_stock_sync_applies_fixed_shop_default(tmp_path):
    database = _database(tmp_path)
    from projects.seller_workspace.services.ebay.listing_pricing import refresh_managed_listing_prices

    upsert_shop_listing_pricing(1, "3", "EUR", database=database)
    ensure_listing_pricing_schema(database)
    upsert_shop_listing_pricing(
        1, "3", "EUR", default_pricing_mode="amount", default_amount="10", database=database
    )

    assert refresh_managed_listing_prices(1, database=database) == 1
    stored = get_listing_markups(1, ["111"], database=database)["111"]
    assert stored.mode == "amount"
    assert stored.is_default is True
    assert stored.target_price == Decimal("129.90")


def test_price_stock_sync_uses_settings_advertising_rate(tmp_path):
    database = _database(tmp_path)
    from projects.seller_workspace.services.ebay.listing_economics import (
        save_listing_advertising_rate,
        save_shop_profit_settings,
    )
    from projects.seller_workspace.services.ebay.listing_pricing import refresh_managed_listing_prices

    save_shop_profit_settings(1, "10", "0.35", "2", "17", database=database)
    save_listing_advertising_rate(1, "111", "8", database=database)
    with sqlite3.connect(database) as conn:
        conn.execute("UPDATE products SET price = 20 WHERE id = 42")
    applied = apply_listing_markups(1, ["111"], managed=True, database=database)
    assert applied["preview"]["toPrice"] == "45.55"

    assert refresh_managed_listing_prices(1, database=database) == 1
    refreshed = get_listing_markups(1, ["111"], database=database)["111"]
    assert refreshed.managed is True
    assert refreshed.target_price == Decimal("42.44")


def test_export_uses_amount_and_fixed_markup(tmp_path, monkeypatch):
    database = _database(tmp_path)
    monkeypatch.setattr("projects.seller_workspace.shop.export.DATABASE", database)
    from projects.seller_workspace.services.ebay.discovered_listings import initialize_discovered_listings_table
    from projects.seller_workspace.services.ebay.listing_protection import initialize_listing_protection_table

    initialize_discovered_listings_table(database)
    initialize_listing_protection_table(database)
    with sqlite3.connect(database) as conn:
        conn.execute(
            "CREATE TABLE ebayInitialScrapeRequests (shopId INTEGER, productId INTEGER, status TEXT)"
        )
        conn.execute(
            "INSERT INTO ebayInitialScrapeRequests VALUES (1, 42, 'completed')"
        )
        first = fetch_listing_products(conn.cursor(), 1)
    assert first[0][3] == 359.7
    apply_listing_markups(1, ["111"], mode="amount", value="45.88", database=database)
    with sqlite3.connect(database) as conn:
        assert fetch_listing_products(conn.cursor(), 1)[0][3] == 165.78
    apply_listing_markups(1, ["111"], price="179.85", database=database)
    with sqlite3.connect(database) as conn:
        assert fetch_listing_products(conn.cursor(), 1)[0][3] == 179.85
    assert "pricingMode" in listing_sale_price_sql()


def test_unavailable_product_uses_last_supplier_price_during_predicted_restock(tmp_path):
    database = _database(tmp_path)
    from projects.seller_workspace.services.ebay.discovered_listings import initialize_discovered_listings_table
    from projects.seller_workspace.services.ebay.listing_protection import initialize_listing_protection_table

    initialize_discovered_listings_table(database)
    initialize_listing_protection_table(database)
    now = int(__import__("time").time())
    with sqlite3.connect(database) as conn:
        conn.execute(
            "CREATE TABLE ebayInitialScrapeRequests (shopId INTEGER, productId INTEGER, status TEXT)"
        )
        conn.execute("INSERT INTO ebayInitialScrapeRequests VALUES (1, 42, 'completed')")
        conn.execute("UPDATE products SET quantity=0 WHERE id=42")
        conn.execute("INSERT INTO quantities VALUES (3, 'Auto')")
        conn.execute("UPDATE listings SET quantityId=3 WHERE productId=42")
        conn.execute("INSERT INTO features VALUES (7, 'stockAuto')")
        conn.execute("INSERT INTO shopFeatures VALUES (1, 7, ?, ?)", (now - 60, now + 60))
        conn.execute(
            "INSERT INTO LastUnavailableTracking VALUES (42, 4, ?, 0)",
            (now,),
        )
        row = fetch_listing_products(conn.cursor(), 1)[0]

    assert row[2] == 1
    assert row[3] == 359.7
