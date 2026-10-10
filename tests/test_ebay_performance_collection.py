import sqlite3
import time

from projects.seller_workspace.services.ebay.discovered_listings import (
    DiscoveredListingObservation,
    upsert_discovered_listing,
)
from projects.seller_workspace.services.ebay.performance_collection import (
    PERFORMANCE_RETRY_DELAYS_SECONDS,
    claim_due_performance_retry,
    collect_shop_day,
    finish_performance_collection,
    parse_traffic_report,
    record_comparable_offer,
    record_listing_observation,
    record_supplier_offer,
    snapshot_known_state,
    store_orders,
    store_traffic_report,
)


def _database(tmp_path):
    path = tmp_path / "performance.db"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE shops (id INTEGER PRIMARY KEY)")
        conn.execute("INSERT INTO shops VALUES (1)")
    return path


def _observation(**overrides):
    values = dict(
        shop_id=1,
        marketplace_id="EBAY_GB",
        ebay_id="111",
        channel="api",
        title="Lamp",
        current_price="12.50",
        currency="GBP",
        category_id="15709",
        category_name="Trainers",
        image_url="https://example.invalid/a.jpg",
        raw={"aspects": {"Brand": "Nike"}},
    )
    values.update(overrides)
    return DiscoveredListingObservation(**values)


def test_listing_observation_keeps_changes_and_a_daily_price(tmp_path):
    database = _database(tmp_path)
    upsert_discovered_listing(_observation(), observed_at=1_700_000_000, database=database)
    upsert_discovered_listing(_observation(), observed_at=1_700_000_100, database=database)
    upsert_discovered_listing(
        _observation(current_price="13.00", title="Lamp v2"),
        observed_at=1_700_000_200,
        database=database,
    )

    with sqlite3.connect(database) as conn:
        changes = conn.execute("SELECT field, value FROM ebayListingFieldChanges ORDER BY observedAt, field").fetchall()
        prices = conn.execute(
            "SELECT day, value, quality FROM ebayListingMetricDays WHERE metric='sale_price'"
        ).fetchall()
    assert ("sale_price", "12.50") in changes
    assert ("title", "Lamp") in changes
    assert ("title", "Lamp v2") in changes
    assert ("aspects", '{"Brand": "Nike"}') in changes
    assert "image_url" not in {field for field, _value in changes}
    assert changes.count(("sale_price", "12.50")) == 1
    assert ("sale_price", "13.00") in changes
    assert prices[-1][1:] == ("13.00", "observed")


def test_missing_traffic_is_not_stored_as_zero(tmp_path):
    database = _database(tmp_path)
    payload = {
        "header": {
            "metrics": [
                {"key": "LISTING_IMPRESSION_TOTAL"},
                {"key": "LISTING_VIEWS_TOTAL"},
            ]
        },
        "records": [
            {
                "dimensionValues": [{"value": "111"}],
                "metricValues": [
                    {"value": "4", "applicable": True},
                    {"applicable": False},
                ],
            }
        ],
    }
    assert parse_traffic_report(payload)[0]["views"] == ("missing", None)
    store_traffic_report(1, "2026-10-09", payload, updated=10, database=database)
    with sqlite3.connect(database) as conn:
        rows = conn.execute("SELECT metric, value, quality FROM ebayListingMetricDays ORDER BY metric").fetchall()
    assert rows == [("impressions", "4", "observed"), ("views", None, "missing")]


def test_orders_sum_quantity_and_amount_per_listing(tmp_path):
    database = _database(tmp_path)
    stored = store_orders(
        1,
        "2026-10-09",
        [
            {
                "lineItems": [
                    {"legacyItemId": "111", "quantity": 2, "lineItemCost": {"value": "10.00"}},
                    {"legacyItemId": "111", "quantity": 1, "lineItemCost": {"value": "5.50"}},
                ],
            }
        ],
        updated=10,
        database=database,
    )
    assert stored == 1
    with sqlite3.connect(database) as conn:
        rows = dict(conn.execute("SELECT metric, value FROM ebayListingMetricDays WHERE ebayId='111'").fetchall())
    assert rows["units_sold"] == "3"
    assert rows["sales_amount"] == "15.50"


