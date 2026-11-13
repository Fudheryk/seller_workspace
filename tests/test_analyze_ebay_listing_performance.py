import sqlite3

from projects.seller_workspace.scripts.diagnostics.analyze_ebay_listing_performance import (
    analyze_listing,
)


def _database(tmp_path):
    path = tmp_path / "performance.db"
    with sqlite3.connect(path) as conn:
        conn.executescript(
            """
            CREATE TABLE products (
                id INTEGER PRIMARY KEY, title TEXT, reference TEXT, url TEXT,
                price REAL, quantity INTEGER, online INTEGER
            );
            CREATE TABLE listings (
                shopId INTEGER, productId INTEGER, ebayId TEXT,
                pricingMode TEXT, pricingValue TEXT, pricingManaged INTEGER
            );
            CREATE TABLE ebayDiscoveredListings (
                shopId INTEGER, ebayId TEXT, marketplaceId TEXT, currency TEXT,
                currentPrice TEXT, availableQuantity INTEGER, remoteState TEXT
            );
            CREATE TABLE ebayListingDailyMetrics (
                shopId INTEGER, ebayId TEXT, day TEXT,
                salePriceValue REAL, totalImpressionsValue INTEGER,
                impressionsValue INTEGER, viewsValue INTEGER,
                unitsSoldValue INTEGER, salesAmountValue REAL
            );
            CREATE TABLE ebayMarketplaceProfitSettings (
                shopId INTEGER, marketplaceId TEXT, ebayVariableFeeRate TEXT,
                ebayFixedFee TEXT, defaultAdvertisingRate TEXT,
                minimumNetMargin TEXT, marginCoefficient TEXT, marginBase TEXT
            );
            CREATE TABLE ebayListingAdvertisingRates (
                shopId INTEGER, ebayId TEXT, advertisingRate TEXT
            );
            CREATE TABLE trackings (
                productId INTEGER, available INTEGER, created INTEGER, updated INTEGER
            );
            INSERT INTO products VALUES
                (7, 'Test listing', 'REF-7', 'https://supplier.test/7', 50, 1, 1);
            INSERT INTO listings VALUES (1, 7, '123', 'amount', '20', 0);
            INSERT INTO ebayDiscoveredListings VALUES
                (1, '123', 'EBAY_DE', 'EUR', '70', 1, 'active');
            INSERT INTO ebayMarketplaceProfitSettings VALUES
                (1, 'EBAY_DE', '10', '0.35', '2', '17', '0.26', '7');
            INSERT INTO ebayListingAdvertisingRates VALUES (1, '123', '2');
            INSERT INTO trackings VALUES (7, 1, 1790000000, 1790003600);
            """
        )
        for day in range(1, 11):
            conn.execute(
                "INSERT INTO ebayListingDailyMetrics VALUES (1,'123',?,100,10,3,1,0,0)",
                (f"2026-10-{day:02d}",),
            )
        for day in range(11, 21):
            conn.execute(
                "INSERT INTO ebayListingDailyMetrics VALUES (1,'123',?,90,20,6,0,0,0)",
                (f"2026-10-{day:02d}",),
            )
    return path


def test_reports_price_period_traffic_changes(tmp_path):
    report = analyze_listing(
        "123", database=_database(tmp_path), days=20, end_day="2026-10-20"
    )

    before, after = report["pricePeriods"]
    assert before["price"] == 100.0
    assert before["impressionsPerObservedDay"] == 10.0
    assert before["views"] == 10
    assert after["price"] == 90.0
    assert after["impressionsPerObservedDay"] == 20.0
    assert after["views"] == 0
    assert after["comparisonWithPrevious"] == {
        "priceChangePct": -10.0,
        "impressionsPerDayChangePct": 100.0,
        "viewsPerDayChangePct": -100.0,
        "viewRatePointChange": -10.0,
    }


def test_is_read_only_and_reports_economics(tmp_path):
    database = _database(tmp_path)
    before = database.stat().st_size

    report = analyze_listing(
        "123", database=database, days=20, end_day="2026-10-20"
    )

    assert report["economics"]["absoluteDelta"] == 20.0
    assert report["economics"]["multiplier"] == 1.4
    assert report["economics"]["estimatedNetBeforeTax"] == 11.25
    assert report["recommendation"]["decision"] == "WATCH"
    assert database.stat().st_size == before
