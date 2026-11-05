import sqlite3

import projects.seller_workspace.product.selection_repository as PR


def _quiet_console(monkeypatch):
    monkeypatch.setattr(PR, "console", lambda *args, **kwargs: None)


def test_fetch_product_wrappers_return_rows_and_safe_defaults(monkeypatch):
    _quiet_console(monkeypatch)
    results = {
        PR.fetch_shop_products_operation: ([("shop",)], 1),
        PR.fetch_stock_pending_products_operation: [("pending",)],
        PR.fetch_all_products_operation: [("all",)],
        PR.fetch_product_trackings_operation: [(1, 0)],
    }
    monkeypatch.setattr(PR, "retry_operation", lambda operation, *args: results[operation])

    cursor = object()
    assert PR.fetch_shop_products(cursor, 7, "products") == [("shop",)]
    assert PR.fetch_stock_pending_products(cursor) == [("pending",)]
    assert PR.fetch_all_products(cursor) == [("all",)]
    assert PR.fetch_product_trackings(cursor) == [(1, 0)]

    def fail(*args):
        raise RuntimeError("boom")

    monkeypatch.setattr(PR, "retry_operation", fail)
    assert PR.fetch_shop_products(cursor, 7, "products") == []
    assert PR.fetch_stock_pending_products(cursor) == []
    assert PR.fetch_all_products(cursor) == []
    assert PR.fetch_product_trackings(cursor) == []


def test_fetch_shop_products_rejects_unknown_type():
    try:
        PR.fetch_shop_products(object(), 7, "unknown")
    except ValueError as exc:
        assert "Type de produit invalide" in str(exc)
    else:
        raise AssertionError("ValueError was not raised")


def test_product_query_operations_read_sqlite_database(tmp_path, monkeypatch):
    db_path = tmp_path / "database.db"
    conn = sqlite3.connect(db_path)
    conn.executescript("""
        CREATE TABLE products (
            id INTEGER,
            url TEXT,
            online INTEGER,
            updated INTEGER,
            created INTEGER,
            title TEXT,
            price REAL,
            quantity INTEGER
        );
        CREATE TABLE catalogProduct (shopId INTEGER, catalogId INTEGER, productId INTEGER);
        CREATE TABLE catalogs (id INTEGER, shopId INTEGER);
        CREATE TABLE listings (shopId INTEGER, productId INTEGER, stockPending INTEGER);
        CREATE TABLE shopFeatures (shopId INTEGER, featureId INTEGER, start INTEGER, end INTEGER);
        CREATE TABLE features (id INTEGER, functionName TEXT);
        CREATE TABLE LastUnavailableTracking (productId INTEGER, max_created INTEGER);
        CREATE TABLE trackings (id INTEGER, productId INTEGER, available INTEGER);

        INSERT INTO products VALUES (1, 'https://example.test/one', 1, 0, 0, 'undefined', 0, 0);
        INSERT INTO products VALUES (2, 'https://example.test/two', 0, 0, 0, 'Product', 9.99, 1);
        INSERT INTO catalogs VALUES (3, 7);
        INSERT INTO catalogProduct VALUES (7, 3, 1);
        INSERT INTO listings VALUES (7, 2, 1);
        INSERT INTO features VALUES (1, 'access');
        INSERT INTO features VALUES (2, 'alertRestock');
        INSERT INTO shopFeatures VALUES (7, 1, 0, 4102444800);
        INSERT INTO shopFeatures VALUES (7, 2, 0, 4102444800);
        INSERT INTO LastUnavailableTracking VALUES (2, 0);
        INSERT INTO trackings VALUES (1, 1, 1);
        INSERT INTO trackings VALUES (2, 1, 0);
        """)
    conn.commit()
    _quiet_console(monkeypatch)
    monkeypatch.setattr(PR, "DATABASE", str(db_path))

    cursor = conn.cursor()
    shop_product_rows, shop_product_count = PR.fetch_shop_products_operation(cursor, 7, "products")
    listing_rows, listing_count = PR.fetch_shop_products_operation(cursor, 7, "listings")
    pending_rows = PR.fetch_stock_pending_products_operation(cursor)
    all_rows = PR.fetch_all_products_operation(cursor)
    tracking_rows = PR.fetch_product_trackings_operation(cursor)
    conn.close()

    assert shop_product_count == 1
    assert shop_product_rows[0][0] == 1
    assert listing_count == 1
    assert listing_rows[0][0] == 2
    assert pending_rows[0][0] == 2
    assert {row[0]: row[1] for row in tracking_rows} == {1: 0, 2: 0}
    assert {row[0] for row in all_rows} == {1, 2}


def test_get_products_trackings_selects_expected_product_source(monkeypatch):
    _quiet_console(monkeypatch)
    calls = []

    class FakeConnection:
        def cursor(self):
            return "cursor"

        def close(self):
            calls.append(("close",))

    monkeypatch.setattr(PR, "connect_database", lambda database: FakeConnection())
    monkeypatch.setattr(PR.random, "shuffle", lambda products: calls.append(("shuffle", list(products))))
    monkeypatch.setattr(PR, "fetch_shop_products", lambda *args: calls.append(("shop", args)) or [(1,)])
    monkeypatch.setattr(PR, "fetch_stock_pending_products", lambda cursor: calls.append(("pending", cursor)) or [(2,)])
    monkeypatch.setattr(PR, "fetch_all_products", lambda *args: calls.append(("all", args)) or [(3,)])
    monkeypatch.setattr(PR, "fetch_product_trackings", lambda cursor: [(1, 1), (2, 0), (3, 1)])

    assert PR.get_products_trackings(7, "products", True) == ([(1,)], {1: 1, 2: 0, 3: 1})
    assert calls[0][0] == "shop"
    assert calls[0][1][-1] == PR.MAX_URLS_TEST

    calls.clear()
    assert PR.get_products_trackings(None, PR.STOCK_PENDING_SCRAP, False)[0] == [(2,)]
    assert calls[0] == ("pending", "cursor")

    calls.clear()
    assert PR.get_products_trackings(None, "all", True)[0] == [(3,)]
    assert calls[0][0] == "all"
    assert calls[0][1][-1] == PR.MAX_URLS_TEST


def test_get_products_trackings_returns_empty_state_on_errors(monkeypatch):
    _quiet_console(monkeypatch)
    monkeypatch.setattr(PR.sqlite3, "connect", lambda database: (_ for _ in ()).throw(sqlite3.Error("boom")))

    assert PR.get_products_trackings(None, "all", False) == (None, None)


def test_empty_tracking_table_clears_rows(tmp_path, monkeypatch):
    db_path = tmp_path / "database.db"
    conn = sqlite3.connect(db_path)
    conn.executescript("""
        CREATE TABLE trackings (id INTEGER PRIMARY KEY AUTOINCREMENT);
        INSERT INTO trackings DEFAULT VALUES;
        """)
    conn.commit()
    conn.close()
    _quiet_console(monkeypatch)
    monkeypatch.setattr(PR, "DATABASE", str(db_path))

    PR.empty_tracking_table()

    conn = sqlite3.connect(db_path)
    assert conn.execute("SELECT COUNT(*) FROM trackings").fetchone() == (0,)
    conn.close()
