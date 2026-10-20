import sqlite3
import zipfile

import pytest

import projects.seller_workspace.core.product_records as PR
import projects.seller_workspace.core.retry as RT
import projects.seller_workspace.core.time_utils as TU
import projects.seller_workspace.services.backup as BS
import projects.seller_workspace.shop.export as SE
from projects.seller_workspace.core.conversions import convert_to_gbp
from projects.seller_workspace.core.url_utils import extract_hostname, get_content_after_domain, split_domain


def test_extract_hostname_accepts_urls_without_scheme():
    assert extract_hostname("www.amazon.co.uk:8080/item/1") == "www.amazon.co.uk"
    assert extract_hostname("https://shop.example.fr/path") == "shop.example.fr"


def test_split_domain_handles_simple_composite_and_invalid_hosts():
    assert split_domain("amazon.fr") == (None, "amazon", "fr")
    assert split_domain("a.b.amazon.co.uk") == ("a.b", "amazon", "co.uk")
    assert split_domain("co.uk") == (None, None, None)
    assert split_domain("localhost") == (None, None, None)
    assert split_domain(None) == (None, None, None)


def test_retry_operation_retries_locked_database(monkeypatch):
    monkeypatch.setattr(RT, "console", lambda *args, **kwargs: None)
    monkeypatch.setattr(RT.time, "sleep", lambda *_: None)
    calls = []

    def flaky(value):
        calls.append(value)
        if len(calls) == 1:
            raise sqlite3.OperationalError("database is locked")
        return f"ok-{value}"

    assert RT.retry_operation(flaky, "item", retry_attempts=2) == "ok-item"
    assert calls == ["item", "item"]


def test_retry_operation_stops_on_non_retryable_errors(monkeypatch):
    monkeypatch.setattr(RT, "console", lambda *args, **kwargs: None)

    def operational_error():
        raise sqlite3.OperationalError("syntax error")

    def generic_error():
        raise RuntimeError("boom")

    assert RT.retry_operation(operational_error, retry_attempts=3) is None
    assert RT.retry_operation(generic_error, retry_attempts=3) is None


def test_basic_conversion_and_url_helpers(monkeypatch):
    assert convert_to_gbp(12.345, "GBP") == 12.35
    assert convert_to_gbp(126, "$") == 100.0
    assert convert_to_gbp(116, "€") == 100.0

    assert get_content_after_domain("https://example.com/catalog/item") == "catalog"
    assert get_content_after_domain("https://example.com") is None

    monkeypatch.setattr(TU.time, "time", lambda: 1000 + (2 * 86400) + 1)
    assert TU.timestamp_to_days(1000) == 3


