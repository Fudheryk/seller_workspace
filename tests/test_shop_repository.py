import sqlite3
from unittest.mock import Mock

import projects.seller_workspace.shop.repository as SR


def test_is_active_shop_returns_retry_result(monkeypatch):
    monkeypatch.setattr(SR, "console", lambda *args, **kwargs: None)
    monkeypatch.setattr(SR, "retry_operation", lambda operation, shop_id: shop_id == "active")

    assert SR.is_active_shop("active") is True
    assert SR.is_active_shop("inactive") is False


def test_get_active_shop_tokens_requires_access_token_and_spreadsheet(tmp_path):
    db_path = tmp_path / "database.db"
    conn = sqlite3.connect(db_path)
    conn.executescript("""
        CREATE TABLE shops (id INTEGER PRIMARY KEY);
        CREATE TABLE shopParameters (shopId INTEGER, token TEXT, gsheetId TEXT);
        CREATE TABLE shopFeatures (shopId INTEGER, featureId INTEGER, start INTEGER, end INTEGER);
        CREATE TABLE features (id INTEGER, functionName TEXT);
        INSERT INTO shops VALUES (1), (11), (12), (13);
        INSERT INTO shopParameters VALUES
            (1, 'one', 'sheet-one'),
            (11, 'eleven', 'sheet-eleven'),
            (12, 'expired', 'sheet-expired'),
            (13, 'missing-sheet', '');
        INSERT INTO features VALUES (1, 'access');
        INSERT INTO shopFeatures VALUES
            (1, 1, 0, 2000),
            (11, 1, 0, 2000),
            (12, 1, 0, 999),
            (13, 1, 0, 2000);
    """)
    conn.close()

    assert SR.get_active_shop_tokens(now=1000, database=db_path) == [
        (1, "one"),
        (11, "eleven"),
    ]


def test_is_active_shop_returns_false_on_error(monkeypatch):
    monkeypatch.setattr(SR, "console", lambda *args, **kwargs: None)

    def fail(*args):
        raise RuntimeError("boom")

    monkeypatch.setattr(SR, "retry_operation", fail)

    assert SR.is_active_shop("shop-1") is False


def test_check_shop_activity_operation_reads_active_feature(tmp_path, monkeypatch):
    monkeypatch.setattr(SR, "console", lambda *args, **kwargs: None)
    db_path = tmp_path / "database.db"
    conn = sqlite3.connect(db_path)
    conn.executescript("""
        CREATE TABLE shopFeatures (shopId INTEGER, featureId INTEGER, start INTEGER, end INTEGER);
        CREATE TABLE features (id INTEGER, functionName TEXT);
        CREATE TABLE shopParameters (shopId INTEGER, token TEXT, email TEXT, timezoneId INTEGER);
        INSERT INTO features VALUES (1, 'access');
        INSERT INTO shopParameters VALUES (7, 'token', 'shop@example.test', 1);
        INSERT INTO shopFeatures VALUES (7, 1, 0, 4102444800);
        """)
    conn.commit()
    conn.close()
    monkeypatch.setattr(SR, "DATABASE", str(db_path))

    assert SR.check_shop_activity_operation(7) is True
    assert SR.check_shop_activity_operation(8) is False


def test_get_shop_from_token_returns_retry_result(monkeypatch):
    monkeypatch.setattr(SR, "console", lambda *args, **kwargs: None)
    monkeypatch.setattr(SR, "retry_operation", lambda operation, token: {"token": 7}.get(token))

    assert SR.get_shop_from_token("token") == 7
    assert SR.get_shop_from_token("missing") is None


def test_get_shop_from_token_returns_none_on_error(monkeypatch):
    monkeypatch.setattr(SR, "console", lambda *args, **kwargs: None)

    def fail(*args):
        raise RuntimeError("boom")

    monkeypatch.setattr(SR, "retry_operation", fail)

    assert SR.get_shop_from_token("token") is None