def test_supplier_cost_and_comparable_price_keep_changes(tmp_path):
    database = _database(tmp_path)
    assert record_supplier_offer(
        7, price="4.20", shipping="1.00", observed_at=10, source="supplier_monitor", database=database
    )
    assert (
        record_supplier_offer(
            7, price="4.20", shipping="1.00", observed_at=11, source="supplier_monitor", database=database
        )
        == []
    )
    assert record_supplier_offer(
        7, price="4.50", shipping=None, observed_at=12, source="supplier_monitor", database=database
    ) == ["supplier_price"]
    record_comparable_offer(1, "111", "19.99", currency="GBP", observed_at=12, source="browse", database=database)
    with sqlite3.connect(database) as conn:
        offers = conn.execute("SELECT field, value FROM supplierOfferChanges ORDER BY observedAt, field").fetchall()
        comparables = conn.execute("SELECT price FROM ebayComparableOffers").fetchall()
    assert ("supplier_price", "4.20") in offers
    assert offers.count(("supplier_price", "4.20")) == 1
    assert ("supplier_price", "4.50") in offers
    assert comparables == [("19.99",)]


def test_collect_shop_day_stores_traffic_and_reports_order_failure(tmp_path):
    database = _database(tmp_path)
    with sqlite3.connect(database) as conn:
        conn.execute("""
            CREATE TABLE ebayDiscoveredListings (
                shopId INTEGER, ebayId TEXT, marketplaceId TEXT, remoteState TEXT
            )
            """)
        conn.execute("INSERT INTO ebayDiscoveredListings VALUES (1, '111', 'EBAY_DE', 'active')")
    seen = []

    class Client:
        def get_json(self, path, params=None, marketplace_id=None):
            if path.endswith("traffic_report"):
                seen.append(marketplace_id)
                return {
                    "header": {"metrics": [{"key": "LISTING_IMPRESSION_TOTAL"}, {"key": "LISTING_VIEWS_TOTAL"}]},
                    "records": [
                        {
                            "dimensionValues": [{"value": "111"}],
                            "metricValues": [{"value": "8", "applicable": True}, {"value": "1", "applicable": True}],
                        }
                    ],
                }
            raise RuntimeError("orders unavailable")

    result = collect_shop_day(1, "2026-10-09", Client(), "EBAY_GB", updated=10, database=database)
    assert seen == ["EBAY_DE"]
    assert result["traffic"] == 1
    assert result["sales"] == 0
    assert result["errors"] == ["orders: orders unavailable"]
    unchanged = record_listing_observation(
        1,
        "111",
        {"title": ""},
        observed_at=10,
        source="api",
        database=database,
    )
    assert unchanged["changed"] == []


def test_local_snapshot_records_current_listing_and_supplier_cost_once(tmp_path):
    database = _database(tmp_path)
    with sqlite3.connect(database) as conn:
        conn.executescript("""
            CREATE TABLE ebayDiscoveredListings (
                shopId INTEGER, ebayId TEXT, currentPrice TEXT, title TEXT,
                categoryId TEXT, categoryName TEXT, imageUrl TEXT, remoteState TEXT
            );
            CREATE TABLE products (id INTEGER PRIMARY KEY, price TEXT);
            CREATE TABLE supplierMonitorObservations (
                productId INTEGER, shippingPrice TEXT, observedAt INTEGER
            );
            INSERT INTO ebayDiscoveredListings VALUES
                (1, '111', '12.50', 'Lamp', '15709', 'Trainers', 'https://example.invalid/a.jpg', 'active');
            INSERT INTO products VALUES (7, '4.20');
            INSERT INTO supplierMonitorObservations VALUES (7, '1.00', 5);
            """)
    assert snapshot_known_state(observed_at=20, database=database) == {"listings": 1, "products": 1}
    assert snapshot_known_state(observed_at=30, database=database) == {"listings": 1, "products": 1}
    with sqlite3.connect(database) as conn:
        changes = conn.execute("SELECT COUNT(*) FROM ebayListingFieldChanges").fetchone()[0]
        offers = conn.execute("SELECT COUNT(*) FROM supplierOfferChanges").fetchone()[0]
        prices = conn.execute("SELECT COUNT(*) FROM ebayListingMetricDays WHERE metric='sale_price'").fetchone()[0]
    assert changes == 4
    assert offers == 2
    assert prices == 1


