import sqlite3

import projects.seller_workspace.sheets.product_repository as SPR


def _patch_repository(monkeypatch, db_path):
    monkeypatch.setattr(SPR, "console", lambda *args, **kwargs: None)
    monkeypatch.setattr(SPR, "DATABASE", str(db_path))


def test_fetch_products_operation_reads_all_products(tmp_path, monkeypatch):
    db_path = tmp_path / "database.db"
    _patch_repository(monkeypatch, db_path)
    conn = sqlite3.connect(db_path)
    conn.executescript("""
        CREATE TABLE products (id INTEGER, reference TEXT, url TEXT);
        CREATE TABLE catalogProduct (catalogId INTEGER, productId INTEGER);
        CREATE TABLE catalogs (id INTEGER, shopId INTEGER);
        INSERT INTO products VALUES (1, 'REF1', 'https://one.test');
        INSERT INTO products VALUES (2, 'REF2', 'https://two.test');
        INSERT INTO catalogs VALUES (10, 7);
        INSERT INTO catalogProduct VALUES (10, 1);
        """)
    conn.commit()
    conn.close()

    assert SPR.fetch_products_operation() == {
        "REF1": 1,
        "https://one.test": "REF1",
        "REF2": 2,
        "https://two.test": "REF2",
    }


def test_fetch_products_operation_filters_by_shop(tmp_path, monkeypatch):
    db_path = tmp_path / "database.db"
    _patch_repository(monkeypatch, db_path)
    conn = sqlite3.connect(db_path)
    conn.executescript("""
        CREATE TABLE products (id INTEGER, reference TEXT, url TEXT);
        CREATE TABLE catalogProduct (catalogId INTEGER, productId INTEGER);
        CREATE TABLE catalogs (id INTEGER, shopId INTEGER);
        INSERT INTO products VALUES (1, 'REF1', 'https://one.test');
        INSERT INTO products VALUES (2, 'REF2', 'https://two.test');
        INSERT INTO catalogs VALUES (10, 7);
        INSERT INTO catalogs VALUES (11, 8);
        INSERT INTO catalogProduct VALUES (10, 1);
        INSERT INTO catalogProduct VALUES (11, 2);
        """)
    conn.commit()
    conn.close()

    assert SPR.fetch_products_operation(7) == {
        "REF1": 1,
        "https://one.test": "REF1",
    }


def test_get_products_returns_retry_result(monkeypatch):
    monkeypatch.setattr(SPR, "console", lambda *args, **kwargs: None)
    monkeypatch.setattr(SPR, "retry_operation", lambda operation, shop_id: {"REF": 1})

    assert SPR.get_products(7) == {"REF": 1}


def test_get_products_returns_none_on_retry_error(monkeypatch):
    monkeypatch.setattr(SPR, "console", lambda *args, **kwargs: None)

    def fail(*args):
        raise RuntimeError("boom")

    monkeypatch.setattr(SPR, "retry_operation", fail)

    assert SPR.get_products(7) is None