def test_fetch_shop_from_token_operation_reads_sqlite_database(tmp_path, monkeypatch):
    monkeypatch.setattr(SR, "console", lambda *args, **kwargs: None)
    db_path = tmp_path / "database.db"
    conn = sqlite3.connect(db_path)
    conn.executescript("""
        CREATE TABLE shopParameters (shopId INTEGER, token TEXT);
        INSERT INTO shopParameters VALUES (7, 'token');
        """)
    conn.commit()
    conn.close()
    monkeypatch.setattr(SR, "DATABASE", str(db_path))

    assert SR.fetch_shop_from_token_operation("token") == 7
    assert SR.fetch_shop_from_token_operation("missing") is None


def test_is_valid_token_shop_returns_retry_result(monkeypatch):
    monkeypatch.setattr(SR, "console", lambda *args, **kwargs: None)
    monkeypatch.setattr(SR, "retry_operation", lambda operation, token: token == "token")

    assert SR.is_valid_token_shop("token") is True
    assert SR.is_valid_token_shop("missing") is False


def test_is_valid_token_shop_returns_false_on_error(monkeypatch):
    monkeypatch.setattr(SR, "console", lambda *args, **kwargs: None)

    def fail(*args):
        raise RuntimeError("boom")

    monkeypatch.setattr(SR, "retry_operation", fail)

    assert SR.is_valid_token_shop("token") is False


def test_validate_token_operation_reads_sqlite_database(tmp_path, monkeypatch):
    monkeypatch.setattr(SR, "console", lambda *args, **kwargs: None)
    db_path = tmp_path / "database.db"
    conn = sqlite3.connect(db_path)
    conn.executescript("""
        CREATE TABLE shopParameters (token TEXT);
        INSERT INTO shopParameters VALUES ('token');
        """)
    conn.commit()
    conn.close()
    monkeypatch.setattr(SR, "DATABASE", str(db_path))

    assert SR.validate_token_operation("token") is True
    assert SR.validate_token_operation("missing") is False


def test_shop_helpers_read_sqlite_database(tmp_path, monkeypatch):
    monkeypatch.setattr(SR, "console", lambda *args, **kwargs: None)
    db_path = tmp_path / "database.db"
    conn = sqlite3.connect(db_path)
    conn.executescript("""
        CREATE TABLE shops (id INTEGER);
        CREATE TABLE shopParameters (shopId INTEGER, token TEXT, email TEXT, timezoneId INTEGER);
        CREATE TABLE timezones (id INTEGER, label TEXT);
        CREATE TABLE catalogs (id INTEGER, shopId INTEGER);
        INSERT INTO shops VALUES (7);
        INSERT INTO timezones VALUES (1, 'UTC');
        INSERT INTO shopParameters VALUES (7, 'token', 'shop@example.test', 1);
        INSERT INTO catalogs VALUES (42, 7);
        """)
    conn.commit()
    conn.close()
    monkeypatch.setattr(SR, "DATABASE", str(db_path))

    assert SR.get_shop_parameters(7) == {
        "timezone": "UTC",
        "token": "token",
        "email": "shop@example.test",
        "catalogId": 42,
    }
    assert SR.get_shop_timezone(7) == "UTC"
    assert SR.get_shop_catalog(7) == 42


def test_shop_helpers_return_empty_values_when_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(SR, "console", lambda *args, **kwargs: None)
    db_path = tmp_path / "database.db"
    conn = sqlite3.connect(db_path)
    conn.executescript("""
        CREATE TABLE shops (id INTEGER);
        CREATE TABLE shopParameters (shopId INTEGER, token TEXT, email TEXT, timezoneId INTEGER);
        CREATE TABLE timezones (id INTEGER, label TEXT);
        CREATE TABLE catalogs (id INTEGER, shopId INTEGER);
        """)
    conn.commit()
    conn.close()
    monkeypatch.setattr(SR, "DATABASE", str(db_path))

    assert SR.get_shop_parameters(7) == {
        "timezone": None,
        "token": None,
        "email": None,
        "catalogId": None,
    }
    assert SR.get_shop_timezone(7) is None
    assert SR.get_shop_catalog(7) is None


def test_shop_helpers_return_none_on_sqlite_error(monkeypatch):
    monkeypatch.setattr(SR, "console", lambda *args, **kwargs: None)
    monkeypatch.setattr(SR.sqlite3, "connect", Mock(side_effect=sqlite3.Error("boom")))

    assert SR.get_shop_parameters(7) is None
    assert SR.get_shop_timezone(7) is None
    assert SR.get_shop_catalog(7) is None