def test_advertising_rate_uses_the_platform_setting_when_ebay_has_none(tmp_path):
    database = _database(tmp_path)
    with sqlite3.connect(database) as conn:
        conn.executescript("""
            CREATE TABLE ebayDiscoveredListings (
                shopId INTEGER, ebayId TEXT, marketplaceId TEXT, currentPrice TEXT,
                title TEXT, categoryId TEXT, categoryName TEXT, remoteState TEXT
            );
            CREATE TABLE ebayListingAdvertisingRates (
                shopId INTEGER, ebayId TEXT, advertisingRate TEXT
            );
            CREATE TABLE ebayMarketplaceProfitSettings (
                shopId INTEGER, marketplaceId TEXT, defaultAdvertisingRate TEXT
            );
            INSERT INTO ebayDiscoveredListings VALUES
                (1, '111', 'EBAY_DE', '12.50', 'Lamp', '15709', 'Trainers', 'active'),
                (1, '222', 'EBAY_FR', '9.00', 'Chair', '15709', 'Trainers', 'active');
            INSERT INTO ebayListingAdvertisingRates VALUES (1, '111', '13.2');
            INSERT INTO ebayMarketplaceProfitSettings VALUES (1, 'EBAY_DE', '2.0'), (1, 'EBAY_FR', '2.0');
            """)
    snapshot_known_state(observed_at=20, database=database)
    snapshot_known_state(observed_at=30, database=database)
    with sqlite3.connect(database) as conn:
        changes = conn.execute(
            "SELECT ebayId, value, source FROM ebayListingFieldChanges WHERE field='ad_rate' ORDER BY ebayId"
        ).fetchall()
        metrics = conn.execute(
            "SELECT ebayId, value, source FROM ebayListingMetricDays WHERE metric='ad_rate' ORDER BY ebayId"
        ).fetchall()
    assert changes == [("111", "13.2", "ebay_listing"), ("222", "2.0", "platform_fallback")]
    assert metrics == [("111", "13.2", "ebay_listing"), ("222", "2.0", "platform_fallback")]


def test_every_active_listing_is_covered_and_absence_stays_missing(tmp_path):
    database = _database(tmp_path)
    with sqlite3.connect(database) as conn:
        conn.execute("""
            CREATE TABLE ebayDiscoveredListings (
                shopId INTEGER, ebayId TEXT, marketplaceId TEXT, remoteState TEXT
            )
            """)
        conn.executemany(
            "INSERT INTO ebayDiscoveredListings VALUES (1, ?, 'EBAY_FR', 'active')",
            [("111",), ("222",)],
        )

    class Client:
        def get_json(self, path, params=None, marketplace_id=None):
            if path.endswith("traffic_report"):
                if "listing_ids:{111|222}" not in params["filter"]:
                    return {"header": {"metrics": []}, "records": []}
                return {
                    "header": {
                        "metrics": [
                            {"key": "LISTING_IMPRESSION_TOTAL"},
                            {"key": "LISTING_VIEWS_TOTAL"},
                        ]
                    },
                    "records": [
                        {
                            "dimensionValues": [{"value": "111"}],
                            "metricValues": [
                                {"value": "4", "applicable": True},
                                {"applicable": False},
                            ],
                        }
                    ],
                }
            return {"orders": [], "total": 0}

    result = collect_shop_day(1, "2026-10-09", Client(), "EBAY_FR", updated=10, database=database)
    assert result["traffic"] == 2
    assert result["sales"] == 2
    assert result["errors"] == []
    with sqlite3.connect(database) as conn:
        rows = conn.execute(
            "SELECT ebayId, metric, value, quality FROM ebayListingMetricDays ORDER BY ebayId, metric"
        ).fetchall()
    assert ("222", "impressions", None, "missing") in rows
    assert ("222", "views", None, "missing") in rows
    assert ("111", "views", None, "missing") in rows
    assert ("111", "units_sold", "0", "observed") in rows
    assert ("222", "units_sold", "0", "observed") in rows


