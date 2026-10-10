import sqlite3
from datetime import datetime

import pytz

import projects.seller_workspace.sheets.shop_product_database as SPD


def _patch_repository(monkeypatch, db_path):
    monkeypatch.setattr(SPD, "console", lambda *args, **kwargs: None)
    monkeypatch.setattr(SPD, "DATABASE", str(db_path))
    monkeypatch.setattr(SPD, "get_shop_timezone", lambda shop_id: "UTC")


def _create_products_schema(db_path):
    conn = sqlite3.connect(db_path)
    conn.executescript("""
        CREATE TABLE products (
            id INTEGER,
            reference TEXT,
            title TEXT,
            online INTEGER,
            url TEXT,
            price REAL,
            quantity INTEGER,
            created INTEGER,
            updated INTEGER,
            providerId INTEGER,
            countryId INTEGER
        );
        CREATE TABLE catalogProduct (catalogId INTEGER, productId INTEGER, created INTEGER);
        CREATE TABLE catalogs (id INTEGER, shopId INTEGER);
        CREATE TABLE shopCatalog (shopId INTEGER, catalogId INTEGER);
        CREATE TABLE shops (id INTEGER, sellerId INTEGER);
        CREATE TABLE sellers (id INTEGER, fullname TEXT);
        CREATE TABLE listings (productId INTEGER, shopId INTEGER);
        CREATE TABLE products_average_durations (
            id INTEGER,
            avg_avail REAL,
            idx_avail REAL,
            avg_unavail REAL,
            idx_unavail REAL
        );
        CREATE TABLE providers (id INTEGER, label TEXT);
        CREATE TABLE countries (id INTEGER, code TEXT);
        CREATE TABLE LastUnavailableTracking (productId INTEGER, max_created INTEGER);
        """)
    conn.executescript("""
        INSERT INTO providers VALUES (1, 'Provider A');
        INSERT INTO countries VALUES (1, 'fr');
        INSERT INTO sellers VALUES (1, 'Current Seller');
        INSERT INTO sellers VALUES (2, 'Partner Seller');
        INSERT INTO shops VALUES (7, 1);
        INSERT INTO shops VALUES (2, 2);
        INSERT INTO catalogs VALUES (7, 7);
        INSERT INTO catalogs VALUES (20, 2);
        INSERT INTO shopCatalog VALUES (7, 7);
        INSERT INTO shopCatalog VALUES (7, 20);
        INSERT INTO shopCatalog VALUES (2, 20);
        INSERT INTO products VALUES (
            100, 'REF100', 'Produit test', 1, 'https://example.test/ref100',
            12.5, 3, 1700000000, 1700003600, 1, 1
        );
        INSERT INTO products_average_durations VALUES (100, 2.5, 1.5, 4.5, 3.5);
        INSERT INTO LastUnavailableTracking VALUES (100, 1699913600);
        INSERT INTO listings VALUES (100, 7);
        INSERT INTO listings VALUES (100, 3);
        """)
    conn.commit()
    conn.close()


def test_convert_to_shop_timezone_returns_aware_datetime(monkeypatch):
    monkeypatch.setattr(SPD, "console", lambda *args, **kwargs: None)

    converted = SPD.convert_to_shop_timezone(0, "Europe/Paris")

    assert converted.tzinfo is not None
    assert converted.astimezone(pytz.UTC) == datetime.fromtimestamp(0, tz=pytz.UTC)


def test_get_shop_products_database_formats_rows(tmp_path, monkeypatch):
    db_path = tmp_path / "database.db"
    _patch_repository(monkeypatch, db_path)
    _create_products_schema(db_path)
    conn = sqlite3.connect(db_path)
    conn.execute("INSERT INTO catalogProduct VALUES (7, 100, 1700000000)")
    conn.commit()
    conn.close()

    headers, rows = SPD.get_shop_products_database(7)

    assert headers[:5] == ["Référence", "Titre", "En ligne", "Listé", "Lien"]
    assert rows == [
        (
            "REF100",
            "Produit test",
            "Oui",
            2,
            "https://example.test/ref100",
            "PERSO",
            12.5,
            "Provider A",
            "FR",
            "Oui",
            rows[0][10],
            2.5,
            1.5,
            4.5,
            3.5,
            "14-11-2023 22:13",
            "14-11-2023 23:13",
        )
    ]