def test_create_zip_and_delete_file(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(BS, "console", lambda *args, **kwargs: None)

    source = tmp_path / "example.txt"
    source.write_text("backup me", encoding="utf-8")
    ignored = tmp_path / "missing.txt"

    zip_name = BS.create_zip([str(source), str(ignored)])

    assert zip_name is not None
    with zipfile.ZipFile(tmp_path / zip_name) as archive:
        assert archive.namelist() == ["example.txt"]

    BS.delete_file(zip_name)
    assert not (tmp_path / zip_name).exists()


def test_root_backup_returns_the_directory_to_the_parent_owner(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(BS, "console", lambda *args, **kwargs: None)
    monkeypatch.setattr(BS.os, "geteuid", lambda: 0)
    calls = {}
    monkeypatch.setattr(BS.os, "chown", lambda path, uid, gid: calls.setdefault("chown", (path, uid, gid)))
    monkeypatch.setattr(BS.os, "chmod", lambda path, mode: calls.setdefault("chmod", (path, mode)))
    source = tmp_path / "example.txt"
    source.write_text("backup me", encoding="utf-8")
    BS.create_zip([str(source)])
    parent = tmp_path.stat()
    assert calls["chown"][1:] == (parent.st_uid, parent.st_gid)
    assert calls["chmod"][1] == 0o775


def test_generate_reference_uses_domain_cache(tmp_path, monkeypatch):
    db_path = tmp_path / "database.db"
    conn = sqlite3.connect(db_path)
    conn.executescript("""
        CREATE TABLE providers (label TEXT, letter TEXT);
        CREATE TABLE countries (id INTEGER, letter TEXT, code TEXT);
        CREATE TABLE country_tlds (countryId INTEGER, tld TEXT);
        INSERT INTO providers VALUES ('amazon marketplace', 'A');
        INSERT INTO countries VALUES (44, 'K', 'uk');
        INSERT INTO countries VALUES (99, 'I', 'com');
        INSERT INTO country_tlds VALUES (44, 'co.uk');
        """)
    conn.commit()
    conn.close()

    monkeypatch.setattr(PR, "DATABASE", str(db_path))
    monkeypatch.setattr(PR, "console", lambda *args, **kwargs: None)
    PR.domain_reference_cache.clear()

    assert PR.generate_reference("https://seller.amazon.co.uk/item", 7) == "PAK000007"

    db_path.unlink()
    assert PR.generate_reference("https://www.amazon.co.uk/another", 8) == "PAK000008"


def test_generate_reference_rejects_invalid_urls(monkeypatch):
    monkeypatch.setattr(PR, "log_activity", lambda *_: None)

    with pytest.raises(ValueError):
        PR.generate_reference("", 1)
    with pytest.raises(ValueError):
        PR.generate_reference("localhost", 1)


def test_reference_id_helpers_use_cache_and_database(tmp_path, monkeypatch):
    db_path = tmp_path / "database.db"
    conn = sqlite3.connect(db_path)
    conn.executescript("""
        CREATE TABLE countries (id INTEGER, letter TEXT);
        CREATE TABLE providers (id INTEGER, letter TEXT);
        INSERT INTO countries VALUES (44, 'K');
        INSERT INTO providers VALUES (12, 'A');
        """)
    conn.commit()
    conn.close()

    monkeypatch.setattr(PR, "DATABASE", str(db_path))
    monkeypatch.setattr(PR, "console", lambda *args, **kwargs: None)
    monkeypatch.setattr(PR, "log_activity", lambda *_: None)
    PR.country_cache.clear()
    PR.provider_cache.clear()

    assert PR.get_country_id_from_reference("PAK000001") == 44
    assert PR.get_country_id_from_reference("PAK000002") == 44
    assert PR.get_provider_id_from_reference("PAK000001") == 12
    assert PR.get_provider_id_from_reference("PAK000002") == 12

    with pytest.raises(ValueError):
        PR.get_country_id_from_reference("bad")
    with pytest.raises(ValueError):
        PR.get_provider_id_from_reference("bad")


def test_filter_lowest_price_listings_prefers_available_stock():
    products = [
        ("Revise", "100", 0, 5.00),
        ("Revise", "100", 1, 7.00),
        ("Revise", "200", 0, 3.00),
        ("Revise", "200", 0, 2.50),
    ]

    assert SE.filter_lowest_price_listings(products) == [
        ("Revise", "100", 1, 7.00),
        ("Revise", "200", 0, 2.50),
    ]


def test_limit_products_to_shop_plan_keeps_first_products():
    products = [("Revise", str(index), 1, float(index)) for index in range(1, 402)]

    assert len(SE.limit_products_to_shop_plan(products, 200)) == 200
    assert len(SE.limit_products_to_shop_plan(products, 400)) == 400
    assert SE.limit_products_to_shop_plan(products, 400) == products[:400]
    assert SE.limit_products_to_shop_plan(products[:150], 200) == products[:150]
    assert SE.limit_products_to_shop_plan(products, None) == products


def test_export_body_and_subject(monkeypatch):
    monkeypatch.setattr(SE, "get_shop_listing_qty_price", lambda shop_id: [1, 2, 3])

    assert SE.generate_export_body(11) == "<html>Export en PJ - 3 produits</html>"
    assert SE.generate_export_subject(11) == "Export - Shop #11 MALANU LTD (EBAY UK)"
    assert SE.generate_export_subject(12) == "Export - Shop #12 LEXISTIN (EBAY FR)"
    assert SE.generate_export_subject(999) == "Export - Shop Undefined"


def test_send_export_uses_subject_body_and_attachment(monkeypatch):
    sent = {}
    monkeypatch.setattr(SE, "generate_export_subject", lambda shop_id: "subject")
    monkeypatch.setattr(SE, "generate_export_body", lambda shop_id: "body")
    monkeypatch.setattr(SE, "send_email", lambda *args: sent.setdefault("args", args))

    SE.send_export(11, "export.csv")

    assert sent["args"] == (11, "subject", "body", "export.csv", None, None)


def test_generate_shop_export_writes_csv(tmp_path, monkeypatch):
    db_path = tmp_path / "database.db"
    conn = sqlite3.connect(db_path)
    conn.executescript("""
        CREATE TABLE shops (id INTEGER, platformId INTEGER);
        CREATE TABLE platformParameters (platformId INTEGER, csvHeader TEXT, csvDelimiter TEXT);
        CREATE TABLE platformCsvColumns (platformId INTEGER, label TEXT, `order` INTEGER);
        INSERT INTO shops VALUES (7, 1);
        INSERT INTO platformParameters VALUES (1, 'HEADER', ';');
        INSERT INTO platformCsvColumns VALUES (1, 'Action', 1);
        INSERT INTO platformCsvColumns VALUES (1, 'Item number', 2);
        """)
    conn.commit()
    conn.close()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(SE, "DATABASE", str(db_path))
    monkeypatch.setattr(SE, "console", lambda *args, **kwargs: None)
    monkeypatch.setattr(SE.time, "time", lambda: 1234)
    monkeypatch.setattr(SE, "get_shop_plan_limit", lambda shop_id: 400)
    monkeypatch.setattr(
        SE,
        "get_shop_listing_qty_price",
        lambda shop_id, **kwargs: [
            ("Revise", "100", 1, 7.0),
            ("Revise", "100", 0, 5.0),
        ],
    )

    export = SE.generate_shop_export(7)

    assert export == "export-1234.csv"
    assert (tmp_path / export).read_text(encoding="utf-8").splitlines() == [
        "HEADER",
        "Action;Item number",
        "Revise;100;1;7.0",
    ]


def test_generate_shop_export_limits_products_to_shop_plan(tmp_path, monkeypatch):
    db_path = tmp_path / "database.db"
    conn = sqlite3.connect(db_path)
    conn.executescript("""
        CREATE TABLE shops (id INTEGER, platformId INTEGER);
        CREATE TABLE platformParameters (platformId INTEGER, csvHeader TEXT, csvDelimiter TEXT);
        CREATE TABLE platformCsvColumns (platformId INTEGER, label TEXT, `order` INTEGER);
        INSERT INTO shops VALUES (7, 1);
        INSERT INTO platformParameters VALUES (1, 'HEADER', ';');
        INSERT INTO platformCsvColumns VALUES (1, 'Action', 1);
        INSERT INTO platformCsvColumns VALUES (1, 'Item number', 2);
        """)
    conn.commit()
    conn.close()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(SE, "DATABASE", str(db_path))
    monkeypatch.setattr(SE, "console", lambda *args, **kwargs: None)
    monkeypatch.setattr(SE.time, "time", lambda: 1234)
    monkeypatch.setattr(SE, "get_shop_plan_limit", lambda shop_id: 2)
    monkeypatch.setattr(
        SE,
        "get_shop_listing_qty_price",
        lambda shop_id: [
            ("Revise", "100", 1, 7.0),
            ("Revise", "200", 1, 8.0),
            ("Revise", "300", 1, 9.0),
        ],
    )

    export = SE.generate_shop_export(7)

    assert (tmp_path / export).read_text(encoding="utf-8").splitlines() == [
        "HEADER",
        "Action;Item number",
        "Revise;100;1;7.0",
        "Revise;200;1;8.0",
    ]


def test_generate_shop_export_returns_none_without_platform(tmp_path, monkeypatch):
    db_path = tmp_path / "database.db"
    conn = sqlite3.connect(db_path)
    conn.executescript("""
        CREATE TABLE shops (id INTEGER, platformId INTEGER);
        CREATE TABLE platformParameters (platformId INTEGER, csvHeader TEXT, csvDelimiter TEXT);
        """)
    conn.commit()
    conn.close()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(SE, "DATABASE", str(db_path))
    monkeypatch.setattr(SE, "console", lambda *args, **kwargs: None)

    assert SE.generate_shop_export(7) is None


def test_get_shop_update_rows_reuses_csv_filtering_and_plan_limit(monkeypatch):
    monkeypatch.setattr(
        SE,
        "get_shop_listing_qty_price",
        lambda shop_id, **kwargs: [
            ("Revise", "100", 0, 5.0),
            ("Revise", "100", 1, 7.0),
            ("Revise", "200", 1, 8.0),
        ],
    )
    monkeypatch.setattr(SE, "get_shop_plan_limit", lambda shop_id: 1)

    assert SE.get_shop_update_rows(7) == [("Revise", "100", 1, 7.0)]
