import sqlite3

import projects.seller_workspace.product.restock_alerts as RA


def _quiet_console(monkeypatch):
    monkeypatch.setattr(RA, "console", lambda *args, **kwargs: None)


def _build_restock_database(db_path):
    conn = sqlite3.connect(db_path)
    conn.executescript("""
        CREATE TABLE products_stockPending_available (
            id INTEGER,
            url TEXT,
            last_tracking_time INTEGER,
            avg_avail REAL,
            idx_avail INTEGER,
            avg_unavail REAL,
            idx_unavail INTEGER
        );
        CREATE TABLE features (id INTEGER, functionName TEXT);
        CREATE TABLE shopFeatures (featureId INTEGER, shopId INTEGER, start INTEGER, end INTEGER);
        CREATE TABLE listings (shopId INTEGER, stockPending INTEGER, productId INTEGER, ebayId TEXT);
        CREATE TABLE products (id INTEGER, url TEXT, title TEXT);
        CREATE TABLE products_average_durations (
            id INTEGER,
            avg_avail REAL,
            idx_avail INTEGER,
            avg_unavail REAL,
            idx_unavail INTEGER
        );

        INSERT INTO products_stockPending_available
        VALUES (10, 'https://example.test/product', 1000, 2.5, 3, 4.5, 6);
        INSERT INTO features VALUES (1, 'access');
        INSERT INTO features VALUES (2, 'alertRestock');
        INSERT INTO shopFeatures VALUES (1, 5, 0, 4102444800);
        INSERT INTO shopFeatures VALUES (2, 5, 0, 4102444800);
        INSERT INTO listings VALUES (5, 1, 10, 'EBAY-10');
        INSERT INTO products VALUES (10, 'https://example.test/product', 'Product');
        INSERT INTO products_average_durations VALUES (10, 2.5, 3, 4.5, 6);
        """)
    conn.commit()
    conn.close()


def test_restock_repository_queries_read_sqlite_database(tmp_path, monkeypatch):
    db_path = tmp_path / "database.db"
    _build_restock_database(db_path)
    _quiet_console(monkeypatch)
    monkeypatch.setattr(RA, "DATABASE", str(db_path))

    available = RA.get_available_products()
    assert available == [
        {
            "id": 10,
            "url": "https://example.test/product",
            "avg_avail": 2.5,
            "idx_avail": 3,
            "avg_unavail": 4.5,
            "idx_unavail": 6,
        }
    ]
    assert RA.get_shops_with_stock_pending() == [{"shopId": 5}]

    stock_pendings = RA.get_stock_pending_by_shop(5, available)
    assert len(stock_pendings) == 1
    assert stock_pendings[0]["url"] == "https://example.test/product"
    assert stock_pendings[0]["ebayId"] == "EBAY-10"


def test_restock_queries_return_safe_defaults_on_errors(tmp_path, monkeypatch):
    db_path = tmp_path / "database.db"
    sqlite3.connect(db_path).close()
    _quiet_console(monkeypatch)
    monkeypatch.setattr(RA, "DATABASE", str(db_path))

    assert RA.get_available_products() == []
    assert RA.get_shops_with_stock_pending() == []
    assert RA.get_stock_pending_by_shop(5, [{"id": 10}]) == []
    assert RA.get_stock_pending_by_shop(5, []) == []


def test_generate_alert_restock_body_formats_products():
    body = RA.generate_alert_restock_body(
        [
            {
                "url": "https://example.test/catalog/product",
                "avg_avail": 2.5,
                "idx_avail": 3,
                "ebayId": "EBAY-10",
            }
        ]
    )

    assert "Produit(s) de nouveau disponible(s)" in body
    assert "catalog" in body
    assert "EBAY-10" in body


