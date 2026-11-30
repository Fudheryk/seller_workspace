import sqlite3
from datetime import datetime, timezone

import pytest
from flask import Flask

from projects.seller_workspace.services.ebay.sales import SalesError, list_month_sales
from projects.seller_workspace.services.ebay.shop_overview_api import init_app as init_overview_api
from projects.seller_workspace.services.web_auth import authenticate_web_user, create_web_user


def _database(tmp_path):
    database = tmp_path / "sales.db"
    with sqlite3.connect(database) as conn:
        conn.executescript(
            """
            CREATE TABLE shopParameters (shopId INTEGER PRIMARY KEY, name TEXT);
            INSERT INTO shopParameters VALUES (1, 'Sudarat'), (11, 'MALANU LTD');
            CREATE TABLE ebayDiscoveredListings (
                shopId INTEGER NOT NULL, ebayId TEXT NOT NULL,
                marketplaceId TEXT NOT NULL, remoteState TEXT NOT NULL,
                title TEXT NOT NULL DEFAULT '', imageUrl TEXT NOT NULL DEFAULT '',
                sku TEXT NOT NULL DEFAULT '', PRIMARY KEY(shopId, ebayId)
            );
            INSERT INTO ebayDiscoveredListings VALUES
                (1, '111', 'EBAY_FR', 'active', 'Produit FR', 'fr.jpg', 'FR-SKU'),
                (1, '112', 'EBAY_DE', 'active', 'Produkt DE', 'de.jpg', 'DE-SKU'),
                (1, '113', 'EBAY_US', 'ended', 'Old US', '', 'US-SKU'),
                (11, '211', 'EBAY_GB', 'active', 'UK product', 'gb.jpg', 'GB-SKU');
            CREATE TABLE ebayOrderLines (
                shopId INTEGER NOT NULL, orderId TEXT NOT NULL, lineItemId TEXT NOT NULL,
                ebayId TEXT NOT NULL, marketplaceId TEXT NOT NULL DEFAULT '',
                creationDate TEXT NOT NULL DEFAULT '', utcDay TEXT NOT NULL,
                quantity TEXT NOT NULL, amount TEXT NOT NULL, currency TEXT NOT NULL DEFAULT '',
                orderFulfillmentStatus TEXT NOT NULL DEFAULT '', orderPaymentStatus TEXT NOT NULL DEFAULT '',
                cancelState TEXT NOT NULL DEFAULT '', refundAmount TEXT NOT NULL DEFAULT '',
                refundedQuantity TEXT NOT NULL DEFAULT '', marketplaceFee TEXT NOT NULL DEFAULT '',
                discountAmount TEXT NOT NULL DEFAULT '', promotionCount INTEGER NOT NULL DEFAULT 0,
                effectiveQuantity TEXT NOT NULL, effectiveAmount TEXT NOT NULL,
                syncedAt INTEGER NOT NULL, PRIMARY KEY(shopId, orderId, lineItemId)
            );
            CREATE TABLE ebayListingDailyMetricsVertical (
                shopId INTEGER NOT NULL, ebayId TEXT NOT NULL, day TEXT NOT NULL,
                metric TEXT NOT NULL, value TEXT, quality TEXT NOT NULL,
                PRIMARY KEY(shopId, ebayId, day, metric)
            );
            """
        )
        conn.executemany(
            "INSERT INTO ebayOrderLines VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                (1, "FR-1", "1", "111", "EBAY_FR", "2026-11-03T10:00:00Z", "2026-11-03", "2", "50", "EUR", "FULFILLED", "PAID", "NONE_REQUESTED", "", "", "", "", 0, "2", "50", 10),
                (1, "US-OLD", "1", "113", "EBAY_US", "2026-10-02T10:00:00Z", "2026-10-02", "1", "40", "USD", "FULFILLED", "PAID", "NONE_REQUESTED", "", "", "", "", 0, "1", "40", 10),
                (11, "GB-1", "1", "211", "EBAY_GB", "2026-11-04T10:00:00Z", "2026-11-04", "1", "100", "GBP", "FULFILLED", "FULLY_REFUNDED", "NONE_REQUESTED", "100", "1", "13", "5", 1, "0", "0", 10),
            ),
        )
        conn.executemany(
            "INSERT INTO ebayListingDailyMetricsVertical VALUES (?,?,?,?,?,?)",
            (
                (1, "111", "2026-11-03", "ad_spend", "2.50", "observed"),
                (1, "111", "2026-11-03", "selling_fee", "6.50", "observed"),
                (1, "111", "2026-11-03", "refund_amount", "0.00", "observed"),
                (11, "211", "2026-11-04", "ad_spend", "4.00", "observed"),
                (11, "211", "2026-11-04", "refund_amount", "100.00", "observed"),
            ),
        )
    return database