def test_get_shop_products_database_returns_none_on_query_error(tmp_path, monkeypatch):
    db_path = tmp_path / "database.db"
    _patch_repository(monkeypatch, db_path)
    sqlite3.connect(db_path).close()

    assert SPD.get_shop_products_database(7) is None


def test_get_shop_quantities_database_returns_active_quantities(tmp_path, monkeypatch):
    db_path = tmp_path / "database.db"
    _patch_repository(monkeypatch, db_path)
    monkeypatch.setattr(SPD.time, "time", lambda: 1_700_000_000)
    conn = sqlite3.connect(db_path)
    conn.executescript("""
        CREATE TABLE quantities (id INTEGER, label TEXT, featureId INTEGER);
        CREATE TABLE features (id INTEGER);
        CREATE TABLE shopFeatures (shopId INTEGER, featureId INTEGER, start INTEGER, end INTEGER);
        INSERT INTO features VALUES (1);
        INSERT INTO quantities VALUES (10, 'Stock', 1);
        INSERT INTO shopFeatures VALUES (7, 1, 1600000000, NULL);
        INSERT INTO shopFeatures VALUES (8, 1, 1600000000, NULL);
        """)
    conn.commit()
    conn.close()

    assert SPD.get_shop_quantities_database(7) == {"Stock": 10}


def test_get_shop_quantities_database_reraises_query_error(tmp_path, monkeypatch):
    db_path = tmp_path / "database.db"
    _patch_repository(monkeypatch, db_path)
    sqlite3.connect(db_path).close()

    try:
        SPD.get_shop_quantities_database(7)
    except sqlite3.Error:
        pass
    else:
        raise AssertionError("Expected sqlite3.Error")


def test_get_shop_catalog_products_database_formats_partner_catalog_rows(tmp_path, monkeypatch):
    db_path = tmp_path / "database.db"
    _patch_repository(monkeypatch, db_path)
    _create_products_schema(db_path)
    conn = sqlite3.connect(db_path)
    conn.execute("INSERT INTO catalogProduct VALUES (20, 100, 1700000000)")
    conn.commit()
    conn.close()

    headers, rows = SPD.get_shop_catalog_products_database(7)

    assert headers[:6] == ["Référence", "Titre", "En ligne", "Listé", "Lien", "Catalogue"]
    assert rows == [
        (
            "REF100",
            "Produit test",
            "Oui",
            2,
            "https://example.test/ref100",
            "Partner Seller",
            12.5,
            "Provider A",
            "FR",
            "Oui",
            2.5,
            1.5,
            4.5,
            3.5,
            "14-11-2023 22:13",
            "14-11-2023 23:13",
        )
    ]


def test_get_shop_catalog_products_database_returns_none_on_query_error(tmp_path, monkeypatch):
    db_path = tmp_path / "database.db"
    _patch_repository(monkeypatch, db_path)
    sqlite3.connect(db_path).close()

    assert SPD.get_shop_catalog_products_database(7) is None


def test_get_shop_listing_database_returns_references(tmp_path, monkeypatch):
    db_path = tmp_path / "database.db"
    _patch_repository(monkeypatch, db_path)
    conn = sqlite3.connect(db_path)
    conn.executescript("""
        CREATE TABLE products (id INTEGER, reference TEXT);
        CREATE TABLE listings (shopId INTEGER, productId INTEGER);
        INSERT INTO products VALUES (1, 'REF1');
        INSERT INTO products VALUES (2, 'REF2');
        INSERT INTO listings VALUES (7, 1);
        INSERT INTO listings VALUES (8, 2);
        """)
    conn.commit()
    conn.close()

    assert SPD.get_shop_listing_database(7) == ["REF1"]


def test_get_shop_listing_database_reraises_query_error(tmp_path, monkeypatch):
    db_path = tmp_path / "database.db"
    _patch_repository(monkeypatch, db_path)
    sqlite3.connect(db_path).close()

    try:
        SPD.get_shop_listing_database(7)
    except sqlite3.Error:
        pass
    else:
        raise AssertionError("Expected sqlite3.Error")
