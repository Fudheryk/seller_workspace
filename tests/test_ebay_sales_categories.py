import sqlite3
from datetime import date

import pytest

from projects.seller_workspace.services.ebay.sales_categories import (
    SalesCategoryError,
    analyze_sales_categories,
    ensure_sales_category_schema,
    supplier_category_id,
)


def _database(tmp_path):
    database = tmp_path / "sales-categories.db"
    with sqlite3.connect(database) as conn:
        conn.executescript(
            """
            CREATE TABLE products (
                id INTEGER PRIMARY KEY, providerId INTEGER NOT NULL, url TEXT NOT NULL
            );
            INSERT INTO products VALUES
                (1, 1, 'https://www.vevor.fr/foo-c_10001/product-p_1'),
                (2, 1, 'https://www.vevor.fr/bar-c_10002/product-p_2');
            CREATE TABLE ebayDiscoveredListings (
                shopId INTEGER NOT NULL, ebayId TEXT NOT NULL, marketplaceId TEXT NOT NULL,
                remoteState TEXT NOT NULL, productId INTEGER,
                PRIMARY KEY(shopId, ebayId)
            );
            INSERT INTO ebayDiscoveredListings VALUES
                (1, '111', 'EBAY_FR', 'active', 1),
                (1, '112', 'EBAY_FR', 'active', 2),
                (11, '211', 'EBAY_GB', 'active', 2);
            CREATE TABLE ebayListingStartTimes (
                shopId INTEGER NOT NULL, ebayId TEXT NOT NULL, marketplaceId TEXT NOT NULL,
                startTime TEXT NOT NULL, PRIMARY KEY(shopId, ebayId)
            );
            INSERT INTO ebayListingStartTimes VALUES
                (1, '111', 'EBAY_FR', '2026-01-01T00:00:00Z'),
                (1, '112', 'EBAY_FR', '2026-01-01T00:00:00Z');
            CREATE TABLE ebayOrderLines (
                shopId INTEGER NOT NULL, orderId TEXT NOT NULL, lineItemId TEXT NOT NULL,
                ebayId TEXT NOT NULL, marketplaceId TEXT NOT NULL, utcDay TEXT NOT NULL,
                effectiveQuantity TEXT NOT NULL, effectiveAmount TEXT NOT NULL
            );
            INSERT INTO ebayOrderLines VALUES
                (1, 'A', '1', '111', 'EBAY_FR', '2026-01-02', '1', '10'),
                (1, 'B', '1', '111', 'EBAY_FR', '2026-01-03', '1', '10'),
                (1, 'C', '1', '111', 'EBAY_FR', '2026-01-04', '1', '10'),
                (1, 'D', '1', '111', 'EBAY_FR', '2026-01-05', '1', '10'),
                (1, 'E', '1', '111', 'EBAY_FR', '2026-01-06', '1', '10'),
                (1, 'REFUND', '1', '112', 'EBAY_FR', '2026-01-07', '1', '0'),
                (11, 'OTHER-SHOP', '1', '211', 'EBAY_GB', '2026-01-07', '9', '900');
            """
        )
        ensure_sales_category_schema(conn)
        conn.executemany(
            """INSERT INTO supplierSalesCategoryMappings
               (providerId, supplierCategoryId, family, topCategoryId, source,
                sampleUrl, refreshedAt, error) VALUES (1, ?, ?, ?, 'test', '', 10, '')""",
            (("10001", "Aménagement extérieur et terrasse", "40020"), ("10002", "Auto et moto", "40002")),
        )
    return database


def test_sales_category_report_compares_sales_with_listing_day_exposure(tmp_path):
    report = analyze_sales_categories(
        [1], shop_id=1, days=10, today=date(2026, 1, 10), database=_database(tmp_path)
    )

    assert report["period"]["startDay"] == "2026-01-01"
    assert report["summary"]["retainedUnits"] == 5
    assert report["summary"]["activeListings"] == 2
    assert report["summary"]["averageExposedListings"] == 2
    rows = {row["category"]: row for row in report["categories"]}
    assert rows["Aménagement extérieur et terrasse"]["performanceIndex"] == 2
    assert rows["Auto et moto"]["performanceIndex"] == 0
    assert report["recommendations"][0]["category"] == "Aménagement extérieur et terrasse"
    assert "Aménagement extérieur" in report["narrative"]["headline"]
    assert report["selectedShopId"] == 1


def test_sales_category_report_validates_scope_and_period(tmp_path):
    database = _database(tmp_path)
    with pytest.raises(SalesCategoryError, match="not available"):
        analyze_sales_categories([1], shop_id=2, database=database)
    with pytest.raises(SalesCategoryError, match="between"):
        analyze_sales_categories([1], shop_id=1, days=2, database=database)


def test_supplier_category_id_comes_from_the_supplier_url():
    assert supplier_category_id("https://www.vevor.fr/foo-c_10768/product-p_1") == "10768"
    assert supplier_category_id("https://example.com/no-category") == ""