def test_notify_restocked_products_sends_shop_emails(monkeypatch):
    calls = []
    available_products = [{"id": 10, "url": "https://example.test/product"}]
    stock_rows = [
        {
            "id": 10,
            "url": "https://example.test/product",
            "avg_avail": 2.5,
            "idx_avail": 3,
            "ebayId": "EBAY-10",
        }
    ]
    monkeypatch.setattr(RA, "get_shops_with_stock_pending", lambda: [{"shopId": 5}])
    monkeypatch.setattr(RA, "get_stock_pending_by_shop", lambda shop_id, products: stock_rows)
    monkeypatch.setattr(RA, "send_email", lambda *args: calls.append(args))

    RA.notify_restocked_products(available_products)

    assert calls[0][0] == 5
    assert calls[0][1] == RA.SUBJECT
    assert calls[0][4] is RA._complete_restock_notification
    assert calls[0][5]["shopId"] == 5
    assert calls[0][5]["available_products"] == [{"id": 10}]
    assert calls[0][5]["notified_products"] == stock_rows


def test_successful_restock_email_clears_marker_and_records_audit(monkeypatch):
    calls = []
    monkeypatch.setattr(RA, "update_stock_pending", lambda data: calls.append(("clear", data)) or True)
    monkeypatch.setattr(RA, "record_activity_event", lambda *args, **kwargs: calls.append(("audit", args, kwargs)))
    data = {
        "shopId": 5,
        "available_products": [{"id": 10}],
        "notified_products": [{"id": 10, "ebayId": "EBAY-10", "url": "https://supplier/p/10"}],
    }

    RA._complete_restock_notification(data)

    assert calls[0] == ("clear", data)
    assert calls[1][1][2] == "restock_email_sent"
    assert calls[1][2]["after"] == {"enabled": False}


def test_main_stops_when_no_stock_pending_products(tmp_path, monkeypatch):
    db_path = tmp_path / "database.db"
    sqlite3.connect(db_path).close()
    _quiet_console(monkeypatch)
    calls = []
    monkeypatch.setattr(RA, "DATABASE", str(db_path))
    monkeypatch.setattr(RA, "fetch_stock_pending_products", lambda cursor: [])
    monkeypatch.setattr(RA, "scrap_products", lambda *args: calls.append(args))

    assert RA.main() == 0
    assert calls == [(None, RA.STOCK_PENDING_SCRAP, False)]


def test_main_notifies_when_restock_is_available(tmp_path, monkeypatch):
    db_path = tmp_path / "database.db"
    sqlite3.connect(db_path).close()
    _quiet_console(monkeypatch)
    calls = []
    available_products = [{"id": 10}]
    monkeypatch.setattr(RA, "DATABASE", str(db_path))
    monkeypatch.setattr(RA, "fetch_stock_pending_products", lambda cursor: [{"id": 10}])
    monkeypatch.setattr(RA, "scrap_products", lambda *args: calls.append(("scrap", args)))
    monkeypatch.setattr(RA, "get_available_products", lambda: available_products)
    monkeypatch.setattr(RA, "notify_restocked_products", lambda products: calls.append(("notify", products)))

    assert RA.main() == 0
    assert calls == [
        ("scrap", (None, RA.STOCK_PENDING_SCRAP, False)),
        ("notify", available_products),
    ]


def test_main_handles_no_restock_and_unexpected_errors(tmp_path, monkeypatch):
    db_path = tmp_path / "database.db"
    sqlite3.connect(db_path).close()
    _quiet_console(monkeypatch)
    monkeypatch.setattr(RA, "DATABASE", str(db_path))
    monkeypatch.setattr(RA, "fetch_stock_pending_products", lambda cursor: [{"id": 10}])
    monkeypatch.setattr(RA, "scrap_products", lambda *args: None)
    monkeypatch.setattr(RA, "get_available_products", lambda: [])

    assert RA.main() == 0

    def fail(cursor):
        raise RuntimeError("boom")

    monkeypatch.setattr(RA, "fetch_stock_pending_products", fail)
    assert RA.main() == 1
