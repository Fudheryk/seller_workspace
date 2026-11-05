import json
import sqlite3

from projects.seller_workspace.services.onbuy.schema import initialize_onbuy_schema
from projects.seller_workspace.services.onbuy.repository import list_catalog
from projects.seller_workspace.services.onbuy.source import (
    list_vevor_products_for_shop,
    source_identity,
    valid_gtin,
)


def base_database(path):
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE shops (id INTEGER PRIMARY KEY);
        CREATE TABLE products (
            id INTEGER PRIMARY KEY, reference TEXT, url TEXT, title TEXT, price NUMERIC,
            quantity INTEGER, online INTEGER, updated INTEGER, countryId INTEGER, providerId INTEGER
        );
        CREATE TABLE providers (id INTEGER PRIMARY KEY, label TEXT);
        CREATE TABLE countries (id INTEGER PRIMARY KEY, code TEXT, label TEXT);
        CREATE TABLE listings (shopId INTEGER, productId INTEGER);
        CREATE TABLE ebaySourceCaptures (
            id INTEGER PRIMARY KEY, sourceType TEXT, sourceId TEXT, sourceUrl TEXT,
            rawPayloadJson TEXT, capturedAt INTEGER
        );
        INSERT INTO shops VALUES (1), (2);
        INSERT INTO providers VALUES (1, 'VEVOR');
        INSERT INTO countries VALUES (3, 'uk', 'United Kingdom');
        """
    )
    conn.commit()
    conn.close()
    initialize_onbuy_schema(path)


def test_gtin_validation_and_mpn_fallback():
    assert valid_gtin("4006381333931") == "4006381333931"
    assert valid_gtin("4006381333932") is None
    exact = source_identity({"EAN": "4006381333931", "brand": "VEVOR"})
    assert exact.method == "gtin" and not exact.review_required
    fallback = source_identity({"MPN": "ABC-42", "brand": "VEVOR"})
    assert fallback.method == "mpn_brand" and not fallback.review_required
    ambiguous = source_identity({"model": "ABC-42"})
    assert ambiguous.review_required


def test_source_is_scoped_to_shop_and_quantity_is_not_claimed_reliable(tmp_path):
    database = tmp_path / "workspace.sqlite3"
    base_database(database)
    with sqlite3.connect(database) as conn:
        conn.execute(
            "INSERT INTO products VALUES (1, 'V1', 'https://www.vevor.co.uk/x-p_010278195271', 'Product one', 10, 1, 1, 100, 3, 1)"
        )
        conn.execute(
            "INSERT INTO products VALUES (2, 'V2', 'https://www.vevor.co.uk/y-p_010278195272', 'Product two', 20, 1, 1, 100, 3, 1)"
        )
        conn.execute("INSERT INTO listings VALUES (1, 1)")
        conn.execute("INSERT INTO listings VALUES (2, 2)")
        conn.execute(
            "INSERT INTO ebaySourceCaptures VALUES (1, 'vevor', '010278195271', ?, ?, 100)",
            (
                "https://www.vevor.co.uk/x-p_010278195271",
                json.dumps({"facts": {"EAN": "4006381333931", "brand": "VEVOR"}}),
            ),
        )
    rows, total = list_vevor_products_for_shop(1, database=database)
    assert total == 1
    assert rows[0]["productId"] == 1
    assert rows[0]["quantityReliable"] is False
    assert rows[0]["supplierQuantitySignal"] == 1


def test_catalog_status_filter_is_applied_before_pagination(tmp_path):
    database = tmp_path / "workspace.sqlite3"
    base_database(database)
    products = [
        (
            product_id, f"V{product_id}",
            f"https://www.vevor.co.uk/item-p_{product_id:012d}",
            f"Product {product_id}", 10, 1, 1, product_id, 3, 1,
        )
        for product_id in range(1, 206)
    ]
    with sqlite3.connect(database) as conn:
        conn.executemany("INSERT INTO products VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", products)
        conn.executemany("INSERT INTO listings VALUES (1, ?)", ((row[0],) for row in products))
        conn.executemany(
            """INSERT INTO marketplaceCatalogMatches (
                   shopId, productId, marketplace, marketCode, catalogProductId,
                   status, source, checkedAt
               ) VALUES (1, ?, 'ONBUY', 'gb', ?, 'confirmed', 'test', 100)""",
            ((row[0], f"OPC-{row[0]}") for row in products),
        )

    rows, total = list_catalog(
        1, status="confirmed", limit=10, offset=200, database=database
    )
    assert total == 205
    assert len(rows) == 5
    assert all(row["catalogStatus"] == "confirmed" for row in rows)