def test_month_sales_defaults_to_current_month_and_keeps_currencies_separate(tmp_path):
    page = list_month_sales(
        [1, 11],
        shop_id=11,
        now=datetime(2026, 11, 9, tzinfo=timezone.utc),
        database=_database(tmp_path),
    )

    assert page["period"] == {
        "year": 2026, "month": 11, "startDay": "2026-11-01",
        "endDay": "2026-11-30", "timeBasis": "UTC",
    }
    assert {item["marketplaceId"] for item in page["marketplaces"]} == {"EBAY_GB"}
    assert page["summary"]["orders"] == 1
    assert page["summary"]["unitsOrdered"] == 1
    assert page["summary"]["unitsNet"] == 0
    assert {item["currency"] for item in page["summary"]["currencies"]} == {"GBP"}
    totals = {item["currency"]: item for item in page["summary"]["currencies"]}
    assert totals["GBP"]["refundAmount"] == "100.00"
    assert totals["GBP"]["couponAmount"] == "5.00"
    assert totals["GBP"]["couponUses"] == 1
    assert [row["orderId"] for row in page["rows"]] == ["GB-1"]
    assert page["rows"][0]["status"] == "refunded"
    assert page["rows"][0]["advertisingFee"] == "4.00"
    assert page["rows"][0]["marketplaceFee"] == "13.00"
    assert page["rows"][0]["refundAmount"] == "100.00"


def test_shop_filter_limits_sales_and_marketplace_choices_to_active_listings(tmp_path):
    page = list_month_sales(
        [1, 11], shop_id=11, year=2026, month=11, database=_database(tmp_path),
    )

    assert page["selectedShopId"] == 11
    assert page["marketplaces"] == [{"marketplaceId": "EBAY_GB", "listingCount": 1}]
    assert [row["shopId"] for row in page["rows"]] == [11]


def test_marketplace_and_month_filters_use_stored_order_lines(tmp_path):
    database = _database(tmp_path)

    current = list_month_sales([1, 11], shop_id=1, marketplace_id="EBAY_FR", year=2026, month=11, database=database)
    historical = list_month_sales([1, 11], shop_id=1, marketplace_id="EBAY_US", year=2026, month=10, database=database)

    assert [row["ebayId"] for row in current["rows"]] == ["111"]
    assert current["rows"][0]["marketplaceFee"] == "6.50"
    assert current["rows"][0]["marketplaceFeeState"] == "observed"
    assert current["rows"][0]["advertisingFee"] == "2.50"
    assert current["rows"][0]["refundAmount"] == "0.00"
    assert [row["ebayId"] for row in historical["rows"]] == ["113"]
    assert historical["rows"][0]["marketplaceFee"] == "0.00"
    assert historical["rows"][0]["marketplaceFeeState"] == "api_absent_zero"
    assert "EBAY_US" not in {item["marketplaceId"] for item in historical["marketplaces"]}


def test_month_sales_rejects_a_shop_outside_the_authorized_scope(tmp_path):
    with pytest.raises(SalesError, match="not available"):
        list_month_sales([1], shop_id=11, year=2026, month=11, database=_database(tmp_path))


def test_sales_api_uses_the_authenticated_users_shop_scope(tmp_path):
    database = _database(tmp_path)
    with sqlite3.connect(database) as conn:
        conn.executescript("CREATE TABLE shops (id INTEGER PRIMARY KEY); INSERT INTO shops VALUES (1), (11), (12);")
    create_web_user("seller@example.com", "a-long-test-password", [1, 11], database=database)
    session = authenticate_web_user("seller@example.com", "a-long-test-password", database=database)
    app = Flask(__name__)
    app.config.update(TESTING=True, EBAY_LISTING_DATABASE=str(database), WEB_AUTH_DATABASE=str(database))
    init_overview_api(app)
    client = app.test_client()
    client.set_cookie("w3line_web_session", session.token, domain="localhost")

    response = client.post("/api/shops/sales", json={"shopId": 1, "year": 2026, "month": 11})
    categories = client.post("/api/shops/sales-categories", json={"shopId": 1, "days": 90})
    missing = client.post("/api/shops/sales", json={"shopId": None, "year": 2026, "month": 11})
    denied = client.post("/api/shops/sales", json={"shopId": 12, "year": 2026, "month": 11})

    assert response.status_code == 200
    assert categories.status_code == 200
    assert categories.get_json()["period"]["days"] == 90
    assert {row["shopId"] for row in response.get_json()["rows"]} == {1}
    assert missing.status_code == 400
    assert denied.status_code == 403
