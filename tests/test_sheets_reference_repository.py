import sqlite3
from decimal import Decimal

import projects.seller_workspace.sheets.reference_repository as SR


def test_reference_getters_return_retry_results(monkeypatch):
    monkeypatch.setattr(SR, "console", lambda *args, **kwargs: None)
    results = {
        SR.fetch_proposed_domains_operation: ["amazon.test"],
        SR.fetch_tracked_domains_operation: ["tracked.test"],
        SR.fetch_buyer_countries_operation: ["France"],
        SR.fetch_timezones_operation: ["UTC"],
        SR.fetch_product_id_operation: 42,
        SR.fetch_shop_price: (12,),
    }
    monkeypatch.setattr(SR, "retry_operation", lambda operation, *args: results[operation])

    assert SR.get_proposed_platform_domains() == ["amazon.test"]
    assert SR.get_tracked_platform_domains() == ["tracked.test"]
    assert SR.get_buyer_countries() == ["France"]
    assert SR.get_timezones() == ["UTC"]
    assert SR.get_product_id_by_reference("REF") == 42
    assert SR.get_shop_price("7") == 12
    monkeypatch.setattr(SR, "fetch_shop_billing_label", lambda shop_id: "27.60 GBP")
    assert SR.get_shop_price_label("7") == "27.60 GBP"


def test_reference_getters_return_safe_defaults_on_error(monkeypatch):
    monkeypatch.setattr(SR, "console", lambda *args, **kwargs: None)

    def fail(*args):
        raise RuntimeError("boom")

    monkeypatch.setattr(SR, "retry_operation", fail)

    assert SR.get_proposed_platform_domains() == []
    assert SR.get_tracked_platform_domains() == []
    assert SR.get_buyer_countries() == []
    assert SR.get_timezones() == []
    assert SR.get_product_id_by_reference("REF") is None


def test_reference_getters_return_empty_results(monkeypatch):
    monkeypatch.setattr(SR, "console", lambda *args, **kwargs: None)
    results = {
        SR.fetch_proposed_domains_operation: [],
        SR.fetch_tracked_domains_operation: [],
        SR.fetch_buyer_countries_operation: [],
        SR.fetch_timezones_operation: [],
        SR.fetch_product_id_operation: None,
        SR.fetch_shop_price: None,
    }
    monkeypatch.setattr(SR, "retry_operation", lambda operation, *args: results[operation])

    assert SR.get_proposed_platform_domains() == []
    assert SR.get_tracked_platform_domains() == []
    assert SR.get_buyer_countries() == []
    assert SR.get_timezones() == []
    assert SR.get_product_id_by_reference("MISSING") is None
    assert SR.get_shop_price("7") == "-"


def test_get_shop_price_returns_default_on_sqlite_error(monkeypatch):
    monkeypatch.setattr(SR, "console", lambda *args, **kwargs: None)
    monkeypatch.setattr(SR, "log_activity", lambda *args, **kwargs: None)

    def fail(*args):
        raise sqlite3.Error("boom")

    monkeypatch.setattr(SR, "retry_operation", fail)

    assert SR.get_shop_price("7") == "-"


def test_reference_operations_read_sqlite_database(tmp_path, monkeypatch):
    db_path = tmp_path / "database.db"
    conn = sqlite3.connect(db_path)
    conn.executescript("""
        CREATE TABLE platforms (domain TEXT, proposed INTEGER, tracked INTEGER);
        CREATE TABLE buyerCountries (label TEXT);
        CREATE TABLE timezones (label TEXT);
        CREATE TABLE products (id INTEGER, reference TEXT);
        CREATE TABLE prices (amount REAL, featureId INTEGER, min INTEGER, max INTEGER);
        CREATE TABLE features (id INTEGER, functionName TEXT);
        CREATE TABLE shopFeatures (featureId INTEGER, shopId INTEGER, start INTEGER, end INTEGER);
        CREATE TABLE listings (shopId INTEGER);
        INSERT INTO platforms VALUES ('proposed.test', 1, 0);
        INSERT INTO platforms VALUES ('tracked.test', 0, 1);
        INSERT INTO buyerCountries VALUES ('France');
        INSERT INTO timezones VALUES ('UTC');
        INSERT INTO products VALUES (42, 'REF');
        INSERT INTO features VALUES (1, 'access');
        INSERT INTO features VALUES (2, 'analytics');
        INSERT INTO prices VALUES (10, 1, 0, 200);
        INSERT INTO prices VALUES (2.5, 2, 0, 999);
        INSERT INTO shopFeatures VALUES (1, 7, 0, 4102444800);
        INSERT INTO shopFeatures VALUES (2, 7, 0, 4102444800);
        INSERT INTO listings VALUES (7);
        """)
    conn.commit()
    conn.close()
    monkeypatch.setattr(SR, "DATABASE", str(db_path))

    assert SR.fetch_proposed_domains_operation() == ["proposed.test"]
    assert SR.fetch_tracked_domains_operation() == ["tracked.test"]
    assert SR.fetch_buyer_countries_operation() == ["France"]
    assert SR.fetch_timezones_operation() == ["UTC"]
    assert SR.fetch_product_id_operation("REF") == 42
    assert SR.fetch_product_id_operation("MISSING") is None
    assert SR.fetch_shop_price(7) == (Decimal("14.40"),)