def test_traffic_is_requested_on_the_listing_marketplace(tmp_path):
    database = _database(tmp_path)
    with sqlite3.connect(database) as conn:
        conn.execute("""
            CREATE TABLE ebayDiscoveredListings (
                shopId INTEGER, ebayId TEXT, marketplaceId TEXT, remoteState TEXT
            )
            """)
        conn.execute("INSERT INTO ebayDiscoveredListings VALUES (1, '333', 'EBAY_DE', 'active')")
    seen = []

    class Client:
        def get_json(self, path, params=None, marketplace_id=None):
            if path.endswith("traffic_report"):
                seen.append((marketplace_id, params["filter"]))
                return {"header": {"metrics": []}, "records": []}
            return {"orders": [], "total": 0}

    collect_shop_day(1, "2026-10-09", Client(), "EBAY_FR", updated=10, database=database)
    assert seen == [
        ("EBAY_DE", "marketplace_ids:{EBAY_DE},date_range:[20261009..20261009],listing_ids:{333}")
    ]


def test_traffic_follows_the_listings_of_each_shop(tmp_path):
    database = _database(tmp_path)
    with sqlite3.connect(database) as conn:
        conn.execute("""
            CREATE TABLE ebayDiscoveredListings (
                shopId INTEGER, ebayId TEXT, marketplaceId TEXT, remoteState TEXT
            )
            """)
        conn.executemany(
            "INSERT INTO ebayDiscoveredListings VALUES (?, ?, ?, 'active')",
            [
                (1, "100", "EBAY_DE"),
                (1, "200", "EBAY_FR"),
                (1, "300", "EBAY_US"),
                (1, "350", ""),
                (2, "400", "EBAY_GB"),
            ],
        )
    seen = []

    class Client:
        def get_json(self, path, params=None, marketplace_id=None):
            if path.endswith("traffic_report"):
                seen.append((marketplace_id, params["filter"]))
                return {"header": {"metrics": []}, "records": []}
            return {"orders": [], "total": 0}

    collect_shop_day(1, "2026-10-09", Client(), "EBAY_GB", updated=10, database=database)
    collect_shop_day(2, "2026-10-09", Client(), "EBAY_FR", updated=10, database=database)
    assert [market for market, _filt in seen] == ["EBAY_DE", "EBAY_FR", "EBAY_US", "EBAY_GB"]
    assert all("listing_ids:{350}" not in filt for _market, filt in seen)


def test_daily_collection_retries_then_stops_and_is_audited(tmp_path):
    database = _database(tmp_path)
    now = int(time.time())
    outcome = None
    for step, delay in enumerate(PERFORMANCE_RETRY_DELAYS_SECONDS, start=1):
        outcome = finish_performance_collection(
            1,
            "2026-10-09",
            "EBAY_FR",
            ["traffic EBAY_US: HTTP 500"],
            summary={"traffic": 0, "sales": 910},
            now=now,
            database=database,
        )
        assert outcome["status"] == "pending"
        assert outcome["attempt"] == step
        assert outcome["nextRetryAt"] == now + delay
        now = outcome["nextRetryAt"]
    exhausted = finish_performance_collection(
        1,
        "2026-10-09",
        "EBAY_FR",
        ["traffic EBAY_US: HTTP 500"],
        now=now,
        database=database,
    )
    assert exhausted["status"] == "exhausted"
    assert exhausted["nextRetryAt"] is None
    assert claim_due_performance_retry(now + 30 * 60, database) is None
    with sqlite3.connect(database) as conn:
        events = conn.execute("SELECT category, outcome, title FROM ebayActivityEvents ORDER BY id").fetchall()
    assert events[-1] == ("error", "error", "Relevé quotidien non récupéré")
    assert len(events) == len(PERFORMANCE_RETRY_DELAYS_SECONDS) + 1


def test_successful_retry_clears_the_schedule(tmp_path):
    database = _database(tmp_path)
    now = int(time.time())
    failed = finish_performance_collection(
        1, "2026-10-09", "EBAY_FR", ["traffic EBAY_DE: HTTP 429"], now=now, database=database
    )
    assert claim_due_performance_retry(now, database) is None
    claimed = claim_due_performance_retry(failed["nextRetryAt"], database)
    assert claimed["day"] == "2026-10-09"
    assert claim_due_performance_retry(failed["nextRetryAt"], database) is None
    done = finish_performance_collection(
        1,
        "2026-10-09",
        "EBAY_FR",
        [],
        summary={"traffic": 910, "sales": 910},
        now=failed["nextRetryAt"],
        database=database,
    )
    assert done["status"] == "succeeded"
    assert done["nextRetryAt"] is None
