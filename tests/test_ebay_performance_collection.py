import sqlite3
import time

import pytest

from projects.seller_workspace.services.ebay.discovered_listings import (
    DiscoveredListingObservation,
    upsert_discovered_listing,
)
from projects.seller_workspace.services.ebay.performance_collection import (
    PERFORMANCE_RETRY_DELAYS_SECONDS,
    claim_due_performance_retry,
    collect_ad_spend,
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
from projects.seller_workspace.services.ebay.listing_daily_metrics import upsert_daily_metric
from projects.seller_workspace.tests.sqlite_test_support import ensure_core_parent_tables


def _database(tmp_path):
    path = tmp_path / "performance.db"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE shops (id INTEGER PRIMARY KEY)")
        conn.execute("INSERT INTO shops VALUES (1)")
    return path


def test_performance_period_matches_the_180_day_score_window():
    from projects.seller_workspace.services.ebay.listing_daily_metrics import (
        DAILY_METRICS_RETENTION_DAYS,
    )
    from projects.seller_workspace.services.ebay.performance_collection import (
        PerformanceCollectionError,
        _period_bounds,
    )
    from projects.seller_workspace.services.ebay.performance_scoring import SCORE_WINDOW_DAYS

    assert DAILY_METRICS_RETENTION_DAYS == SCORE_WINDOW_DAYS == 180
    _first, _last, days = _period_bounds("2026-05-05", "2026-10-31")
    assert len(days) == 180
    with pytest.raises(PerformanceCollectionError, match="limited to 180 days"):
        _period_bounds("2026-05-04", "2026-10-31")


def test_current_remote_active_listing_wins_over_an_old_manual_end(tmp_path):
    from projects.seller_workspace.services.ebay.performance_collection import (
        _current_active_listing_ids,
    )

    database = _database(tmp_path)
    upsert_discovered_listing(
        _observation(ebay_id="111", remote_state="active"),
        observed_at=100,
        database=database,
    )
    upsert_discovered_listing(
        _observation(ebay_id="222", remote_state="active"),
        observed_at=100,
        database=database,
    )
    with sqlite3.connect(database) as conn:
        conn.execute(
            "CREATE TABLE ebayListingHistory "
            "(shopId INTEGER, ebayId TEXT, title TEXT, marketplaceId TEXT, "
            "state TEXT, occurredAt INTEGER)"
        )
        conn.executemany(
            "INSERT INTO ebayListingHistory VALUES (1, ?, '', 'EBAY_GB', 'manual_ended', 200)",
            (("111",), ("222",)),
        )
        conn.execute(
            "CREATE TABLE ebayListingStartTimes "
            "(shopId INTEGER, ebayId TEXT, startTime INTEGER, marketplaceId TEXT)"
        )
        conn.execute(
            "INSERT INTO ebayListingStartTimes VALUES (1, '111', 300, 'EBAY_GB')"
        )
        assert _current_active_listing_ids(conn, 1) == {"111"}


def test_h2_history_simulation_is_read_only_and_keeps_all_candidates_blocked(tmp_path):
    from projects.seller_workspace.services.ebay.listing_start_time import START_TIME_SCHEMA
    from projects.seller_workspace.services.ebay.performance_collection import (
        initialize_performance_collection,
        simulate_inferred_zero_candidates,
    )

    database = _database(tmp_path)
    upsert_discovered_listing(
        _observation(ebay_id="111", marketplace_id="EBAY_FR", currency="EUR"),
        observed_at=1,
        database=database,
    )
    initialize_performance_collection(database)
    with sqlite3.connect(database) as conn:
        conn.executescript(START_TIME_SCHEMA)
        conn.execute(
            """INSERT INTO ebayListingStartTimes
               (shopId, ebayId, marketplaceId, startTime, retrievedAt)
               VALUES (1, '111', 'EBAY_FR', '2026-10-01T00:00:00+02:00', 1)"""
        )
        conn.execute(
            """INSERT INTO ebayListingTrafficDays
               (shopId, marketplaceId, day, timeZone, periodStart, periodEnd, status, updated)
               VALUES (1, 'EBAY_FR', '2026-10-02', 'Europe/Paris', '', '', 'validated', 2)"""
        )
        _metric(conn, "111", "2026-10-02", "views", "0")
        _metric(conn, "111", "2026-10-02", "impressions", None, "missing")
        before_metrics = conn.execute(
            """SELECT ebayId, day, metric, value, quality, source, updated
               FROM ebayListingDailyMetricsVertical ORDER BY ebayId, day, metric"""
        ).fetchall()
        before_days = conn.execute(
            """SELECT marketplaceId, day, status, updated
               FROM ebayListingTrafficDays ORDER BY marketplaceId, day"""
        ).fetchall()

    report = simulate_inferred_zero_candidates(
        1, "2026-10-02", "2026-10-02", database=database
    )

    assert report["gate"] == "NO_GO"
    assert report["writeEligibleCells"] == 0
    assert report["structuralCandidateListings"] == 1
    assert report["structuralCandidateCells"] == 9
    assert report["examples"][0]["blockedBy"] == [
        "omission_semantics_unproven",
        "per_listing_omission_provenance_unavailable",
    ]
    with sqlite3.connect(database) as conn:
        assert conn.execute(
            """SELECT ebayId, day, metric, value, quality, source, updated
               FROM ebayListingDailyMetricsVertical ORDER BY ebayId, day, metric"""
        ).fetchall() == before_metrics
        assert conn.execute(
            """SELECT marketplaceId, day, status, updated
               FROM ebayListingTrafficDays ORDER BY marketplaceId, day"""
        ).fetchall() == before_days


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


def _metric(
    conn, ebay_id, day, metric, value, quality="observed", *,
    source="api", updated=1, shop_id=1,
):
    upsert_daily_metric(
        conn, shop_id, ebay_id, day, metric, value, quality, source, updated,
    )


def _metrics(conn, rows):
    for row in rows:
        _metric(conn, *row)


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
            "SELECT day, value, quality FROM ebayListingDailyMetricsVertical WHERE metric='sale_price'"
        ).fetchall()
    assert ("sale_price", "12.50") in changes
    assert ("title", "Lamp") in changes
    assert ("title", "Lamp v2") in changes
    assert ("aspects", '{"Brand": "Nike"}') in changes
    assert "image_url" not in {field for field, _value in changes}
    assert changes.count(("sale_price", "12.50")) == 1
    assert ("sale_price", "13.00") in changes
    assert prices[-1][1:] == ("13.00", "observed")


def test_score_window_price_reset_ignores_out_of_stock_sentinel(tmp_path):
    from datetime import date, datetime, timezone

    from projects.seller_workspace.services.ebay.performance_collection import (
        _latest_price_resets,
    )

    database = _database(tmp_path)
    moments = {
        "2026-10-01": "20.00",
        "2026-10-02": "9.99",
        "2026-10-03": "20.00",
        "2026-10-04": "30.00",
    }
    for day, price in moments.items():
        timestamp = int(datetime.fromisoformat(f"{day}T12:00:00+00:00").timestamp())
        upsert_discovered_listing(
            _observation(current_price=price), observed_at=timestamp, database=database
        )

    with sqlite3.connect(database) as conn:
        resets = _latest_price_resets(conn, 1, date(2026, 10, 4))

    assert resets == {"111": date(2026, 10, 4)}


def test_performance_page_keeps_a_real_zero_and_a_missing_value_apart(tmp_path):
    database = _database(tmp_path)
    upsert_discovered_listing(_observation(ebay_id="111", marketplace_id="EBAY_DE", currency="EUR"), observed_at=1, database=database)
    upsert_discovered_listing(_observation(ebay_id="222", marketplace_id="EBAY_FR", title="Table", currency="EUR"), observed_at=1, database=database)
    with sqlite3.connect(database) as conn:
        conn.execute("CREATE TABLE products (id INTEGER PRIMARY KEY, price TEXT, url TEXT)")
        conn.execute("INSERT INTO products VALUES (7, '5.00', 'https://www.vevor.de/p_1')")
        conn.execute("UPDATE ebayDiscoveredListings SET productId=7 WHERE ebayId='111'")
        _metric(conn, "111", "2026-10-09", "impressions", "0")
        _metric(conn, "222", "2026-10-09", "impressions", None, "missing")
    from projects.seller_workspace.services.ebay.performance_collection import list_shop_day_performance

    page = list_shop_day_performance(1, day="2026-10-09", database=database)
    by_id = {row["ebayId"]: row for row in page["rows"]}
    assert by_id["111"]["impressions"]["state"] == "observed"
    assert by_id["111"]["impressions"]["label"] == "0"
    assert by_id["111"]["impressions"]["quality"] == "unconfirmed"
    assert by_id["111"]["imageUrl"] == "https://example.invalid/a.jpg"
    assert by_id["111"]["supplierPrice"] == {"value": "5.00", "currency": "EUR"}
    assert by_id["111"]["ebayPrice"] == {"value": "12.50", "currency": "EUR"}
    assert by_id["222"]["impressions"]["label"] == "Manquant"
    assert by_id["222"]["views"]["label"] == "Manquant"
    assert page["day"] == "2026-10-09"
    assert page["aggregate"]["partial"] is True
    assert page["aggregate"]["impressions"] == "0"


def test_performance_hides_999_sentinel_and_keeps_last_commercial_prices(tmp_path):
    from projects.seller_workspace.services.ebay.performance_collection import (
        initialize_performance_collection,
        list_shop_day_performance,
    )

    database = _database(tmp_path)
    upsert_discovered_listing(
        _observation(
            ebay_id="999",
            marketplace_id="EBAY_DE",
            currency="EUR",
            current_price="59.90",
            product_id=7,
        ),
        observed_at=1,
        database=database,
    )
    upsert_discovered_listing(
        _observation(
            ebay_id="999",
            marketplace_id="EBAY_DE",
            currency="EUR",
            current_price="9.99",
            product_id=7,
        ),
        observed_at=2,
        database=database,
    )
    initialize_performance_collection(database)
    with sqlite3.connect(database) as conn:
        conn.execute("CREATE TABLE products (id INTEGER PRIMARY KEY, price TEXT, url TEXT)")
        conn.execute("INSERT INTO products VALUES (7, '0', 'https://www.vevor.de/p_1')")
        conn.executemany(
            """INSERT INTO supplierOfferChanges
               (productId, field, value, observedAt, source) VALUES (7, 'supplier_price', ?, ?, 'test')""",
            [("42.90", 10), ("0", 20)],
        )
        conn.execute(
            "UPDATE ebayDiscoveredListings SET availableQuantity=0 WHERE shopId=1 AND ebayId='999'"
        )
        _metric(conn, "999", "2026-10-09", "impressions", "1")

    page = list_shop_day_performance(1, day="2026-10-09", database=database)
    row = next(item for item in page["rows"] if item["ebayId"] == "999")
    assert row["ebayPrice"] == {"value": "59.90", "currency": "EUR"}
    assert row["ebayPriceUnavailable"] is True
    assert row["supplierPrice"] == {"value": "42.90", "currency": "EUR"}


def test_civil_day_stays_in_the_marketplace_zone_and_the_total_stays_partial(tmp_path):
    from datetime import datetime
    from zoneinfo import ZoneInfo

    database = _database(tmp_path)
    upsert_discovered_listing(_observation(ebay_id="10", marketplace_id="EBAY_US"), observed_at=1, database=database)
    upsert_discovered_listing(_observation(ebay_id="20", marketplace_id="EBAY_FR", title="Table"), observed_at=1, database=database)
    upsert_discovered_listing(_observation(ebay_id="30", marketplace_id="EBAY_DE", title="Tisch"), observed_at=1, database=database)
    with sqlite3.connect(database) as conn:
        _metric(conn, "20", "2026-10-09", "impressions", "4")
    from projects.seller_workspace.services.ebay.performance_collection import (
        initialize_performance_collection,
        list_shop_day_performance,
    )

    initialize_performance_collection(database)
    with sqlite3.connect(database) as conn:
        conn.execute(
            """INSERT INTO ebayListingTrafficDays (
                   shopId, marketplaceId, day, timeZone, periodStart, periodEnd, status, updated
               ) VALUES (1, 'EBAY_FR', '2026-10-11', 'Europe/Paris', '', '', 'validated', 1)"""
        )
    moment = datetime(2026, 10, 11, 23, 30, tzinfo=ZoneInfo("America/Los_Angeles"))
    page = list_shop_day_performance(1, day="2026-10-11", database=database, now=moment)
    assert page["day"] == "2026-10-11"
    by_market = {card["marketplaceId"]: card for card in page["summary"]}
    assert "EBAY_GB" not in by_market
    assert by_market["EBAY_US"]["timeZone"] == "America/Los_Angeles"
    assert by_market["EBAY_US"]["status"] == "pending"
    assert by_market["EBAY_FR"]["timeZone"] == "Europe/Paris"
    assert by_market["EBAY_FR"]["status"] == "ready"
    assert by_market["EBAY_DE"]["status"] == "pending"
    assert page["aggregate"]["partial"] is True
    assert page["aggregate"]["impressions"] is None
    french = list_shop_day_performance(
        1, day="2026-10-11", marketplace_id="EBAY_FR", database=database, now=moment,
    )
    assert [row["marketplaceId"] for row in french["rows"]] == ["EBAY_FR"]
    assert french["rows"][0]["impressions"]["label"] == "Manquant"
    assert french["rows"][0]["views"]["label"] == "Manquant"
    assert french["rows"][0]["unitsSold"]["label"] == "Manquant"
    assert french["rows"][0]["clickRate"]["label"] == "Manquant"
    assert french["rows"][0]["conversionRate"]["label"] == "Manquant"
    american = list_shop_day_performance(
        1, day="2026-10-11", marketplace_id="EBAY_US", database=database, now=moment,
    )
    assert american["rows"][0]["impressions"]["label"] == "En attente"
    assert american["rows"][0]["unitsSold"]["label"] == "Manquant"
    assert american["rows"][0]["clickRate"]["label"] == "En attente"


def test_listing_month_lists_every_day_and_sums_only_observed_values(tmp_path):
    database = _database(tmp_path)
    with sqlite3.connect(database) as conn:
        conn.execute("CREATE TABLE products (id INTEGER PRIMARY KEY, title TEXT, reference TEXT)")
        conn.execute("INSERT INTO products VALUES (7, 'Pompe', 'PVU7')")
    upsert_discovered_listing(
        _observation(ebay_id="111", marketplace_id="EBAY_DE", title="Pompe DE", product_id=7),
        observed_at=1, database=database,
    )
    upsert_discovered_listing(
        _observation(ebay_id="222", marketplace_id="EBAY_FR", title="Pompe FR", product_id=7),
        observed_at=1, database=database,
    )
    with sqlite3.connect(database) as conn:
        _metric(conn, "111", "2026-10-01", "impressions", "0")
        _metric(conn, "111", "2026-10-01", "views", "3")
        _metric(conn, "111", "2026-10-01", "units_sold", "0")
        _metric(conn, "111", "2026-10-01", "sales_amount", "0")
        _metric(conn, "111", "2026-10-01", "sale_price", "12.50")
        _metric(conn, "111", "2026-10-04", "impressions", "10")
        _metric(conn, "222", "2026-10-01", "impressions", "99")
        conn.execute(
            """CREATE TABLE ebayActivityEvents (
               id INTEGER PRIMARY KEY, shopId INTEGER, subjectType TEXT, subjectId TEXT,
               source TEXT, title TEXT, action TEXT)"""
        )
        conn.execute(
            """INSERT INTO ebayActivityEvents VALUES
               (4, 1, 'shop_day', '2026-10-03', 'listing_performance', 'Relevé à reprendre', 'daily_collection')"""
        )
    from projects.seller_workspace.services.ebay.performance_collection import listing_month_performance

    page = listing_month_performance(1, "111", "2026-10", today="2026-10-09", database=database)
    assert page["dayCount"] == 31
    assert page["scope"] == "listing"
    assert [item["ebayId"] for item in page["listings"]] == ["111", "222"]
    assert page["listing"]["productTitle"] == "Pompe"
    assert page["listing"]["listedAt"] is None
    assert page["listing"]["listedOn"] is None
    assert page["bounds"]["endDay"] is None
    assert page["bounds"]["publicationDay"] is None
    by_day = {row["day"]: row for row in page["rows"]}
    assert by_day["2026-10-01"]["impressions"]["label"] == "0"
    assert by_day["2026-10-01"]["impressions"]["quality"] == "unconfirmed"
    assert by_day["2026-10-01"]["statusLabel"] == "Partiel"
    assert by_day["2026-10-01"]["salePrice"]["label"] == "12.50"
    assert by_day["2026-10-03"]["impressions"]["state"] == "missing"
    assert by_day["2026-10-03"]["impressions"]["label"] == "Manquant"
    assert by_day["2026-10-03"]["statusLabel"] == "Manquant"
    assert by_day["2026-10-03"]["shopEvents"][0]["scope"] == "shop_day"
    assert by_day["2026-10-10"]["statusLabel"] == "À venir"
    assert by_day["2026-10-10"]["impressions"]["label"] == "—"
    assert page["totals"]["impressions"] == "0"
    assert by_day["2026-10-04"]["impressions"]["label"] == "10"
    assert page["partial"] is True
    assert "partiel" in page["coverage"]
    period = listing_month_performance(
        1, "111", "2026-09", end_month="2026-10", through_day="2026-10-09",
        today="2026-10-09", database=database,
    )
    assert period["period"] == {"startDay": "2026-09-01", "endDay": "2026-10-09"}
    assert period["dayCount"] == 39
    assert period["totals"]["impressions"] == "0"
    assert period["performanceAdvice"]["ruleVersion"] == "performance-advisor-v1"
    assert period["performanceAdviceMetrics"]["impressions"]["state"] == "observed"
    other = listing_month_performance(1, "222", "2026-10", today="2026-10-09", database=database)
    assert other["rows"][0]["impressions"]["label"] == "99"
    assert listing_month_performance(2, "111", "2026-10", today="2026-10-09", database=database) is None


def test_days_before_creation_are_not_missing_and_a_real_reading_stays(tmp_path):
    from projects.seller_workspace.services.ebay.performance_collection import (
        initialize_performance_collection,
        listing_month_performance,
    )

    database = _database(tmp_path)
    upsert_discovered_listing(
        _observation(ebay_id="920024027108", marketplace_id="EBAY_FR", currency="EUR", title="Balayeuse"),
        observed_at=1_791_562_846,
        database=database,
    )
    initialize_performance_collection(database)
    with sqlite3.connect(database) as conn:
        from projects.seller_workspace.services.ebay.listing_start_time import START_TIME_SCHEMA
        conn.executescript(START_TIME_SCHEMA)
        conn.execute(
            """INSERT INTO ebayListingStartTimes
               (shopId, ebayId, marketplaceId, startTime, retrievedAt)
               VALUES (1, '920024027108', 'EBAY_FR', '2026-10-09T00:00:00+02:00', 1)"""
        )
        conn.execute(
            "UPDATE ebayDiscoveredListings SET created=1791562846 WHERE ebayId='920024027108'"
        )
        _metrics(conn, [
            ("920024027108", "2026-10-08", "impressions", None, "missing"),
            ("920024027108", "2026-10-08", "sales_amount", "0.00"),
            ("920024027108", "2026-10-08", "units_sold", "0"),
            ("920024027108", "2026-10-07", "impressions", "4"),
            ("920024027108", "2026-10-09", "impressions", "33"),
            ("920024027108", "2026-10-09", "sales_amount", "0.00"),
        ])
        conn.execute(
            """INSERT INTO ebayListingPerformanceRetries
               (shopId, day, marketplaceId, attemptIndex, status, lastError, updated)
               VALUES (1, '2026-10-08', 'EBAY_FR', 1, 'pending', 'traffic incomplete', 1)"""
        )
        before = conn.execute(
            "SELECT day, metric, value, quality FROM ebayListingDailyMetricsVertical ORDER BY day, metric"
        ).fetchall()
    page = listing_month_performance(1, "920024027108", "2026-10", today="2026-10-11", database=database)
    by_day = {row["day"]: row for row in page["rows"]}
    assert page["bounds"]["publicationDay"] == "2026-10-09"
    assert by_day["2026-10-08"]["impressions"]["label"] == "Pas encore créée"
    assert by_day["2026-10-08"]["salesAmount"]["label"] == "Pas encore créée"
    assert by_day["2026-10-08"]["unitsSold"]["label"] == "Pas encore créée"
    assert by_day["2026-10-08"]["statusLabel"] == "Pas encore créée"
    assert by_day["2026-10-07"]["impressions"]["label"] == "4"
    assert by_day["2026-10-09"]["impressions"]["label"] == "33"
    assert by_day["2026-10-09"]["salesAmount"]["label"] == "0.00"
    assert page["coverageByMetric"]["impressions"]["elapsed"] == 4
    assert page["totals"]["sales_amount"] == "0"
    with sqlite3.connect(database) as conn:
        after = conn.execute(
            "SELECT day, metric, value, quality FROM ebayListingDailyMetricsVertical ORDER BY day, metric"
        ).fetchall()
    assert after == before


def test_listing_month_marks_a_real_repeat_and_leaves_a_gap_missing(tmp_path):
    database = _database(tmp_path)
    from datetime import datetime

    def moment(day):
        return int(datetime.fromisoformat(f"{day}T12:00:00+00:00").timestamp())

    upsert_discovered_listing(
        _observation(ebay_id="111", title="Pompe", current_price="79.90", product_id=7),
        observed_at=moment("2026-09-30"),
        database=database,
    )
    with sqlite3.connect(database) as conn:
        conn.execute(
            """INSERT INTO ebayListingFieldChanges
               (shopId, ebayId, field, value, observedAt, source)
               VALUES (1, '111', 'title', 'Pompe', ?, 'local_snapshot')""",
            (moment("2026-10-01"),),
        )
        conn.execute(
            """INSERT INTO ebayListingFieldChanges
               (shopId, ebayId, field, value, observedAt, source)
               VALUES (1, '111', 'title', 'Pompe hydraulique', ?, 'local_snapshot')""",
            (moment("2026-10-03"),),
        )
        _metric(conn, "111", "2026-10-01", "sale_price", "79.90", source="local_snapshot", updated=moment("2026-10-01"))
        _metric(conn, "111", "2026-10-03", "sale_price", "74.90", source="local_snapshot", updated=moment("2026-10-03"))
        _metric(conn, "111", "2026-10-01", "ad_rate", "2", source="platform_fallback", updated=moment("2026-10-01"))
        _metric(conn, "111", "2026-10-01", "views", "8", updated=moment("2026-10-01"))
        _metric(conn, "111", "2026-10-01", "units_sold", "2", updated=moment("2026-10-01"))
        _metric(conn, "111", "2026-10-02", "views", "0", updated=moment("2026-10-02"))
        _metric(conn, "111", "2026-10-02", "units_sold", "0", updated=moment("2026-10-02"))
        conn.execute(
            """INSERT INTO supplierOfferChanges (productId, field, value, observedAt, source)
               VALUES (7, 'supplier_price', '40.00', ?, 'local_snapshot')""",
            (moment("2026-10-03"),),
        )
        conn.execute(
            """CREATE TABLE trackings (
               productId INTEGER, available INTEGER, created INTEGER, updated INTEGER)"""
        )
        conn.execute(
            "INSERT INTO trackings VALUES (7, 1, ?, ?)",
            (moment("2026-10-01"), moment("2026-10-02")),
        )
    from projects.seller_workspace.services.ebay.performance_collection import listing_month_performance

    page = listing_month_performance(1, "111", "2026-10", today="2026-10-03", database=database)
    by_day = {row["day"]: row for row in page["rows"]}
    assert by_day["2026-10-01"]["title"]["change"] == "Inchangé"
    assert by_day["2026-10-01"]["title"]["label"] == "Pompe"
    assert by_day["2026-10-02"]["title"]["change"] == "Manquant"
    assert by_day["2026-10-02"]["title"]["label"] == "—"
    assert by_day["2026-10-03"]["title"]["change"] == "Modifié"
    assert by_day["2026-10-03"]["title"]["previous"] == "Pompe"
    assert by_day["2026-10-01"]["salePrice"]["change"] == "Inchangé"
    assert by_day["2026-10-02"]["salePrice"]["label"] == "79.90"
    assert by_day["2026-10-02"]["salePrice"]["carried"] is True
    assert by_day["2026-10-02"]["salePrice"]["basis"] == "extended"
    assert by_day["2026-10-02"]["salePrice"]["originDay"] == "2026-10-01"
    assert by_day["2026-10-01"]["salePrice"]["label"] == "79.90"
    assert by_day["2026-10-03"]["salePrice"]["change"] == "Modifié"
    assert by_day["2026-10-03"]["salePrice"]["direction"] == "down"
    assert by_day["2026-10-01"]["adRate"]["kind"] == "configured"
    assert by_day["2026-10-01"]["adRate"]["label"] == "2.0"
    assert by_day["2026-10-02"]["adRate"]["change"] == "Manquant"
    assert by_day["2026-10-01"]["adSpend"]["state"] == "not_collected"
    assert by_day["2026-10-02"]["adSpend"]["label"] == "Non collecté"
    assert by_day["2026-10-03"]["adSpend"]["state"] == "not_collected"
    assert by_day["2026-10-01"]["weekday"] == {"label": "J", "weekend": False, "holiday": ""}
    assert by_day["2026-10-03"]["weekday"]["label"] == "S"
    assert by_day["2026-10-03"]["weekday"]["weekend"] is True
    assert page["listing"]["timeZone"] == "Europe/London"
    assert page["listing"]["dayConvention"] == "unconfirmed"
    assert by_day["2026-10-01"]["sellingFee"]["label"] == "Non collecté"
    assert by_day["2026-10-02"]["sellingFee"]["state"] == "not_collected"
    assert by_day["2026-10-03"]["sellingFee"]["state"] == "not_collected"
    assert by_day["2026-10-01"]["conversion"]["label"] == "Non comparable"
    assert by_day["2026-10-02"]["conversion"]["label"] == "Non applicable"
    assert by_day["2026-10-01"]["availability"]["change"] == "Première observation"
    assert by_day["2026-10-02"]["availability"]["change"] == "Inchangé"
    assert by_day["2026-10-03"]["availability"]["change"] == "Historique reconstitué"
    assert by_day["2026-10-03"]["availability"]["carried"] is True
    assert by_day["2026-10-02"]["supplierPrice"]["label"] == "—"
    assert by_day["2026-10-03"]["supplierPrice"]["change"] == "Première observation"
    assert page["coverageByMetric"]["title"]["observed"] == 2
    assert page["coverageByMetric"]["title"]["elapsed"] == 3
    assert page["coverageByMetric"]["ad_spend"]["observed"] == 0
    assert page["coverageByMetric"]["selling_fee"]["observed"] == 0
    assert page["limits"]["netMargin"] == "indisponible"
    assert {item["day"] for item in page["changes"] if item["field"] == "title"} == {"2026-10-03"}
    assert "2026-10-02" not in {item["day"] for item in page["changes"]}


def test_listing_month_uses_offer_changes_for_price_and_trackings_for_availability(tmp_path):
    database = _database(tmp_path)
    from datetime import datetime

    def moment(day):
        return int(datetime.fromisoformat(f"{day}T12:00:00+00:00").timestamp())

    upsert_discovered_listing(
        _observation(ebay_id="111", product_id=7),
        observed_at=moment("2026-09-30"),
        database=database,
    )
    with sqlite3.connect(database) as conn:
        conn.execute(
            """INSERT INTO supplierOfferChanges
               (productId, field, value, observedAt, source)
               VALUES (7, 'supplier_price', '43.9', ?, 'supplier_monitor')""",
            (moment("2026-10-01"),),
        )
        conn.execute(
            "CREATE TABLE trackings (productId INTEGER, available INTEGER, created INTEGER)"
        )
        conn.execute(
            "INSERT INTO trackings VALUES (7, 1, ?)",
            (moment("2026-10-01"),),
        )
        conn.execute(
            "INSERT INTO trackings VALUES (7, 0, ?)",
            (moment("2026-10-03"),),
        )
    from projects.seller_workspace.services.ebay.performance_collection import listing_month_performance

    page = listing_month_performance(1, "111", "2026-10", today="2026-10-04", database=database)
    by_day = {row["day"]: row for row in page["rows"]}
    assert by_day["2026-10-01"]["supplierPrice"]["label"] == "43.9"
    assert by_day["2026-10-01"]["supplierPrice"]["source"] == "supplier_monitor"
    assert by_day["2026-10-01"]["availability"]["label"] == "Disponible"
    assert by_day["2026-10-01"]["availability"]["source"] == "trackings"
    assert by_day["2026-10-02"]["supplierPrice"]["label"] == "43.9"
    assert by_day["2026-10-02"]["supplierPrice"]["carried"] is True
    assert by_day["2026-10-02"]["availability"]["label"] == "Disponible"
    assert by_day["2026-10-03"]["availability"]["label"] == "Indisponible"
    assert by_day["2026-10-04"]["supplierPrice"]["carried"] is True
    assert by_day["2026-10-04"]["availability"]["label"] == "Indisponible"


def test_listing_month_uses_an_audited_price_change_without_filling_the_next_day(tmp_path):
    database = _database(tmp_path)
    from datetime import datetime

    def moment(day):
        return int(datetime.fromisoformat(f"{day}T12:00:00+00:00").timestamp())

    upsert_discovered_listing(
        _observation(ebay_id="111", current_price="79.90"),
        observed_at=moment("2026-09-30"),
        database=database,
    )
    with sqlite3.connect(database) as conn:
        conn.execute(
            """CREATE TABLE ebayActivityEvents (
               id INTEGER PRIMARY KEY, shopId INTEGER, category TEXT, action TEXT,
               title TEXT, subjectType TEXT, subjectId TEXT, source TEXT,
               beforeJson TEXT, afterJson TEXT, created INTEGER)"""
        )
        conn.execute(
            """INSERT INTO ebayActivityEvents VALUES
               (1, 1, 'price', 'price_updated', 'Price updated', 'ebay_listing', '111',
                'automatic_sync', '{"price": "79.90"}', '{"price": "74.90"}', ?)""",
            (moment("2026-10-02"),),
        )
        conn.execute("CREATE TABLE ebayPendingReviewOffers (listingId TEXT, publishedAt INTEGER)")
        conn.execute(
            "INSERT INTO ebayPendingReviewOffers VALUES ('111', ?)",
            (moment("2026-09-15"),),
        )
        conn.execute(
            """INSERT INTO ebayActivityEvents VALUES
               (2, 1, 'stock', 'stock_updated', 'Stock updated', 'ebay_listing', '111',
                'automatic_sync', '{"quantity": 2}', '{"quantity": 0}', ?)""",
            (moment("2026-10-01"),),
        )
        conn.execute(
            """INSERT INTO ebayActivityEvents VALUES
               (3, 1, 'stock', 'stock_strategy_updated', 'Stock strategy updated', 'ebay_listing', '111',
                'web_listings', '{"quantity": 0, "price": "70.00"}', '{"quantity": 1, "price": "70.00"}', ?)""",
            (moment("2026-10-03"),),
        )
    from projects.seller_workspace.services.ebay.performance_collection import listing_month_performance

    page = listing_month_performance(1, "111", "2026-10", today="2026-10-03", database=database)
    by_day = {row["day"]: row for row in page["rows"]}
    assert by_day["2026-10-01"]["salePrice"]["label"] == "79.90"
    assert by_day["2026-10-01"]["salePrice"]["carried"] is True
    assert by_day["2026-10-02"]["salePrice"]["label"] == "74.90"
    assert by_day["2026-10-02"]["salePrice"]["change"] == "Modifié"
    assert by_day["2026-10-02"]["salePrice"]["source"] == "automatic_sync"
    assert by_day["2026-10-03"]["salePrice"]["label"] == "70.00"
    assert by_day["2026-10-03"]["salePrice"]["change"] == "Modifié"
    assert by_day["2026-10-01"]["stock"]["label"] == "0"
    assert by_day["2026-10-01"]["stock"]["change"] == "Première observation"
    assert by_day["2026-10-02"]["stock"]["label"] == "0"
    assert by_day["2026-10-02"]["stock"]["carried"] is True
    assert by_day["2026-10-03"]["stock"]["label"] == "1"
    assert by_day["2026-10-03"]["stock"]["change"] == "Modifié"
    assert page["listing"]["listedAt"] is None


def test_listing_month_covers_28_29_and_30_day_months(tmp_path):
    database = _database(tmp_path)
    upsert_discovered_listing(_observation(ebay_id="111"), observed_at=1, database=database)
    from projects.seller_workspace.services.ebay.performance_collection import listing_month_performance

    assert listing_month_performance(1, "111", "2026-02", today="2026-02-01", database=database)["dayCount"] == 28
    assert listing_month_performance(1, "111", "2024-02", today="2024-02-01", database=database)["dayCount"] == 29
    april = listing_month_performance(1, "111", "2026-04", today="2026-04-30", database=database)
    assert april["dayCount"] == 30
    assert april["elapsedDays"] == 30
    assert april["observedDays"] == 0
    assert april["partial"] is True
    assert april["totals"]["impressions"] == "0"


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
        rows = conn.execute("SELECT metric, value, quality FROM ebayListingDailyMetricsVertical ORDER BY metric").fetchall()
    assert dict((metric, (value, quality)) for metric, value, quality in rows) == {
        "impressions": ("4", "observed"),
        "impressions_search": (None, "missing"),
        "impressions_store": (None, "missing"),
        "total_impressions": (None, "missing"),
        "views": (None, "missing"),
        "views_direct": (None, "missing"),
        "views_off_ebay": (None, "missing"),
        "views_other_ebay": (None, "missing"),
        "views_search": (None, "missing"),
        "views_store": (None, "missing"),
    }


def test_traffic_source_metrics_are_parsed_without_deriving_missing_values():
    payload = {
        "header": {"metrics": [
            {"key": "LISTING_IMPRESSION_SEARCH_RESULTS_PAGE"},
            {"key": "LISTING_IMPRESSION_STORE"},
            {"key": "LISTING_VIEWS_SOURCE_SEARCH_RESULTS_PAGE"},
            {"key": "LISTING_VIEWS_SOURCE_STORE"},
            {"key": "LISTING_VIEWS_SOURCE_OFF_EBAY"},
        ]},
        "records": [{
            "dimensionValues": [{"value": "111"}],
            "metricValues": [
                {"value": "20", "applicable": True},
                {"value": "2", "applicable": True},
                {"value": "4", "applicable": True},
                {"value": "1", "applicable": True},
                {"applicable": False},
            ],
        }],
    }
    row = parse_traffic_report(payload)[0]
    assert row["impressions_search"] == ("observed", "20")
    assert row["impressions_store"] == ("observed", "2")
    assert row["views_search"] == ("observed", "4")
    assert row["views_store"] == ("observed", "1")
    assert row["views_off_ebay"] == ("missing", None)


def test_traffic_batch_evidence_distinguishes_omission_from_structural_failure():
    from projects.seller_workspace.services.ebay.performance_collection import (
        TRAFFIC_METRICS,
        traffic_report_batch_evidence,
    )

    payload = {
        "startDate": "2026-10-08T22:00:00.000Z",
        "endDate": "2026-10-09T21:59:59.000Z",
        "lastUpdatedDate": "2026-10-09T22:00:00.000Z",
        "header": {"metrics": [{"key": key} for key in TRAFFIC_METRICS]},
        "records": [{
            "dimensionValues": [{"value": "111"}],
            "metricValues": [
                {"value": "0", "applicable": True} for _key in TRAFFIC_METRICS
            ],
        }],
    }
    evidence = traffic_report_batch_evidence(
        payload, "EBAY_DE", "2026-10-09", ["111", "222"]
    )

    assert evidence["accepted"] is True
    assert evidence["reason"] == "complete_report_omission"
    assert evidence["absent"] == ["222"]
    assert evidence["inferenceEligible"] is True
    duplicate = {**payload, "records": payload["records"] * 2}
    rejected = traffic_report_batch_evidence(
        duplicate, "EBAY_DE", "2026-10-09", ["111"]
    )
    assert rejected["accepted"] is False
    assert rejected["reason"] == "duplicate_listing"
    assert rejected["duplicates"] == ["111"]


def test_traffic_batch_evidence_keeps_partial_fields_unknown_without_rejecting_observations():
    from projects.seller_workspace.services.ebay.performance_collection import (
        traffic_report_batch_evidence,
    )

    payload = {
        "startDate": "2026-10-08T22:00:00.000Z",
        "endDate": "2026-10-09T21:59:59.000Z",
        "lastUpdatedDate": "2026-10-09T22:00:00.000Z",
        "header": {"metrics": [
            {"key": "LISTING_IMPRESSION_TOTAL"},
            {"key": "LISTING_VIEWS_TOTAL"},
        ]},
        "records": [{
            "dimensionValues": [{"value": "111"}],
            "metricValues": [{"value": "4", "applicable": True}],
        }],
    }
    evidence = traffic_report_batch_evidence(
        payload, "EBAY_DE", "2026-10-09", ["111"]
    )

    assert evidence["accepted"] is True
    assert evidence["reason"] == "partial_metrics"
    assert evidence["partialFields"] == 1
    assert evidence["missingMetrics"]
    assert evidence["rows"][0]["views"] == ("missing", None)
    assert evidence["inferenceEligible"] is False


def test_daily_rates_use_only_observed_values_and_a_closed_zero_stays_zero(tmp_path):
    from datetime import datetime, timezone

    database = _database(tmp_path)
    upsert_discovered_listing(_observation(ebay_id="111", marketplace_id="EBAY_DE"), observed_at=1, database=database)
    upsert_discovered_listing(_observation(ebay_id="222", marketplace_id="EBAY_DE", title="Autre"), observed_at=1, database=database)
    with sqlite3.connect(database) as conn:
        _metrics(conn, [
            ("111", "2026-10-10", "impressions", "100"),
            ("111", "2026-10-10", "views", "4"),
            ("111", "2026-10-10", "units_sold", "1"),
            ("222", "2026-10-10", "impressions", "10"),
            ("222", "2026-10-10", "views", "0"),
            ("222", "2026-10-10", "units_sold", "0"),
        ])
    from projects.seller_workspace.services.ebay.performance_collection import list_shop_day_performance

    page = list_shop_day_performance(
        1, day="2026-10-10", marketplace_id="EBAY_DE", database=database,
        now=datetime(2026, 10, 11, 6, 20, tzinfo=timezone.utc),
    )
    by_id = {row["ebayId"]: row for row in page["rows"]}
    assert by_id["111"]["clickRate"] == {"state": "observed", "label": "4 %"}
    assert by_id["111"]["conversionRate"]["state"] == "not_comparable"
    assert by_id["111"]["conversionRate"]["label"] == "Non comparable"
    assert by_id["222"]["unitsSold"]["state"] == "observed"
    assert by_id["222"]["unitsSold"]["label"] == "0"
    assert by_id["222"]["clickRate"] == {"state": "observed", "label": "0 %"}
    assert by_id["222"]["conversionRate"] == {"state": "not_applicable", "label": "Non applicable"}
    waiting = list_shop_day_performance(
        1, day="2026-10-11", marketplace_id="EBAY_DE", database=database,
        now=datetime(2026, 10, 11, 5, 30, tzinfo=timezone.utc),
    )
    assert waiting["rows"][0]["unitsSold"]["label"] == "En attente"
    assert waiting["rows"][0]["conversionRate"]["label"] == "En attente"


def test_cancelled_order_is_kept_and_does_not_count_as_a_sale(tmp_path):
    database = _database(tmp_path)
    order = {
        "orderId": "09-00001-00001",
        "creationDate": "2026-10-09T21:30:00.000Z",
        "orderPaymentStatus": "PAID",
        "orderFulfillmentStatus": "NOT_STARTED",
        "cancelStatus": {"cancelState": "NONE_REQUESTED"},
        "lineItems": [{
            "lineItemId": "L1",
            "legacyItemId": "111",
            "listingMarketplaceId": "EBAY_DE",
            "quantity": 1,
            "lineItemCost": {"value": "87.58", "currency": "EUR"},
        }],
    }
    store_orders(1, "2026-10-09", [order], updated=10, database=database)
    order["cancelStatus"] = {"cancelState": "CANCELED"}
    store_orders(1, "2026-10-09", [order], listing_ids=["111"], updated=11, database=database)
    with sqlite3.connect(database) as conn:
        line = conn.execute(
            "SELECT creationDate, marketplaceId, cancelState, effectiveQuantity, syncedAt FROM ebayOrderLines"
        ).fetchone()
        units = conn.execute(
            "SELECT value, quality FROM ebayListingDailyMetricsVertical WHERE metric='units_sold'"
        ).fetchone()
        net = conn.execute(
            "SELECT value, quality FROM ebayListingDailyMetricsVertical WHERE metric='units_net'"
        ).fetchone()
        fee = conn.execute(
            "SELECT value, quality FROM ebayListingDailyMetricsVertical WHERE metric='selling_fee'"
        ).fetchone()
    assert line[:3] == ("2026-10-09T21:30:00.000Z", "EBAY_DE", "CANCELED")
    assert str(line[3]) == "0"
    assert line[4] == 11
    assert units == ("1", "observed")
    assert net == ("0", "observed")
    assert fee == (None, "missing")


def _sale(
    order_id, day, ebay_id, amount, *,
    quantity=1, payment="PAID", fulfillment="FULFILLED", cancel="NONE_REQUESTED",
    refunds=None, currency="EUR", line_id="L1", marketplace_fee=None,
):
    item = {
        "lineItemId": line_id,
        "legacyItemId": ebay_id,
        "quantity": quantity,
        "lineItemCost": {"value": amount, "currency": currency},
    }
    if refunds is not None:
        item["refunds"] = refunds
    order = {
        "orderId": order_id,
        "creationDate": f"{day}T21:30:00.000Z",
        "orderPaymentStatus": payment,
        "orderFulfillmentStatus": fulfillment,
        "cancelStatus": {"cancelState": cancel},
        "lineItems": [item],
    }
    if marketplace_fee is not None:
        order["totalMarketplaceFee"] = {"value": marketplace_fee, "currency": currency}
    return order


def test_coupon_keeps_gross_and_stores_discounted_net_once(tmp_path):
    database = _database(tmp_path)
    sale = _sale("coupon-order", "2026-11-04", "111", "100.00", currency="GBP")
    sale["lineItems"][0].update({
        "discountedLineItemCost": {"value": "95.00", "currency": "GBP"},
        "appliedPromotions": [{
            "promotionId": "coupon-5",
            "description": "5% off with coupon",
            "discountAmount": {"value": "5.00", "currency": "GBP"},
        }],
    })

    store_orders(11, "2026-11-04", [sale], updated=1, database=database)
    store_orders(11, "2026-11-04", [sale], updated=2, database=database)

    with sqlite3.connect(database) as conn:
        line = conn.execute(
            "SELECT amount, discountAmount, promotionCount, effectiveAmount FROM ebayOrderLines"
        ).fetchone()
        metrics = dict(conn.execute(
            "SELECT metric, value FROM ebayListingDailyMetricsVertical"
        ).fetchall())
    assert line == ("100.00", "5.00", 1, "95.00")
    assert metrics["sales_amount"] == "100.00"
    assert metrics["sales_net"] == "95.00"


def test_late_refund_keeps_the_sale_on_its_original_day(tmp_path):
    database = _database(tmp_path)
    sale = _sale("09-00001-00001", "2026-10-09", "111", "87.58")
    store_orders(1, "2026-10-09", [sale], updated=9, database=database)
    sale["orderPaymentStatus"] = "FULLY_REFUNDED"
    sale["lineItems"][0]["refunds"] = [{
        "refundId": "R-29",
        "refundDate": "2026-10-29T08:15:00.000Z",
        "amount": {"value": "87.58", "currency": "EUR"},
    }]
    store_orders(1, "2026-10-09", [sale], updated=29, database=database)
    with sqlite3.connect(database) as conn:
        metrics = dict(conn.execute(
            "SELECT metric, value FROM ebayListingDailyMetricsVertical WHERE day='2026-10-09'"
        ).fetchall())
        later = conn.execute("SELECT COUNT(*) FROM ebayListingDailyMetricsVertical WHERE day='2026-10-29'").fetchone()[0]
        lines = conn.execute("SELECT COUNT(*) FROM ebayOrderLines").fetchone()[0]
        refund = conn.execute("SELECT refundId, refundDate, amount FROM ebayOrderRefunds").fetchone()
    assert metrics["units_sold"] == "1"
    assert metrics["sales_amount"] == "87.58"
    assert metrics["units_net"] == "1"
    assert metrics["sales_net"] == "0.00"
    assert metrics["refund_amount"] == "87.58"
    assert later == 0
    assert lines == 1
    assert refund == ("R-29", "2026-10-29T08:15:00.000Z", "87.58")


def test_partial_then_complementary_refund_is_not_counted_twice(tmp_path):
    database = _database(tmp_path)
    first = [{"refundId": "R1", "refundDate": "2026-10-12T10:00:00.000Z", "amount": {"value": "20.00", "currency": "EUR"}}]
    second = [
        *first,
        {"refundId": "R1", "refundDate": "2026-10-12T10:00:00.000Z", "amount": {"value": "20.00", "currency": "EUR"}},
        {"refundId": "R2", "refundDate": "2026-10-20T10:00:00.000Z", "amount": {"value": "10.00", "currency": "EUR"}},
    ]
    store_orders(1, "2026-10-09", [_sale("09-00001-00001", "2026-10-09", "111", "87.58", refunds=first)], updated=12, database=database)
    store_orders(1, "2026-10-09", [_sale("09-00001-00001", "2026-10-09", "111", "87.58", refunds=second)], updated=20, database=database)
    store_orders(1, "2026-10-09", [_sale("09-00001-00001", "2026-10-09", "111", "87.58", refunds=second)], updated=21, database=database)
    with sqlite3.connect(database) as conn:
        line = conn.execute(
            "SELECT quantity, amount, effectiveQuantity, effectiveAmount, refundAmount FROM ebayOrderLines"
        ).fetchone()
        events = conn.execute("SELECT refundId, amount FROM ebayOrderRefunds ORDER BY refundId").fetchall()
        count = conn.execute("SELECT COUNT(*) FROM ebayOrderLines").fetchone()[0]
        metrics = dict(conn.execute("SELECT metric, value FROM ebayListingDailyMetricsVertical").fetchall())
    assert count == 1
    assert (str(line[0]), line[1], str(line[2]), line[3], line[4]) == ("1", "87.58", "1", "57.58", "30.00")
    assert events == [("R1", "20.00"), ("R2", "10.00")]
    assert metrics["units_sold"] == "1"
    assert metrics["sales_amount"] == "87.58"
    assert metrics["units_net"] == "1"
    assert metrics["sales_net"] == "57.58"
    assert metrics["refund_amount"] == "30.00"


def test_full_money_refund_does_not_invent_a_returned_quantity(tmp_path):
    database = _database(tmp_path)
    covered = _sale(
        "09-00001-00001", "2026-10-09", "111", "87.58",
        refunds=[{"refundId": "R-money", "amount": {"value": "87.58", "currency": "EUR"}}],
    )
    store_orders(1, "2026-10-09", [covered], updated=20, database=database)
    explicit = _sale(
        "09-00002-00002", "2026-10-09", "222", "87.58", line_id="L2",
        refunds=[{
            "refundId": "R-unit",
            "quantity": 1,
            "amount": {"value": "87.58", "currency": "EUR"},
        }],
    )
    store_orders(1, "2026-10-09", [explicit], updated=21, database=database)
    with sqlite3.connect(database) as conn:
        rows = {
            ebay_id: dict(conn.execute(
                "SELECT metric, value FROM ebayListingDailyMetricsVertical WHERE ebayId=?",
                (ebay_id,),
            ).fetchall())
            for ebay_id in ("111", "222")
        }
    assert rows["111"]["units_sold"] == "1"
    assert rows["111"]["units_net"] == "1"
    assert rows["111"]["sales_amount"] == "87.58"
    assert rows["111"]["sales_net"] == "0.00"
    assert rows["111"]["refund_amount"] == "87.58"
    assert rows["111"]["units_refunded"] is None
    assert rows["222"]["units_sold"] == "1"
    assert rows["222"]["units_net"] == "0"
    assert rows["222"]["sales_net"] == "0.00"
    assert rows["222"]["units_refunded"] == "1"
    assert rows["222"]["refund_amount"] == "87.58"


def test_fulfilled_order_older_than_thirteen_days_is_still_reread(tmp_path):
    from projects.seller_workspace.services.ebay.performance_collection import refresh_recent_orders

    database = _database(tmp_path)
    old = _sale("01-00001-00001", "2026-09-01", "111", "10.00", line_id="L1")
    canceled = _sale("15-00001-00001", "2026-08-15", "111", "8.00", cancel="CANCELED", line_id="L2")
    store_orders(1, "2026-09-01", [old], updated=1, database=database)
    store_orders(1, "2026-08-15", [canceled], updated=1, database=database)

    class Client:
        def __init__(self):
            self.days = []

        def get_json(self, path, params=None, marketplace_id=None):
            day = params["filter"].split("creationdate:[", 1)[1][:10]
            self.days.append(day)
            if day == "2026-09-01":
                returned = _sale(
                    "01-00001-00001",
                    "2026-09-01",
                    "111",
                    "10.00",
                    refunds=[{
                        "refundId": "R-late",
                        "refundDate": "2026-10-20T09:00:00.000Z",
                        "amount": {"value": "4.00", "currency": "EUR"},
                    }],
                )
                return {"orders": [returned], "total": 1}
            return {"orders": [], "total": 0}

    client = Client()
    result = refresh_recent_orders(1, client, "2026-10-09", updated=40, database=database, days=14)
    assert "2026-09-01" in result["openDays"]
    assert "2026-09-01" in client.days
    assert "2026-08-15" not in client.days
    with sqlite3.connect(database) as conn:
        net = conn.execute(
            "SELECT effectiveQuantity, effectiveAmount FROM ebayOrderLines WHERE orderId='01-00001-00001'"
        ).fetchone()
        lines = conn.execute("SELECT COUNT(*) FROM ebayOrderLines").fetchone()[0]
        refunds = conn.execute("SELECT COUNT(*) FROM ebayOrderRefunds").fetchone()[0]
        september = conn.execute(
            "SELECT value FROM ebayListingDailyMetricsVertical WHERE day='2026-09-01' AND metric='units_sold'"
        ).fetchone()[0]
    assert (str(net[0]), net[1]) == ("1", "6.00")
    assert lines == 2
    assert refunds == 1
    assert september == "1"


def test_old_utc_aggregate_without_source_lines_is_not_rewritten(tmp_path):
    from projects.seller_workspace.services.ebay.performance_collection import initialize_performance_collection

    database = _database(tmp_path)
    initialize_performance_collection(database)
    with sqlite3.connect(database) as conn:
        _metric(conn, "111", "2026-09-01", "units_sold", "4", source="ebay_fulfillment")
    store_orders(
        1,
        "2026-10-09",
        [_sale("09-1", "2026-10-09", "222", "3.00")],
        updated=9,
        database=database,
    )
    with sqlite3.connect(database) as conn:
        kept = conn.execute(
            "SELECT value, quality FROM ebayListingDailyMetricsVertical WHERE day='2026-09-01' AND metric='units_sold'"
        ).fetchone()
        lines = conn.execute("SELECT COUNT(*) FROM ebayOrderLines WHERE utcDay='2026-09-01'").fetchone()[0]
    assert kept == ("4", "observed")
    assert lines == 0


def test_synced_zero_sale_has_zero_cancellations_and_an_unread_day_stays_missing(tmp_path):
    from datetime import datetime, timezone

    from projects.seller_workspace.services.ebay.performance_collection import list_shop_day_performance

    database = _database(tmp_path)
    upsert_discovered_listing(
        _observation(ebay_id="111", marketplace_id="EBAY_DE", currency="EUR"), observed_at=1, database=database
    )
    upsert_discovered_listing(
        _observation(ebay_id="222", marketplace_id="EBAY_DE", title="Autre", currency="EUR"), observed_at=1, database=database
    )
    with sqlite3.connect(database) as conn:
        _metric(conn, "111", "2026-10-09", "units_sold", "0", source="ebay_fulfillment")
    page = list_shop_day_performance(
        1, day="2026-10-09", marketplace_id="EBAY_DE", database=database,
        now=datetime(2026, 10, 11, 8, 0, tzinfo=timezone.utc),
    )
    by_id = {row["ebayId"]: row for row in page["rows"]}
    assert by_id["111"]["unitsCancelled"]["state"] == "observed"
    assert by_id["111"]["unitsCancelled"]["label"] == "0"
    assert by_id["222"]["unitsCancelled"]["state"] == "missing"
    assert by_id["222"]["unitsCancelled"]["label"] == "Manquant"
    assert by_id["111"]["unitsRefunded"]["state"] == "not_synced"
    assert by_id["222"]["refundAmount"]["state"] == "not_synced"


def test_proven_capabilities_name_an_absence_without_calling_ebay(tmp_path):
    from projects.seller_workspace.services.ebay.performance_collection import (
        describe_proven_capabilities,
        initialize_performance_collection,
        store_orders,
    )

    database = _database(tmp_path)
    empty = describe_proven_capabilities(1, database=database)
    by_id = {item["id"]: item for item in empty["items"]}
    assert empty["readsApi"] is False
    assert by_id["traffic"]["state"] == "unverified"
    assert by_id["traffic"]["stateLabel"] == "Non vérifiée"
    assert "zéro" in by_id["traffic"]["explanation"]
    assert by_id["refunds"]["state"] == "unverified"
    assert "pas un zéro" in by_id["refunds"]["explanation"]
    assert by_id["competition"]["state"] == "deferred"
    assert by_id["competition"]["stateLabel"] == "Reportée"
    initialize_performance_collection(database)
    with sqlite3.connect(database) as conn:
        _metrics(conn, [
            ("111", "2026-10-11", "impressions", "4"),
            ("111", "2026-10-11", "ad_spend", "2.68"),
        ])
    filled = {item["id"]: item for item in describe_proven_capabilities(1, database=database)["items"]}
    assert filled["traffic"]["state"] == "proven"
    assert "Manquant" in filled["traffic"]["explanation"]
    assert filled["ads"]["state"] == "proven"
    assert "CP08" in filled["ads"]["explanation"]
    assert filled["fees"]["state"] == "unverified"
    assert "Non collecté" in filled["fees"]["explanation"]

    store_orders(
        1,
        "2026-11-06",
        [{
            "orderId": "order-refund",
            "creationDate": "2026-11-06T10:00:00Z",
            "orderPaymentStatus": "FULLY_REFUNDED",
            "orderFulfillmentStatus": "FULFILLED",
            "cancelStatus": {"cancelState": "NONE_REQUESTED"},
            "totalMarketplaceFee": {"value": "3.20", "currency": "EUR"},
            "paymentSummary": {
                "refunds": [{
                    "refundId": "refund-1",
                    "refundDate": "2026-11-07T10:00:00Z",
                    "amount": {"value": "19.99", "currency": "EUR"},
                }],
            },
            "lineItems": [{
                "lineItemId": "line-1",
                "legacyItemId": "111",
                "quantity": 1,
                "lineItemCost": {"value": "19.99", "currency": "EUR"},
            }],
        }],
        updated=1,
        database=database,
    )
    financial = {
        item["id"]: item
        for item in describe_proven_capabilities(1, database=database)["items"]
    }
    assert financial["refunds"]["state"] == "proven"
    assert "projetée(s) dans Performance" in financial["refunds"]["explanation"]
    assert financial["fees"]["state"] == "proven"
    assert "selling_fee" in financial["fees"]["explanation"]


def test_day_denominator_counts_listings_eligible_on_the_displayed_day(tmp_path):
    from datetime import datetime, timezone

    from projects.seller_workspace.services.ebay.performance_collection import (
        initialize_performance_collection,
        list_shop_day_performance,
    )

    database = _database(tmp_path)
    early = 1
    after_day = 1_791_586_800
    during_day = 1_791_540_000
    before_day = 1_791_493_200
    published_before = 1_791_410_400
    upsert_discovered_listing(
        _observation(ebay_id="111", marketplace_id="EBAY_DE", currency="EUR"), observed_at=early, database=database
    )
    upsert_discovered_listing(
        _observation(ebay_id="222", marketplace_id="EBAY_DE", title="Future", currency="EUR"),
        observed_at=early, database=database,
    )
    upsert_discovered_listing(
        _observation(ebay_id="333", marketplace_id="EBAY_DE", title="Ended later", currency="EUR", remote_state="ended"),
        observed_at=early, database=database,
    )
    upsert_discovered_listing(
        _observation(ebay_id="444", marketplace_id="EBAY_DE", title="Ended before", currency="EUR", remote_state="ended"),
        observed_at=early, database=database,
    )
    upsert_discovered_listing(
        _observation(ebay_id="555", marketplace_id="EBAY_DE", title="Discovered later", currency="EUR"),
        observed_at=after_day, database=database,
    )
    upsert_discovered_listing(
        _observation(ebay_id="888", marketplace_id="EBAY_DE", title="Still active", currency="EUR"),
        observed_at=early, database=database,
    )
    initialize_performance_collection(database)
    with sqlite3.connect(database) as conn:
        conn.execute(
            """CREATE TABLE ebayActivityEvents (
                   shopId INTEGER, marketplaceId TEXT, action TEXT, created INTEGER, detailsJson TEXT, subjectId TEXT
               )"""
        )
        conn.execute(
            """CREATE TABLE ebayListingHistory (
                   shopId INTEGER, ebayId TEXT, title TEXT, marketplaceId TEXT, state TEXT, occurredAt INTEGER
               )"""
        )
        conn.execute(
            """INSERT INTO ebayActivityEvents (shopId, marketplaceId, action, created, detailsJson)
               VALUES (1, 'EBAY_DE', 'published_live', ?, '{"listingId":"222"}')""",
            (after_day,),
        )
        conn.execute(
            """INSERT INTO ebayActivityEvents (shopId, marketplaceId, action, created, detailsJson)
               VALUES (1, 'EBAY_DE', 'published_live', ?, '{"listingId":"666"}')""",
            (published_before,),
        )
        conn.executemany(
            """INSERT INTO ebayListingHistory
               (shopId, ebayId, title, marketplaceId, state, occurredAt) VALUES (1, ?, ?, 'EBAY_DE', ?, ?)""",
            (
                ("333", "Ended later", "manual_ended", during_day),
                ("444", "Ended before", "manual_ended", before_day),
                ("666", "Removed since", "manual_ended", during_day),
                ("777", "Unplaced", "restricted", during_day),
                ("888", "Still active", "manual_ended", before_day),
            ),
        )
        for ebay_id, metric, value, quality in (
            ("111", "impressions", "3", "observed"),
            ("222", "impressions", None, "missing"),
            ("333", "impressions", "1", "observed"),
            ("666", "impressions", "4", "observed"),
        ):
            _metric(conn, ebay_id, "2026-10-09", metric, value, quality)
    page = list_shop_day_performance(
        1, day="2026-10-09", marketplace_id="EBAY_DE", database=database,
        now=datetime(2026, 10, 12, 8, 0, tzinfo=timezone.utc),
    )
    identifiers = {row["ebayId"] for row in page["rows"]}
    assert identifiers == {"111", "555"}
    assert page["total"] == 2
    assert page["summary"][0]["listings"] == 2
    assert page["summary"][0]["impressionsObserved"] == 1


def test_period_performance_excludes_ended_listing_and_invalidates_active_cache(tmp_path):
    from projects.seller_workspace.services.ebay.performance_collection import (
        initialize_performance_collection,
        list_shop_period_performance,
    )

    database = _database(tmp_path)
    for ebay_id in ("111", "222"):
        upsert_discovered_listing(
            _observation(ebay_id=ebay_id, marketplace_id="EBAY_FR"),
            observed_at=1,
            database=database,
        )
    initialize_performance_collection(database)
    with sqlite3.connect(database) as conn:
        for ebay_id in ("111", "222"):
            for metric, value in (("impressions", "1"), ("views", "0"), ("units_sold", "0")):
                _metric(conn, ebay_id, "2026-10-09", metric, value)

    before = list_shop_period_performance(
        1, start_day="2026-10-09", end_day="2026-10-09", database=database
    )
    assert {row["ebayId"] for row in before["rows"]} == {"111", "222"}

    with sqlite3.connect(database) as conn:
        conn.execute("DELETE FROM ebayDiscoveredListings WHERE shopId=1 AND ebayId='222'")

    after = list_shop_period_performance(
        1, start_day="2026-10-09", end_day="2026-10-09", database=database
    )
    assert {row["ebayId"] for row in after["rows"]} == {"111"}
    assert after["total"] == 1


def test_refund_columns_stay_missing_and_cancellation_stays_separate(tmp_path):
    from datetime import datetime, timezone

    from projects.seller_workspace.services.ebay.performance_collection import (
        list_shop_day_performance,
        list_shop_period_performance,
        listing_month_performance,
    )

    database = _database(tmp_path)
    discovered_at = int(datetime(2026, 10, 1, tzinfo=timezone.utc).timestamp())
    upsert_discovered_listing(
        _observation(ebay_id="111", marketplace_id="EBAY_DE", currency="EUR"), observed_at=discovered_at, database=database
    )
    upsert_discovered_listing(
        _observation(ebay_id="222", marketplace_id="EBAY_DE", title="Autre", currency="EUR"), observed_at=discovered_at, database=database
    )
    store_orders(
        1, "2026-10-09",
        [_sale("09-00001-00001", "2026-10-09", "111", "87.58", cancel="CANCELED")],
        updated=11, database=database,
    )
    store_orders(
        1, "2026-10-09",
        [_sale(
            "09-00002-00002", "2026-10-09", "222", "20.00", currency="EUR", line_id="L2",
            marketplace_fee="2.50",
            refunds=[{"refundId": "R1", "amount": {"value": "5.00", "currency": "EUR"}}],
        )],
        updated=12, database=database,
    )
    with sqlite3.connect(database) as conn:
        for ebay_id in ("111", "222"):
            _metric(conn, ebay_id, "2026-10-09", "impressions", "0", source="ebay_analytics")
        conn.execute(
            """INSERT INTO ebayListingTrafficDays
               (shopId, marketplaceId, day, timeZone, periodStart, periodEnd, status, updated)
               VALUES (1, 'EBAY_DE', '2026-10-09', 'Europe/Berlin', '', '', 'validated', 12)"""
        )
    moment = datetime(2026, 10, 11, 8, 0, tzinfo=timezone.utc)
    page = list_shop_day_performance(1, day="2026-10-09", database=database, now=moment)
    by_id = {row["ebayId"]: row for row in page["rows"]}
    assert by_id["111"]["unitsSold"]["label"] == "1"
    assert by_id["111"]["unitsNet"]["label"] == "0"
    assert by_id["111"]["unitsCancelled"]["state"] == "observed"
    assert by_id["111"]["unitsCancelled"]["label"] == "1"
    assert by_id["111"]["unitsRefunded"]["label"] == "0"
    assert by_id["111"]["refundAmount"]["label"] == "0.00"
    assert by_id["222"]["unitsCancelled"]["label"] == "0"
    assert by_id["222"]["unitsNet"]["label"] == "1"
    assert by_id["222"]["unitsRefunded"]["state"] == "not_synced"
    assert by_id["222"]["refundAmount"]["label"] == "5.00"
    assert by_id["222"]["sellingFee"]["label"] == "2.50"
    assert page["refunds"]["validated"] is True
    assert page["refunds"]["amount"] is None
    period = list_shop_period_performance(
        1, start_day="2026-10-09", end_day="2026-10-09", database=database, now=moment,
    )
    period_by_id = {row["ebayId"]: row for row in period["rows"]}
    assert period_by_id["222"]["sellingFee"]["label"] == "2.50"
    assert period_by_id["222"]["refundAmount"]["label"] == "5.00"
    assert period_by_id["222"]["unitsRefunded"]["state"] == "missing"
    financial = list_shop_day_performance(
        1, day="2026-10-09", database=database, now=moment, refund_attachment="refund",
    )
    assert financial["refundAttachment"] == "sale"
    assert financial["refunds"]["refundDateAttachment"] is False
    assert {row["ebayId"]: row["unitsSold"]["label"] for row in financial["rows"]} == {
        row["ebayId"]: row["unitsSold"]["label"] for row in page["rows"]
    }
    assert "montants Fulfillment observés" in financial["refunds"]["label"]
    waiting = list_shop_day_performance(
        1, day="2026-10-11", marketplace_id="EBAY_DE", database=database,
        now=datetime(2026, 10, 11, 5, 30, tzinfo=timezone.utc),
    )
    assert waiting["rows"][0]["unitsRefunded"]["label"] == "Remboursements non synchronisés"
    assert waiting["rows"][0]["refundAmount"]["label"] == "Remboursements non synchronisés"
    month = listing_month_performance(1, "111", "2026-10", today="2026-10-11", database=database)
    by_day = {row["day"]: row for row in month["rows"]}
    assert by_day["2026-10-09"]["unitsRefunded"]["label"] == "0"
    assert by_day["2026-10-09"]["refundAmount"]["label"] == "0.00"
    assert by_day["2026-10-09"]["lastRefund"]["label"] == "—"
    assert by_day["2026-10-11"]["unitsRefunded"]["label"] == "Remboursements non synchronisés"
    assert by_day["2026-10-11"]["refundAmount"]["label"] == "Remboursements non synchronisés"
    assert by_day["2026-10-11"]["lastRefund"]["label"] == "—"
    assert by_day["2026-10-12"]["refundAmount"]["label"] == "—"
    assert month["refunds"]["validated"] is True
    assert month["refunds"]["syncedAt"] == 11


def test_daily_list_and_month_sheet_share_the_same_metric_state(tmp_path):
    from datetime import datetime, timezone

    from projects.seller_workspace.services.ebay.performance_collection import (
        list_shop_day_performance,
        listing_month_performance,
    )

    database = _database(tmp_path)
    upsert_discovered_listing(
        _observation(ebay_id="111", marketplace_id="EBAY_DE", currency="EUR"), observed_at=1, database=database
    )
    moment = datetime(2026, 10, 12, 8, 0, tzinfo=timezone.utc)
    with sqlite3.connect(database) as conn:
        _metrics(conn, [
            ("111", "2026-10-09", "impressions", "8"),
            ("111", "2026-10-09", "views", "4"),
            ("111", "2026-10-09", "units_sold", "1"),
            ("111", "2026-10-10", "impressions", "5"),
            ("111", "2026-10-10", "views", "0"),
            ("111", "2026-10-10", "units_sold", "0"),
            ("111", "2026-10-10", "sales_amount", "0.00"),
        ])
        conn.execute(
            """INSERT INTO ebayListingPerformanceRetries
               (shopId, day, marketplaceId, attemptIndex, status, lastError, updated)
               VALUES (1, '2026-10-08', 'EBAY_DE', 1, 'pending', 'traffic incomplete', 1)"""
        )
        conn.execute(
            """INSERT INTO ebayListingAdReportTasks
               (shopId, day, marketplaceId, batchKey, status, lastError, updated)
               VALUES (1, '2026-10-10', 'EBAY_DE', 'a', 'retry', 'HTTP 400', 1)"""
        )
    daily = list_shop_day_performance(1, day="2026-10-09", marketplace_id="EBAY_DE", database=database, now=moment)
    month = listing_month_performance(1, "111", "2026-10", today="2026-10-12", database=database)
    by_day = {row["day"]: row for row in month["rows"]}
    listed = daily["rows"][0]
    shared = ("impressions", "views", "unitsSold", "unitsRefunded", "refundAmount", "clickRate", "conversionRate")
    for name in shared:
        assert listed[name]["state"] == by_day["2026-10-09"][name]["state"]
        assert listed[name]["label"] == by_day["2026-10-09"][name]["label"]
    assert listed["impressions"]["label"] == "8"
    assert listed["impressions"]["quality"] == "unconfirmed"
    assert listed["conversionRate"]["label"] == "Non comparable"
    assert listed["clickRate"]["label"] == "50 %"
    assert by_day["2026-10-08"]["impressions"]["label"] == "À récupérer"
    assert "reprise" in by_day["2026-10-08"]["impressions"]["title"]
    assert by_day["2026-10-10"]["clickRate"]["label"] == "0 %"
    assert by_day["2026-10-10"]["adSpend"]["label"] == "Erreur"
    assert by_day["2026-10-09"]["adSpend"]["label"] == "Non collecté"
    assert by_day["2026-10-09"]["sellingFee"]["label"] == "Non collecté"
    assert by_day["2026-10-12"]["impressions"]["label"] == "En attente"
    assert by_day["2026-10-12"]["unitsSold"]["label"] == "En attente"
    assert month["coverageByMetric"]["ad_spend"]["observed"] == 0


def test_observed_value_keeps_a_same_day_error_and_ignores_another_day(tmp_path):
    from datetime import datetime, timezone

    from projects.seller_workspace.services.ebay.performance_collection import (
        list_shop_day_performance,
        listing_month_performance,
    )

    database = _database(tmp_path)
    for ebay_id in ("111", "222"):
        upsert_discovered_listing(
            _observation(ebay_id=ebay_id, marketplace_id="EBAY_DE", currency="EUR"),
            observed_at=1,
            database=database,
        )
    moment = datetime(2026, 10, 12, 8, 0, tzinfo=timezone.utc)
    with sqlite3.connect(database) as conn:
        _metric(conn, "111", "2026-10-09", "impressions", "7", source="ebay_analytics")
        conn.execute(
            """INSERT INTO ebayListingPerformanceRetries
               (shopId, day, marketplaceId, attemptIndex, status, lastError, updated)
               VALUES (1, '2026-10-09', 'EBAY_DE', 2, 'pending',
                       'traffic EBAY_DE failed with HTTP 429', 1)"""
        )
    daily = list_shop_day_performance(
        1, day="2026-10-09", marketplace_id="EBAY_DE", database=database, now=moment,
    )
    by_id = {row["ebayId"]: row for row in daily["rows"]}
    assert by_id["111"]["impressions"]["label"] == "7"
    assert by_id["111"]["impressions"]["state"] == "observed"
    assert by_id["111"]["impressions"].get("warning", "") == ""
    assert by_id["111"]["unitsSold"].get("warning", "") == ""
    assert by_id["111"]["unitsSold"]["label"] == "Manquant"
    assert by_id["222"]["impressions"]["label"] == "Erreur"
    month = listing_month_performance(1, "111", "2026-10", today="2026-10-12", database=database)
    by_day = {row["day"]: row for row in month["rows"]}
    assert by_day["2026-10-09"]["impressions"]["label"] == "7"
    assert by_day["2026-10-09"]["impressions"].get("warning", "") == ""
    assert by_day["2026-10-08"]["impressions"]["label"] == "Manquant"


def test_validated_france_value_keeps_a_germany_error_as_history(tmp_path):
    from projects.seller_workspace.services.ebay.performance_collection import (
        initialize_performance_collection,
        listing_month_performance,
    )

    database = _database(tmp_path)
    upsert_discovered_listing(
        _observation(ebay_id="111", marketplace_id="EBAY_FR", currency="EUR"), observed_at=1, database=database
    )
    upsert_discovered_listing(
        _observation(ebay_id="222", marketplace_id="EBAY_DE", title="Tisch", currency="EUR"),
        observed_at=1,
        database=database,
    )
    initialize_performance_collection(database)
    error = "traffic EBAY_DE: eBay REST GET /sell/analytics/v1/traffic_report failed with HTTP 429"
    with sqlite3.connect(database) as conn:
        for metric, value in (("impressions", "2"), ("total_impressions", "4"), ("views", "0")):
            _metric(conn, "111", "2026-10-10", metric, value, source="ebay_analytics", updated=20)
        _metric(conn, "222", "2026-10-10", "impressions", "7", source="ebay_analytics", updated=20)
        conn.execute(
            """INSERT INTO ebayListingTrafficDays
               (shopId, marketplaceId, day, timeZone, periodStart, periodEnd, status, updated)
               VALUES (1, 'EBAY_FR', '2026-10-10', 'Europe/Paris', '', '', 'validated', 20)"""
        )
        conn.execute(
            """INSERT INTO ebayListingPerformanceRetries
               (shopId, day, marketplaceId, attemptIndex, status, lastError, updated)
               VALUES (1, '2026-10-10', 'EBAY_FR', 0, 'pending', ?, 10)""",
            (error,),
        )
        before = conn.execute(
            "SELECT ebayId, metric, value, quality, source FROM ebayListingDailyMetricsVertical ORDER BY ebayId, metric"
        ).fetchall()
    french = listing_month_performance(1, "111", "2026-10", today="2026-10-12", database=database)
    german = listing_month_performance(1, "222", "2026-10", today="2026-10-12", database=database)
    fr_day = {row["day"]: row for row in french["rows"]}["2026-10-10"]
    de_day = {row["day"]: row for row in german["rows"]}["2026-10-10"]
    assert fr_day["impressions"]["label"] == "2"
    assert fr_day["totalImpressions"]["label"] == "4"
    assert fr_day["views"]["label"] == "0"
    assert fr_day["impressions"]["quality"] == "observed"
    assert fr_day["views"]["quality"] == "observed"
    assert fr_day["impressions"].get("warning", "") == ""
    assert fr_day["views"].get("warningLabel", "") == ""
    assert de_day["impressions"]["label"] == "7"
    assert de_day["impressions"].get("warning", "") == ""
    assert de_day["impressions"].get("warningLabel", "") == ""
    with sqlite3.connect(database) as conn:
        after = conn.execute(
            "SELECT ebayId, metric, value, quality, source FROM ebayListingDailyMetricsVertical ORDER BY ebayId, metric"
        ).fetchall()
        retry = conn.execute(
            "SELECT status, lastError FROM ebayListingPerformanceRetries"
        ).fetchone()
    assert after == before
    assert retry == ("pending", error)


def test_uncollected_marketplace_is_not_painted_with_another_markets_error(tmp_path):
    from datetime import datetime, timezone

    from projects.seller_workspace.services.ebay.performance_collection import (
        initialize_performance_collection,
        list_shop_day_performance,
    )

    database = _database(tmp_path)
    upsert_discovered_listing(
        _observation(ebay_id="111", marketplace_id="EBAY_DE", currency="EUR"), observed_at=1, database=database
    )
    upsert_discovered_listing(
        _observation(ebay_id="222", marketplace_id="EBAY_DE", title="Tisch", currency="EUR"),
        observed_at=1, database=database,
    )
    upsert_discovered_listing(
        _observation(ebay_id="333", marketplace_id="EBAY_US", title="Lamp", currency="USD"),
        observed_at=1, database=database,
    )
    initialize_performance_collection(database)
    error = "traffic EBAY_DE: eBay REST GET /sell/analytics/v1/traffic_report failed with HTTP 429"
    with sqlite3.connect(database) as conn:
        _metric(conn, "111", "2026-10-10", "views", "0", source="ebay_analytics", updated=20)
        conn.execute(
            """INSERT INTO ebayListingPerformanceRetries
               (shopId, day, marketplaceId, attemptIndex, status, lastError, updated)
               VALUES (1, '2026-10-10', 'EBAY_FR', 0, 'pending', ?, 10)""",
            (error,),
        )
    page = list_shop_day_performance(
        1, day="2026-10-10", database=database,
        now=datetime(2026, 10, 12, 8, 0, tzinfo=timezone.utc),
    )
    by_id = {row["ebayId"]: row for row in page["rows"]}
    assert by_id["111"]["views"]["label"] == "0"
    assert by_id["111"]["views"].get("warning", "") == ""
    assert by_id["222"]["impressions"]["label"] == "Erreur"
    assert by_id["333"]["impressions"]["label"] == "Non collecté"
    labels = {card["marketplaceId"]: card["coverageLabel"] for card in page["summary"]}
    assert "en erreur" in labels["EBAY_DE"]
    assert "non collectées" in labels["EBAY_US"]


def test_obsolete_retry_is_closed_without_touching_observations(tmp_path):
    from projects.seller_workspace.services.ebay.performance_collection import (
        initialize_performance_collection,
        list_shop_day_performance,
        retire_obsolete_traffic_retry_errors,
    )

    database = _database(tmp_path)
    upsert_discovered_listing(
        _observation(ebay_id="111", marketplace_id="EBAY_DE", currency="EUR"), observed_at=1, database=database
    )
    initialize_performance_collection(database)
    error = "traffic EBAY_DE: eBay REST GET /sell/analytics/v1/traffic_report failed with HTTP 429"
    kept = "traffic EBAY_DE failed with HTTP 429"
    with sqlite3.connect(database) as conn:
        _metric(conn, "111", "2026-10-10", "impressions", "2", source="ebay_analytics", updated=20)
        conn.execute(
            """INSERT INTO ebayListingTrafficDays (
                   shopId, marketplaceId, day, timeZone, periodStart, periodEnd, status, updated
               ) VALUES (1, 'EBAY_DE', '2026-10-10', 'Europe/Berlin', '', '', 'unconfirmed', 30)"""
        )
        conn.execute(
            """INSERT INTO ebayListingPerformanceRetries
               (shopId, day, marketplaceId, attemptIndex, status, lastError, updated)
               VALUES (1, '2026-10-10', 'EBAY_FR', 0, 'pending', ?, 10)""",
            (error,),
        )
        conn.execute(
            """INSERT INTO ebayListingPerformanceRetries
               (shopId, day, marketplaceId, attemptIndex, status, lastError, updated)
               VALUES (1, '2026-09-10', 'EBAY_FR', 1, 'pending', ?, 10)""",
            (kept,),
        )
        before = conn.execute(
            "SELECT ebayId, metric, value, quality FROM ebayListingDailyMetricsVertical"
        ).fetchall()
    from datetime import datetime, timezone

    first = retire_obsolete_traffic_retry_errors(1, now=40, database=database)
    second = retire_obsolete_traffic_retry_errors(1, now=50, database=database)
    assert first["retired"] == ["2026-10-10"]
    assert first["calls"] == 0
    assert second["retired"] == []
    assert any(item["day"] == "2026-09-10" for item in first["pending"])
    with sqlite3.connect(database) as conn:
        october = conn.execute(
            "SELECT status, lastError FROM ebayListingPerformanceRetries WHERE day='2026-10-10'"
        ).fetchone()
        september = conn.execute(
            "SELECT status, lastError FROM ebayListingPerformanceRetries WHERE day='2026-09-10'"
        ).fetchone()
        after = conn.execute(
            "SELECT ebayId, metric, value, quality FROM ebayListingDailyMetricsVertical"
        ).fetchall()
    assert october[0] == "reconciled"
    assert october[1] == error
    assert september == ("pending", kept)
    assert after == before
    page = list_shop_day_performance(
        1, day="2026-10-10", marketplace_id="EBAY_DE", database=database,
        now=datetime(2026, 10, 12, 8, 0, tzinfo=timezone.utc),
    )
    assert page["rows"][0]["impressions"]["label"] == "2"
    assert page["rows"][0]["impressions"].get("warning", "") == ""


def test_pending_retry_is_suspended_until_the_local_range_is_validated(tmp_path, monkeypatch):
    from projects.seller_workspace.services.ebay.performance_collection import listing_month_performance

    database = _database(tmp_path)
    upsert_discovered_listing(
        _observation(ebay_id="111", marketplace_id="EBAY_US", currency="USD"), observed_at=1, database=database
    )
    with sqlite3.connect(database) as conn:
        conn.execute(
            """INSERT INTO ebayListingPerformanceRetries
               (shopId, day, marketplaceId, attemptIndex, status, lastError, updated)
               VALUES (1, '2026-10-08', 'EBAY_US', 1, 'pending', 'traffic incomplete', 1)"""
        )
    blocked = listing_month_performance(1, "111", "2026-10", today="2026-10-12", database=database)
    by_day = {row["day"]: row for row in blocked["rows"]}
    assert by_day["2026-10-08"]["impressions"]["label"] == "Reprise suspendue"
    monkeypatch.setattr(
        "projects.seller_workspace.services.ebay.performance_collection.traffic_daily_authorized",
        lambda marketplace_id: marketplace_id == "EBAY_US",
    )
    ready = listing_month_performance(1, "111", "2026-10", today="2026-10-12", database=database)
    recovered = {row["day"]: row for row in ready["rows"]}
    assert recovered["2026-10-08"]["impressions"]["label"] == "À récupérer"


def test_summary_counts_observed_listings_without_covering_the_errors(tmp_path):
    from datetime import datetime, timezone

    from projects.seller_workspace.services.ebay.performance_collection import (
        initialize_performance_collection,
        list_shop_day_performance,
    )

    database = _database(tmp_path)
    upsert_discovered_listing(
        _observation(ebay_id="111", marketplace_id="EBAY_DE", currency="EUR"), observed_at=1, database=database
    )
    upsert_discovered_listing(
        _observation(ebay_id="222", marketplace_id="EBAY_DE", title="Table", currency="EUR"),
        observed_at=1,
        database=database,
    )
    initialize_performance_collection(database)
    with sqlite3.connect(database) as conn:
        _metric(conn, "111", "2026-09-10", "impressions", "7", source="ebay_analytics")
        conn.execute(
            """INSERT INTO ebayListingTrafficDays (
                   shopId, marketplaceId, day, timeZone, periodStart, periodEnd, status, updated
               ) VALUES (1, 'EBAY_DE', '2026-09-10', 'Europe/Berlin', '', '', 'validated', 1)"""
        )
        conn.execute(
            """INSERT INTO ebayListingPerformanceRetries
               (shopId, day, marketplaceId, attemptIndex, status, lastError, updated)
               VALUES (1, '2026-09-10', 'EBAY_DE', 2, 'pending', 'HTTP 429', 1)"""
        )
    page = list_shop_day_performance(
        1, day="2026-09-10", marketplace_id="EBAY_DE", database=database,
        now=datetime(2026, 10, 12, 8, 0, tzinfo=timezone.utc),
    )
    card = page["summary"][0]
    assert card["status"] == "ready"
    assert card["impressionsObserved"] == 1
    assert card["impressionsMissing"] == 1
    assert card["coveragePartial"] is True
    assert card["coverageLabel"] == "1 observée / 2 · 1 absentes · partiel"
    assert page["aggregate"]["partial"] is True
    assert page["aggregate"]["impressions"] == "7"
    by_id = {row["ebayId"]: row for row in page["rows"]}
    assert by_id["111"]["impressions"]["label"] == "7"
    assert by_id["111"]["impressions"].get("warning", "") == ""
    assert by_id["222"]["impressions"]["label"] == "Manquant"


def test_ad_report_uses_the_required_dimensions_for_one_utc_window():
    from projects.seller_workspace.services.ebay.listing.marketing_client import cps_listing_report_body

    body = cps_listing_report_body("EBAY_DE", "2026-10-10", ["111"])
    assert body["dateFrom"] == "2026-10-10T00:00:00.000Z"
    assert body["dateTo"] == "2026-10-11T00:00:00.000Z"
    assert body["dimensions"] == [
        {"dimensionKey": "listing_id"},
        {"dimensionKey": "campaign_id"},
    ]
    assert "day" not in {item["dimensionKey"] for item in body["dimensions"]}
    assert body["metricKeys"] == ["ad_fees"]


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
        rows = dict(conn.execute("SELECT metric, value FROM ebayListingDailyMetricsVertical WHERE ebayId='111'").fetchall())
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
    assert offers.count(("supplier_shipping", "1.00")) == 1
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
                    "startDate": "2026-10-08T22:00:00.000Z",
                    "endDate": "2026-10-09T21:59:59.000Z",
                    "lastUpdatedDate": "2026-10-09T22:00:00.000Z",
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
            INSERT INTO ebayDiscoveredListings VALUES
                (1, '111', '12.50', 'Lamp', '15709', 'Trainers', 'https://example.invalid/a.jpg', 'active');
            INSERT INTO products VALUES (7, '4.20');
            """)
    assert record_supplier_offer(
        7, price=None, shipping="0.75", observed_at=4,
        source="supplier_monitor", database=database,
    ) == ["supplier_shipping"]
    assert record_supplier_offer(
        7, price=None, shipping="1.00", observed_at=5,
        source="supplier_monitor", database=database,
    ) == ["supplier_shipping"]
    assert snapshot_known_state(observed_at=20, database=database) == {"listings": 1, "products": 1}
    assert snapshot_known_state(observed_at=30, database=database) == {"listings": 1, "products": 1}
    with sqlite3.connect(database) as conn:
        changes = conn.execute("SELECT COUNT(*) FROM ebayListingFieldChanges").fetchone()[0]
        offers = conn.execute("SELECT COUNT(*) FROM supplierOfferChanges").fetchone()[0]
        shipping = conn.execute(
            """SELECT value FROM supplierOfferChanges
               WHERE productId=7 AND field='supplier_shipping' ORDER BY observedAt"""
        ).fetchall()
        prices = conn.execute("SELECT COUNT(*) FROM ebayListingDailyMetricsVertical WHERE metric='sale_price'").fetchone()[0]
    assert changes == 4
    assert offers == 3
    assert shipping == [("0.75",), ("1.00",)]
    assert prices == 1


def test_performance_collection_never_reads_supplier_monitor_observations():
    from pathlib import Path
    from projects.seller_workspace.services.ebay import performance_collection

    source = Path(performance_collection.__file__).read_text(encoding="utf-8")
    assert "supplierMonitorObservations" not in source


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
            "SELECT ebayId, value, source FROM ebayListingDailyMetricsVertical WHERE metric='ad_rate' ORDER BY ebayId"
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
                    "startDate": "2026-10-08T22:00:00.000Z",
                    "endDate": "2026-10-09T21:59:59.000Z",
                    "lastUpdatedDate": "2026-10-09T22:00:00.000Z",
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
            "SELECT ebayId, metric, value, quality FROM ebayListingDailyMetricsVertical ORDER BY ebayId, metric"
        ).fetchall()
    assert ("222", "impressions", None, "missing") in rows
    assert ("222", "views", None, "missing") in rows
    assert ("111", "views", None, "missing") in rows
    assert ("111", "units_sold", "0", "observed") in rows
    assert ("222", "units_sold", "0", "observed") in rows


def test_paris_morning_skips_the_open_american_day_and_keeps_a_closed_french_day(tmp_path):
    from datetime import datetime
    from zoneinfo import ZoneInfo

    database = _database(tmp_path)
    with sqlite3.connect(database) as conn:
        conn.execute("""
            CREATE TABLE ebayDiscoveredListings (
                shopId INTEGER, ebayId TEXT, marketplaceId TEXT, remoteState TEXT
            )
            """)
        conn.execute("INSERT INTO ebayDiscoveredListings VALUES (1, '10', 'EBAY_US', 'active')")
        conn.execute("INSERT INTO ebayDiscoveredListings VALUES (1, '20', 'EBAY_FR', 'active')")
    seen = []
    moment = datetime(2026, 10, 11, 6, 20, tzinfo=ZoneInfo("Europe/Paris"))

    class Client:
        def get_json(self, path, params=None, marketplace_id=None):
            if path.endswith("traffic_report"):
                seen.append(marketplace_id)
                return {"header": {"metrics": []}, "records": []}
            return {"orders": [], "total": 0}

    american = collect_shop_day(
        1, "2026-10-10", Client(), "EBAY_US", updated=10, database=database,
        collected_at=moment, only_marketplace="EBAY_US", include_orders=False,
    )
    french = collect_shop_day(
        1, "2026-10-10", Client(), "EBAY_FR", updated=10, database=database,
        collected_at=moment, only_marketplace="EBAY_FR", include_orders=False,
    )
    assert american["trafficCalls"] == 0
    assert american["trafficDays"] == [{"marketplace": "EBAY_US", "day": "2026-10-10", "status": "in_progress"}]
    assert seen == ["EBAY_FR"]
    assert french["trafficDays"][0]["status"] == "report_open"
    with sqlite3.connect(database) as conn:
        assert conn.execute("SELECT COUNT(*) FROM ebayListingDailyMetricsVertical").fetchone()[0] == 0
        assert conn.execute("SELECT status FROM ebayListingTrafficDays").fetchone()[0] == "partial"


def test_a_validated_traffic_day_is_not_collected_again(tmp_path):
    database = _database(tmp_path)
    with sqlite3.connect(database) as conn:
        conn.execute("""
            CREATE TABLE ebayDiscoveredListings (
                shopId INTEGER, ebayId TEXT, marketplaceId TEXT, remoteState TEXT
            )
            """)
        conn.execute("INSERT INTO ebayDiscoveredListings VALUES (1, '111', 'EBAY_DE', 'active')")
    calls = []

    class Client:
        def get_json(self, path, params=None, marketplace_id=None):
            if path.endswith("traffic_report"):
                calls.append(path)
                return {
                    "startDate": "2026-10-08T22:00:00.000Z",
                    "endDate": "2026-10-09T21:59:59.000Z",
                    "lastUpdatedDate": "2026-10-09T22:00:00.000Z",
                    "header": {"metrics": [{"key": "LISTING_IMPRESSION_TOTAL"}, {"key": "LISTING_VIEWS_TOTAL"}]},
                    "records": [{
                        "dimensionValues": [{"value": "111"}],
                        "metricValues": [{"value": "3", "applicable": True}, {"value": "1", "applicable": True}],
                    }],
                }
            return {"orders": [], "total": 0}

    from datetime import datetime, timezone
    moment = datetime(2026, 10, 11, 6, 20, tzinfo=timezone.utc)
    first = collect_shop_day(
        1, "2026-10-09", Client(), "EBAY_DE", updated=10, database=database,
        collected_at=moment, include_orders=False,
    )
    second = collect_shop_day(
        1, "2026-10-09", Client(), "EBAY_DE", updated=11, database=database,
        collected_at=moment, include_orders=False,
    )
    assert first["trafficCalls"] == 1
    assert second["trafficCalls"] == 0
    assert second["trafficDays"] == [{"marketplace": "EBAY_DE", "day": "2026-10-09", "status": "validated"}]
    assert len(calls) == 1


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
        (
            "EBAY_DE",
            "marketplace_ids:{EBAY_DE},date_range:[2026-10-09T00:00:00.000+02:00..2026-10-09T23:59:59.000+02:00],listing_ids:{333}",
        )
    ]


def test_traffic_follows_the_listings_of_each_shop(tmp_path):
    database = _database(tmp_path)
    ensure_core_parent_tables(database, shop_ids=(1, 2))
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


def _final_traffic(records):
    return {
        "startDate": "2026-10-09T22:00:00.000Z",
        "endDate": "2026-10-10T21:59:59.000Z",
        "lastUpdatedDate": "2026-10-10T22:00:00.000Z",
        "header": {"metrics": [
            {"key": "LISTING_IMPRESSION_TOTAL"},
            {"key": "LISTING_VIEWS_TOTAL"},
            {"key": "TOTAL_IMPRESSION_TOTAL"},
        ]},
        "records": records,
    }


def test_daily_france_keeps_absence_history_and_a_second_run(tmp_path):
    from datetime import datetime, timezone

    from projects.seller_workspace.services.ebay.ebay_api_quota import RateWindow, TrafficQuota
    from projects.seller_workspace.services.ebay.performance_collection import (
        initialize_performance_collection,
        list_shop_day_performance,
        listing_month_performance,
        plan_daily_traffic,
    )

    database = _database(tmp_path)
    upsert_discovered_listing(_observation(ebay_id="111", marketplace_id="EBAY_FR", currency="EUR"), observed_at=1, database=database)
    upsert_discovered_listing(_observation(ebay_id="222", marketplace_id="EBAY_FR", currency="EUR", title="Autre"), observed_at=1, database=database)
    initialize_performance_collection(database)
    with sqlite3.connect(database) as conn:
        _metric(conn, "111", "2026-10-09", "impressions", "5", source="ebay_analytics")
    moment = datetime(2026, 10, 11, 6, 20, tzinfo=timezone.utc)
    quota = TrafficQuota(state="KNOWN", windows=(RateWindow(limit=100, remaining=10, reset_at="", window=86400),))
    short = plan_daily_traffic(1, "EBAY_FR", moment, quota=quota, reserve=20, database=database)
    assert short["action"] == "defer"
    assert short["calls"] == 1
    assert short["day"] == "2026-10-10"
    assert plan_daily_traffic(1, "EBAY_DE", moment, quota=quota, reserve=20, database=database)["calls"] == 0
    assert plan_daily_traffic(1, "EBAY_US", moment, quota=quota, reserve=20, database=database)["action"] == "skip"
    uk = plan_daily_traffic(1, "EBAY_GB", moment, quota=quota, reserve=20, database=database)
    assert uk["action"] == "skip"
    assert uk["reason"] == "no active listings"
    calls = []

    class Client:
        def get_json(self, path, params=None, marketplace_id=None):
            calls.append(str(marketplace_id))
            return _final_traffic([{
                "dimensionValues": [{"value": "111"}],
                "metricValues": [
                    {"value": "2", "applicable": True},
                    {"value": "1", "applicable": True},
                    {"value": "4", "applicable": True},
                ],
            }])

    first = collect_shop_day(
        1, "2026-10-10", Client(), "EBAY_FR", updated=10, database=database,
        include_orders=False, collected_at=moment, only_marketplace="EBAY_FR",
    )
    assert first["trafficCalls"] == 1
    assert calls == ["EBAY_FR"]
    assert first["trafficDays"][0]["status"] == "validated"
    assert first["trafficDays"][0]["requested"] == 2
    assert first["trafficDays"][0]["returned"] == 1
    assert first["trafficDays"][0]["absent"] == 1
    assert first["trafficDays"][0]["inferenceEligible"] is False
    second = collect_shop_day(
        1, "2026-10-10", Client(), "EBAY_FR", updated=11, database=database,
        include_orders=False, collected_at=moment, only_marketplace="EBAY_FR",
    )
    assert second["trafficCalls"] == 0
    assert len(calls) == 1
    with sqlite3.connect(database) as conn:
        rows = conn.execute(
            "SELECT day, ebayId, metric, value, quality FROM ebayListingDailyMetricsVertical ORDER BY day, ebayId, metric"
        ).fetchall()
    assert ("2026-10-09", "111", "impressions", "5", "observed") in rows
    assert ("2026-10-10", "111", "impressions", "2", "observed") in rows
    assert ("2026-10-10", "111", "total_impressions", "4", "observed") in rows
    assert ("2026-10-10", "222", "impressions", None, "missing") in rows
    assert ("2026-10-10", "222", "total_impressions", None, "missing") in rows
    page = list_shop_day_performance(1, day="2026-10-10", marketplace_id="EBAY_FR", database=database, now=moment)
    by_id = {row["ebayId"]: row for row in page["rows"]}
    assert by_id["111"]["impressions"]["label"] == "2"
    assert by_id["111"]["totalImpressions"]["label"] == "4"
    assert by_id["111"]["views"]["label"] == "1"
    assert by_id["111"]["impressions"]["quality"] == "observed"
    assert by_id["222"]["totalImpressions"]["label"] == "Manquant"
    old = list_shop_day_performance(1, day="2026-10-09", marketplace_id="EBAY_FR", database=database, now=moment)
    assert {row["ebayId"]: row for row in old["rows"]}["111"]["impressions"]["quality"] == "unconfirmed"
    month = listing_month_performance(1, "111", "2026-10", today="2026-10-11", database=database)
    by_day = {row["day"]: row for row in month["rows"]}
    assert by_day["2026-10-10"]["totalImpressions"]["label"] == "4"
    assert by_day["2026-10-10"]["impressions"]["label"] == "2"
    assert by_day["2026-10-09"]["impressions"]["label"] == "5"
    assert by_day["2026-10-09"]["impressions"]["quality"] == "unconfirmed"
    assert by_day["2026-10-09"]["totalImpressions"]["label"] != "5"


def test_daily_validated_complete_report_infers_only_absent_online_listing(tmp_path):
    from datetime import datetime, timezone

    from projects.seller_workspace.services.ebay.listing_start_time import START_TIME_SCHEMA
    from projects.seller_workspace.services.ebay.performance_collection import (
        TRAFFIC_METRICS,
        initialize_performance_collection,
        list_shop_day_performance,
        list_shop_period_performance,
    )

    database = _database(tmp_path)
    for ebay_id in ("111", "222"):
        upsert_discovered_listing(
            _observation(ebay_id=ebay_id, marketplace_id="EBAY_FR", currency="EUR"),
            observed_at=1,
            database=database,
        )
    initialize_performance_collection(database)
    with sqlite3.connect(database) as conn:
        conn.executescript(START_TIME_SCHEMA)
        conn.executemany(
            """INSERT INTO ebayListingStartTimes
                   (shopId, ebayId, marketplaceId, startTime, retrievedAt)
               VALUES (1, ?, 'EBAY_FR', '2026-10-01T00:00:00+02:00', 1)""",
            (("111",), ("222",)),
        )

    class Client:
        def get_json(self, path, params=None, marketplace_id=None):
            return {
                "startDate": "2026-10-09T22:00:00.000Z",
                "endDate": "2026-10-10T21:59:59.000Z",
                "lastUpdatedDate": "2026-10-10T22:00:00.000Z",
                "header": {"metrics": [{"key": key} for key in TRAFFIC_METRICS]},
                "records": [{
                    "dimensionValues": [{"value": "111"}],
                    "metricValues": [
                        {"value": "0", "applicable": True} for _key in TRAFFIC_METRICS
                    ],
                }],
            }

    moment = datetime(2026, 10, 11, 6, 20, tzinfo=timezone.utc)
    result = collect_shop_day(
        1, "2026-10-10", Client(), "EBAY_FR", updated=10, database=database,
        include_orders=False, collected_at=moment, only_marketplace="EBAY_FR",
    )
    day_result = result["trafficDays"][0]
    assert day_result["status"] == "validated"
    assert day_result["inferenceEligible"] is True
    assert day_result["inferredZeros"] == len(TRAFFIC_METRICS)
    assert day_result["unknownCells"] == 0
    assert day_result["incompleteBatches"] == 0

    with sqlite3.connect(database) as conn:
        inferred = conn.execute(
            """SELECT metric, value, quality
               FROM ebayListingDailyMetricsVertical
               WHERE ebayId='222' AND quality='inferred_zero' ORDER BY metric"""
        ).fetchall()
    assert len(inferred) == len(TRAFFIC_METRICS)
    assert all(value == "0" and quality == "inferred_zero" for _metric, value, quality in inferred)
    page = list_shop_day_performance(
        1, day="2026-10-10", marketplace_id="EBAY_FR", database=database, now=moment,
    )
    missing_row = {row["ebayId"]: row for row in page["rows"]}["222"]
    assert missing_row["impressions"]["label"] == "0"
    assert missing_row["impressions"]["quality"] == "inferred_zero"
    period = list_shop_period_performance(
        1,
        start_day="2026-10-10",
        end_day="2026-10-10",
        marketplace_id="EBAY_FR",
        database=database,
        now=moment,
    )
    period_row = {row["ebayId"]: row for row in period["rows"]}["222"]
    assert period_row["impressions"]["label"] == "0"
    assert period_row["impressions"]["quality"] == "inferred_zero"
    assert period_row["impressions"]["inferredZeroDays"] == 1


def test_daily_traffic_rejects_duplicate_or_unexpected_listing_rows(tmp_path):
    from datetime import datetime, timezone

    database = _database(tmp_path)
    upsert_discovered_listing(
        _observation(ebay_id="111", marketplace_id="EBAY_FR", currency="EUR"),
        observed_at=1,
        database=database,
    )
    moment = datetime(2026, 10, 11, 6, 20, tzinfo=timezone.utc)
    duplicate_row = {
        "dimensionValues": [{"value": "111"}],
        "metricValues": [
            {"value": "2", "applicable": True},
            {"value": "1", "applicable": True},
            {"value": "4", "applicable": True},
        ],
    }

    class Duplicate:
        def get_json(self, path, params=None, marketplace_id=None):
            return _final_traffic([duplicate_row, duplicate_row])

    result = collect_shop_day(
        1,
        "2026-10-10",
        Duplicate(),
        "EBAY_FR",
        updated=10,
        database=database,
        include_orders=False,
        collected_at=moment,
        only_marketplace="EBAY_FR",
    )

    assert result["traffic"] == 0
    assert result["trafficDays"][0]["status"] == "duplicate_listing"
    with sqlite3.connect(database) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM ebayListingDailyMetricsVertical "
            "WHERE metric IN ('impressions', 'total_impressions', 'views')"
        ).fetchone()[0] == 0
        assert conn.execute(
            "SELECT status FROM ebayListingTrafficDays"
        ).fetchone()[0] == "partial"
def test_daily_uk_is_planned_for_the_latest_completed_london_day(tmp_path):
    from datetime import datetime, timezone

    from projects.seller_workspace.services.ebay.ebay_api_quota import RateWindow, TrafficQuota
    from projects.seller_workspace.services.ebay.performance_collection import plan_daily_traffic

    database = _database(tmp_path)
    upsert_discovered_listing(
        _observation(ebay_id="333", marketplace_id="EBAY_GB", currency="GBP"),
        observed_at=1,
        database=database,
    )
    moment = datetime(2026, 10, 11, 6, 20, tzinfo=timezone.utc)
    quota = TrafficQuota(
        state="KNOWN",
        windows=(RateWindow(limit=100, remaining=100, reset_at="", window=86400),),
    )

    plan = plan_daily_traffic(
        1, "EBAY_GB", moment, quota=quota, reserve=20, database=database,
    )

    assert plan["action"] == "allow"
    assert plan["calls"] == 1
    assert plan["day"] == "2026-10-10"
    assert plan["dateRange"] == (
        "[2026-10-10T00:00:00.000+01:00..2026-10-10T23:59:59.000+01:00]"
    )
    assert plan["metrics"] == [
        "LISTING_IMPRESSION_TOTAL",
        "LISTING_VIEWS_TOTAL",
        "TOTAL_IMPRESSION_TOTAL",
        "LISTING_IMPRESSION_SEARCH_RESULTS_PAGE",
        "LISTING_IMPRESSION_STORE",
        "LISTING_VIEWS_SOURCE_DIRECT",
        "LISTING_VIEWS_SOURCE_OFF_EBAY",
        "LISTING_VIEWS_SOURCE_OTHER_EBAY",
        "LISTING_VIEWS_SOURCE_SEARCH_RESULTS_PAGE",
        "LISTING_VIEWS_SOURCE_STORE",
    ]


def test_open_report_and_rate_limit_do_not_invent_a_complete_day(tmp_path, monkeypatch):
    from datetime import datetime, timezone

    database = _database(tmp_path)
    upsert_discovered_listing(_observation(ebay_id="111", marketplace_id="EBAY_FR", currency="EUR"), observed_at=1, database=database)
    upsert_discovered_listing(_observation(ebay_id="222", marketplace_id="EBAY_FR", currency="EUR"), observed_at=1, database=database)
    moment = datetime(2026, 10, 11, 6, 20, tzinfo=timezone.utc)

    class Open:
        def get_json(self, path, params=None, marketplace_id=None):
            payload = _final_traffic([])
            payload["lastUpdatedDate"] = "2026-10-10T21:00:00.000Z"
            return payload

    opened = collect_shop_day(
        1, "2026-10-10", Open(), "EBAY_FR", updated=10, database=database,
        include_orders=False, collected_at=moment, only_marketplace="EBAY_FR",
    )
    assert opened["trafficCalls"] == 1
    assert opened["trafficDays"][0]["status"] == "report_open"
    with sqlite3.connect(database) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM ebayListingDailyMetricsVertical WHERE metric IN ('impressions', 'views', 'total_impressions')"
        ).fetchone()[0] == 0
        assert conn.execute("SELECT status FROM ebayListingTrafficDays").fetchone()[0] == "partial"
    monkeypatch.setattr("projects.seller_workspace.services.ebay.performance_collection.TRAFFIC_BATCH", 1)

    class Limited:
        def __init__(self):
            self.calls = 0

        def get_json(self, path, params=None, marketplace_id=None):
            self.calls += 1
            if self.calls == 1:
                return _final_traffic([])
            raise RuntimeError("HTTP 429")

    limited = Limited()
    stopped = collect_shop_day(
        1, "2026-10-10", limited, "EBAY_FR", updated=12, database=database,
        include_orders=False, collected_at=moment, only_marketplace="EBAY_FR",
    )
    assert limited.calls == 2
    assert stopped["rateLimited"] is True
    with sqlite3.connect(database) as conn:
        assert conn.execute(
            """SELECT COUNT(*) FROM ebayListingDailyMetricsVertical
               WHERE metric IN ('impressions', 'views', 'total_impressions') AND quality='observed'"""
        ).fetchone()[0] == 0
        assert conn.execute("SELECT status FROM ebayListingTrafficDays").fetchone()[0] == "partial"


def test_unfinished_daily_france_is_retried_without_opening_backfill(tmp_path, monkeypatch):
    from datetime import datetime, timezone

    from projects.seller_workspace.services.ebay.ebay_api_quota import RateWindow, TrafficQuota
    from projects.seller_workspace.services.ebay.performance_collection import (
        initialize_performance_collection,
        run_due_daily_traffic_retry,
        run_due_performance_retry,
    )

    database = _database(tmp_path)
    upsert_discovered_listing(
        _observation(ebay_id="111", marketplace_id="EBAY_FR", currency="EUR"), observed_at=1, database=database
    )
    moment = datetime(2026, 10, 12, 6, 20, tzinfo=timezone.utc)
    started = int(moment.timestamp())

    class Open:
        calls = 0

        def __init__(self, *args, **kwargs):
            pass

        def get_json(self, path, params=None, marketplace_id=None):
            Open.calls += 1
            return {
                "startDate": "2026-10-10T22:00:00.000Z",
                "endDate": "2026-10-11T21:59:59.000Z",
                "lastUpdatedDate": "2026-10-11T21:00:00.000Z",
                "header": {"metrics": []},
                "records": [],
            }

    monkeypatch.setattr("projects.seller_workspace.services.ebay.rest_client.EbayRestClient", Open)
    opened = collect_shop_day(
        1, "2026-10-11", Open(), "EBAY_FR", updated=started, database=database,
        include_orders=False, collected_at=moment, only_marketplace="EBAY_FR",
    )
    assert opened["trafficDays"][0]["status"] == "report_open"
    initialize_performance_collection(database)
    with sqlite3.connect(database) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM ebayListingDailyMetricsVertical WHERE metric='impressions'"
        ).fetchone()[0] == 0
        retry = conn.execute(
            "SELECT status, nextRetryAt FROM ebayListingDailyTrafficRetries WHERE marketplaceId='EBAY_FR'"
        ).fetchone()
        conn.execute(
            """INSERT INTO ebayListingPerformanceRetries
               (shopId, day, marketplaceId, attemptIndex, nextRetryAt, status, updated)
               VALUES (1, '2026-10-09', 'EBAY_FR', 1, ?, 'pending', ?)""",
            (started, started),
        )
        conn.execute(
            """INSERT INTO ebayListingDailyTrafficRetries
               (shopId, marketplaceId, day, attemptIndex, nextRetryAt, status, lastError, updated)
               VALUES (1, 'EBAY_DE', '2026-10-11', 0, ?, 'pending', '', ?)""",
            (started - 10, started),
        )
    assert retry[0] == "pending"
    assert int(retry[1]) == started + 60 * 60
    quota = TrafficQuota(state="KNOWN", windows=(RateWindow(limit=100, remaining=100, reset_at="", window=86400),))
    monkeypatch.setattr(
        "projects.seller_workspace.services.ebay.ebay_api_quota.read_traffic_quota",
        lambda **kwargs: quota,
    )
    monkeypatch.setattr(
        "projects.seller_workspace.services.ebay.performance_collection.traffic_daily_authorized",
        lambda marketplace_id: marketplace_id == "EBAY_FR",
    )
    early_calls = Open.calls
    german = run_due_daily_traffic_retry(now=started - 10, database=database)
    assert german["marketplaceId"] == "EBAY_DE"
    assert german["status"] == "skipped"
    assert german["calls"] == 0
    assert run_due_daily_traffic_retry(now=started + 60, database=database) is None
    first = run_due_daily_traffic_retry(now=started + 60 * 60, database=database)
    assert first["status"] == "rescheduled"
    assert first["role"] == "daily"
    assert first["calls"] == 1
    assert Open.calls == early_calls + 1
    assert run_due_daily_traffic_retry(now=started + 60 * 60 + 10, database=database) is None
    backfill = run_due_performance_retry(now=started + 60 * 60, database=database)
    assert backfill["status"] == "deferred"
    assert backfill["reason"] == "traffic backfill is not authorized for this marketplace"
    assert Open.calls == early_calls + 1

    class Ready:
        calls = 0

        def __init__(self, *args, **kwargs):
            pass

        def get_json(self, path, params=None, marketplace_id=None):
            Ready.calls += 1
            return {
                "startDate": "2026-10-10T22:00:00.000Z",
                "endDate": "2026-10-11T21:59:59.000Z",
                "lastUpdatedDate": "2026-10-11T22:00:00.000Z",
                "header": {"metrics": [
                    {"key": "LISTING_IMPRESSION_TOTAL"},
                    {"key": "LISTING_VIEWS_TOTAL"},
                    {"key": "TOTAL_IMPRESSION_TOTAL"},
                ]},
                "records": [{
                    "dimensionValues": [{"value": "111"}],
                    "metricValues": [
                        {"value": "3", "applicable": True},
                        {"value": "1", "applicable": True},
                        {"value": "8", "applicable": True},
                    ],
                }],
            }

    monkeypatch.setattr("projects.seller_workspace.services.ebay.rest_client.EbayRestClient", Ready)
    done = run_due_daily_traffic_retry(now=started + 60 * 60 + 3 * 60 * 60, database=database)
    assert done["status"] == "succeeded"
    assert Ready.calls == 1
    with sqlite3.connect(database) as conn:
        assert conn.execute(
            "SELECT status FROM ebayListingTrafficDays WHERE marketplaceId='EBAY_FR'"
        ).fetchone()[0] == "validated"
        assert conn.execute(
            "SELECT value, quality FROM ebayListingDailyMetricsVertical WHERE metric='impressions'"
        ).fetchone() == ("3", "observed")
        assert conn.execute(
            "SELECT status FROM ebayListingDailyTrafficRetries WHERE marketplaceId='EBAY_FR'"
        ).fetchone()[0] == "succeeded"
    short = TrafficQuota(state="KNOWN", windows=(RateWindow(limit=100, remaining=1, reset_at="", window=86400),))
    monkeypatch.setattr(
        "projects.seller_workspace.services.ebay.ebay_api_quota.read_traffic_quota",
        lambda **kwargs: short,
    )
    with sqlite3.connect(database) as conn:
        conn.execute(
            """INSERT INTO ebayListingDailyTrafficRetries
               (shopId, marketplaceId, day, attemptIndex, nextRetryAt, status, lastError, updated)
               VALUES (1, 'EBAY_FR', '2026-10-12', 0, ?, 'pending', '', ?)""",
            (started, started),
        )
    blocked = run_due_daily_traffic_retry(now=started + 1, database=database)
    assert blocked["status"] == "deferred"
    assert Ready.calls == 1


def test_pilot_promotion_changes_status_only(tmp_path):
    from projects.seller_workspace.services.ebay.performance_collection import (
        initialize_performance_collection,
        promote_pilot_traffic_day,
    )

    database = _database(tmp_path)
    initialize_performance_collection(database)
    with sqlite3.connect(database) as conn:
        conn.execute(
            """INSERT INTO ebayListingTrafficDays
               (shopId, marketplaceId, day, timeZone, periodStart, periodEnd,
                reportStart, reportEnd, lastUpdated, status, updated)
               VALUES (1, 'EBAY_FR', '2026-10-10', 'Europe/Paris',
                       '2026-10-10T00:00:00+02:00', '2026-10-11T00:00:00+02:00',
                       '2026-10-09T22:00:00.000Z', '2026-10-10T21:59:59.000Z',
                       '2026-10-11T07:30:50.152Z', 'pilot', 10)"""
        )
        _metric(conn, "111", "2026-10-10", "impressions", "2", source="ebay_analytics", updated=10)
        _metric(conn, "222", "2026-10-10", "impressions", None, "missing", source="ebay_analytics", updated=10)
        before = conn.execute(
            "SELECT ebayId, metric, value, quality FROM ebayListingDailyMetricsVertical ORDER BY ebayId"
        ).fetchall()
    promoted = promote_pilot_traffic_day(1, "EBAY_FR", "2026-10-10", now=20, database=database)
    assert promoted["promoted"] is True
    assert promoted["priorStatus"] == "pilot"
    with sqlite3.connect(database) as conn:
        status = conn.execute(
            "SELECT status, priorStatus, reportEnd FROM ebayListingTrafficDays"
        ).fetchone()
        after = conn.execute(
            "SELECT ebayId, metric, value, quality FROM ebayListingDailyMetricsVertical ORDER BY ebayId"
        ).fetchall()
    assert status[0] == "validated"
    assert status[1] == "pilot"
    assert status[2] == "2026-10-10T21:59:59.000Z"
    assert after == before
    refused = promote_pilot_traffic_day(1, "EBAY_DE", "2026-10-10", now=21, database=database)
    assert refused["promoted"] is False


def test_bounded_day_stays_out_of_the_validated_totals(tmp_path):
    from datetime import datetime, timezone

    from projects.seller_workspace.services.ebay.performance_collection import (
        initialize_performance_collection,
        list_shop_day_performance,
        listing_month_performance,
    )

    database = _database(tmp_path)
    upsert_discovered_listing(
        _observation(ebay_id="111", marketplace_id="EBAY_FR", currency="EUR"), observed_at=1, database=database
    )
    upsert_discovered_listing(
        _observation(ebay_id="222", marketplace_id="EBAY_DE", title="Tisch", currency="EUR"),
        observed_at=1,
        database=database,
    )
    initialize_performance_collection(database)
    with sqlite3.connect(database) as conn:
        for ebay_id, metric, value, updated in [
                ("111", "impressions", "8", 100),
                ("111", "views", "2", 100),
                ("222", "impressions", "3", 50),
                ("222", "views", "1", 50),
            ]:
            _metric(conn, ebay_id, "2026-10-09", metric, value, source="ebay_analytics", updated=updated)
        conn.executemany(
            """INSERT INTO ebayListingTrafficDays
               (shopId, marketplaceId, day, timeZone, periodStart, periodEnd, status, updated)
               VALUES (1, ?, '2026-10-09', ?, '', '', ?, 1)""",
            [
                ("EBAY_FR", "Europe/Paris", "bounded"),
                ("EBAY_DE", "Europe/Berlin", "validated"),
            ],
        )
        before = conn.execute(
            "SELECT ebayId, metric, value, quality, source, updated FROM ebayListingDailyMetricsVertical ORDER BY ebayId, metric"
        ).fetchall()
    moment = datetime(2026, 10, 12, 8, 0, tzinfo=timezone.utc)
    page = list_shop_day_performance(1, day="2026-10-09", database=database, now=moment)
    by_market = {card["marketplaceId"]: card for card in page["summary"]}
    french = by_market["EBAY_FR"]
    assert french["status"] == "pending"
    assert french["statusLabel"] == "Provenance mixte"
    assert french["mixedProvenance"] is True
    assert french["trafficReading"] == "bounded"
    assert by_market["EBAY_DE"]["status"] == "ready"
    assert page["aggregate"]["impressions"] == "3"
    assert page["aggregate"]["views"] == "1"
    assert page["aggregate"]["partial"] is True
    by_id = {row["ebayId"]: row for row in page["rows"]}
    assert by_id["111"]["impressions"]["quality"] == "unconfirmed"
    assert "Provenance mixte" in by_id["111"]["impressions"]["title"]
    assert by_id["111"]["impressions"]["label"] == "8"
    assert by_id["111"]["clickRate"]["label"] == "Non comparable"
    month = listing_month_performance(1, "111", "2026-10", today="2026-10-12", database=database)
    by_day = {row["day"]: row for row in month["rows"]}
    assert by_day["2026-10-09"]["statusLabel"] == "Provenance mixte"
    assert by_day["2026-10-09"]["impressions"]["quality"] == "unconfirmed"
    assert by_day["2026-10-09"]["clickRate"]["label"] == "Non comparable"
    assert month["totals"]["impressions"] == "0"
    assert month["coverageByMetric"]["impressions"]["unconfirmed"] >= 1
    assert month["coverageByMetric"]["impressions"]["observed"] == 0
    with sqlite3.connect(database) as conn:
        after = conn.execute(
            "SELECT ebayId, metric, value, quality, source, updated FROM ebayListingDailyMetricsVertical ORDER BY ebayId, metric"
        ).fetchall()
        status = conn.execute(
            "SELECT status FROM ebayListingTrafficDays WHERE marketplaceId='EBAY_FR'"
        ).fetchone()[0]
    assert after == before
    assert status == "bounded"


def test_existing_ad_files_import_without_creating_a_report(tmp_path):
    import json

    from projects.seller_workspace.services.ebay.performance_collection import (
        import_existing_ad_reports,
        listing_month_performance,
    )

    database = _database(tmp_path)
    upsert_discovered_listing(
        _observation(ebay_id="111", marketplace_id="EBAY_FR", currency="EUR"), observed_at=1, database=database
    )
    upsert_discovered_listing(
        _observation(ebay_id="222", marketplace_id="EBAY_DE", currency="EUR"), observed_at=1, database=database
    )
    upsert_discovered_listing(
        _observation(ebay_id="333", marketplace_id="EBAY_US", currency="USD"), observed_at=1, database=database
    )

    class Client:
        def __init__(self):
            self.created = False

        def get_report_task(self, marketplace_id, report_task_id):
            return {"reportTaskStatus": "SUCCESS", "reportId": f"{report_task_id}-file"}

        def download_ad_report(self, marketplace_id, report_id):
            if report_id == "empty-file":
                return b"listing_id\tcampaign_id\tad_fees\tchannels\n"
            if report_id == "fees-file":
                return b"listing_id\tcampaign_id\tad_fees\tchannels\n222\tc1\t1.50\tON_SITE\n"
            raise RuntimeError("HTTP 500 errorId 2003")

        def create_cps_listing_report(self, *args, **kwargs):
            self.created = True
            raise AssertionError("a new advertising report must not be created")

    with sqlite3.connect(database) as conn:
        conn.executemany(
            """INSERT INTO ebayListingAdReportTasks
               (shopId, day, marketplaceId, batchKey, reportTaskId, listingIdsJson, attemptIndex, status, lastError, updated)
               VALUES (?, ?, ?, ?, ?, ?, 5, 'exhausted', 'HTTP 500', 1)""",
            [
                (1, "2026-10-10", "EBAY_FR", "0", "empty", json.dumps(["111"])),
                (1, "2026-10-10", "EBAY_DE", "0", "fees", json.dumps(["222"])),
                (1, "2026-10-11", "EBAY_US", "0", "boom", json.dumps(["333"])),
            ],
        )
    client = Client()
    first = import_existing_ad_reports(1, client, database=database, now=50)
    second = import_existing_ad_reports(1, client, database=database, now=60)
    assert client.created is False
    assert len(first["recovered"]) == 2
    assert first["amount"] == "1.50"
    assert first["storedListings"] == 1
    assert len(first["failed"]) == 1
    assert first["failed"][0]["reportTaskId"] == "boom"
    assert second["recovered"] == []
    assert [item["reportTaskId"] for item in second["failed"]] == ["boom"]
    with sqlite3.connect(database) as conn:
        tasks = {
            (day, market): (status, error)
            for day, market, status, error in conn.execute(
                "SELECT day, marketplaceId, status, lastError FROM ebayListingAdReportTasks"
            )
        }
        fees = conn.execute(
            "SELECT ebayId, day, value, quality FROM ebayListingDailyMetricsVertical WHERE metric='ad_spend'"
        ).fetchall()
    assert tasks[("2026-10-10", "EBAY_FR")] == ("succeeded", "")
    assert tasks[("2026-10-10", "EBAY_DE")] == ("succeeded", "")
    assert tasks[("2026-10-11", "EBAY_US")][0] == "exhausted"
    assert fees == [("222", "2026-10-10", "1.50", "observed")]
    french = {row["day"]: row for row in listing_month_performance(1, "111", "2026-10", today="2026-10-12", database=database)["rows"]}
    german = {row["day"]: row for row in listing_month_performance(1, "222", "2026-10", today="2026-10-12", database=database)["rows"]}
    american = {row["day"]: row for row in listing_month_performance(1, "333", "2026-10", today="2026-10-12", database=database)["rows"]}
    assert french["2026-10-10"]["adSpend"]["label"] == "Collecté — 0 €"
    assert french["2026-10-10"]["adSpend"]["state"] == "collected"
    assert french["2026-10-09"]["adSpend"]["label"] == "Non collecté"
    assert german["2026-10-10"]["adSpend"]["label"] == "1.50"
    assert american["2026-10-11"]["adSpend"]["label"] == "Erreur"


def test_performance_opens_on_yesterdays_completed_french_day(tmp_path):
    from datetime import datetime, timezone

    database = _database(tmp_path)
    upsert_discovered_listing(
        _observation(ebay_id="111", marketplace_id="EBAY_FR"), observed_at=1, database=database
    )
    from projects.seller_workspace.services.ebay.performance_collection import (
        initialize_performance_collection,
        list_shop_day_performance,
    )

    initialize_performance_collection(database)
    with sqlite3.connect(database) as conn:
        _metric(conn, "111", "2026-10-14", "impressions", None, "missing")
        _metric(conn, "111", "2026-10-13", "impressions", None, "missing")
    evening = datetime(2026, 10, 14, 16, 58, tzinfo=timezone.utc)
    morning = datetime(2026, 10, 14, 4, 20, tzinfo=timezone.utc)
    assert list_shop_day_performance(1, database=database, now=evening)["day"] == "2026-10-13"
    assert list_shop_day_performance(1, database=database, now=morning)["day"] == "2026-10-13"
    assert list_shop_day_performance(1, day="2026-10-14", database=database, now=evening)["day"] == "2026-10-14"


def test_period_performance_aggregates_observed_days_and_scores_against_category(tmp_path, monkeypatch):
    from datetime import datetime, timezone

    from projects.seller_workspace.services.ebay import performance_collection
    from projects.seller_workspace.services.ebay.performance_collection import (
        initialize_performance_collection,
        list_shop_period_performance,
    )

    database = _database(tmp_path)
    for index in range(5):
        upsert_discovered_listing(
            _observation(
                ebay_id=str(100 + index),
                marketplace_id="EBAY_DE",
                currency="EUR",
                title=f"Product {index}",
                category_id="same-category",
                product_id=index + 1,
            ),
            observed_at=1,
            database=database,
        )
    initialize_performance_collection(database)
    with sqlite3.connect(database) as conn:
        conn.execute("CREATE TABLE products (id INTEGER PRIMARY KEY, price TEXT, url TEXT)")
        conn.executemany(
            "INSERT INTO products VALUES (?, ?, 'https://www.vevor.de/p_1')",
            [(index + 1, str(10 + index)) for index in range(5)],
        )
        conn.execute(
            "CREATE TABLE trackings (productId INTEGER, available INTEGER, created INTEGER, updated INTEGER)"
        )
        available_from = int(datetime(2026, 10, 13, tzinfo=timezone.utc).timestamp())
        available_through = int(datetime(2026, 10, 14, 23, 0, tzinfo=timezone.utc).timestamp())
        conn.executemany(
            "INSERT INTO trackings VALUES (?, 1, ?, ?)",
            [(index + 1, available_from, available_through) for index in range(5)],
        )
        for day in ("2026-10-13", "2026-10-14"):
            conn.execute(
                """INSERT INTO ebayListingTrafficDays
                   (shopId, marketplaceId, day, timeZone, periodStart, periodEnd, status, updated)
                   VALUES (1, 'EBAY_DE', ?, 'Europe/Berlin', '', '', 'validated', 1)""",
                (day,),
            )
            for index in range(5):
                impressions = (0, 2, 11, 20, 40)[index]
                for metric, value in (
                    ("impressions", str(impressions)),
                    ("total_impressions", str(index * 12)),
                    ("views", str(index)),
                    ("units_sold", "1" if index >= 3 else "0"),
                    ("units_net", "1" if index >= 3 else "0"),
                ):
                    _metric(conn, str(100 + index), day, metric, value)

    context_loads = []
    original_context = performance_collection._listing_eligibility_context

    def counted_context(conn, shop_id):
        context_loads.append(shop_id)
        return original_context(conn, shop_id)

    monkeypatch.setattr(performance_collection, "_listing_eligibility_context", counted_context)
    page = list_shop_period_performance(
        1,
        start_day="2026-10-13",
        end_day="2026-10-14",
        marketplace_id="EBAY_DE",
        limit=10,
        database=database,
    )

    assert page["period"] == {
        "startDay": "2026-10-13",
        "endDay": "2026-10-14",
        "dayCount": 2,
        "label": "2026-10-13–2026-10-14",
    }
    assert page["rows"][0]["impressions"]["label"] == "0"
    assert page["rows"][0]["imageUrl"] == "https://example.invalid/a.jpg"
    assert page["rows"][0]["supplierPrice"] == {"value": "10", "currency": "EUR"}
    assert page["rows"][0]["ebayPrice"] == {"value": "12.50", "currency": "EUR"}
    assert page["rows"][0]["impressions"]["observedDays"] == 2
    assert page["rows"][0]["diagnosticScore"]["state"] == "partial"
    assert page["rows"][0]["diagnosticScore"]["partialLabel"] == "Visibilité (score partiel)"
    assert page["rows"][0]["diagnosticScore"]["value"] == 0
    assert page["rows"][0]["diagnosticScore"]["cohort"] == "category"
    assert len(page["rows"][0]["diagnosticScore"]["components"]) == 2
    assert page["rows"][0]["performanceAdvice"]["ruleVersion"] == "performance-advisor-v1"
    assert len(page["rows"][0]["performanceAdvice"]["recommendationId"]) == 24
    assert page["adviceSummary"]["ruleVersion"] == "performance-advisor-v1"
    assert sum(page["adviceSummary"]["groups"].values()) == page["total"]
    assert context_loads == [1, 1]
    shorter = list_shop_period_performance(
        1,
        start_day="2026-10-14",
        end_day="2026-10-14",
        marketplace_id="EBAY_DE",
        limit=10,
        database=database,
    )
    by_id = {row["ebayId"]: row for row in page["rows"]}
    shorter_by_id = {row["ebayId"]: row for row in shorter["rows"]}
    assert shorter_by_id["100"]["impressions"]["observedDays"] == 1
    assert by_id["100"]["impressions"]["observedDays"] == 2
    assert shorter_by_id["100"]["diagnosticScore"] == by_id["100"]["diagnosticScore"]
    assert (
        shorter_by_id["100"]["performanceAdvice"]["code"]
        == by_id["100"]["performanceAdvice"]["code"]
    )
    with sqlite3.connect(database) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='ebayActivityEvents'"
        ).fetchone()[0] == 0

    def unexpected_recalculation(*_args, **_kwargs):
        raise AssertionError("pagination and sorting must reuse the period snapshot")

    monkeypatch.setattr(performance_collection, "_listings_eligible_for_days", unexpected_recalculation)

    descending = list_shop_period_performance(
        1,
        start_day="2026-10-13",
        end_day="2026-10-14",
        marketplace_id="EBAY_DE",
        sort_by="impressions",
        sort_direction="desc",
        limit=10,
        database=database,
    )
    assert descending["rows"][0]["ebayId"] == "104"
    assert descending["rows"][0]["impressions"]["label"] == "80"
    ascending = list_shop_period_performance(
        1,
        start_day="2026-10-13",
        end_day="2026-10-14",
        sort_by="impressions",
        sort_direction="asc",
        limit=10,
        database=database,
    )
    assert [row["ebayId"] for row in ascending["rows"][:3]] == ["100", "101", "102"]
    selected_group = ascending["rows"][0]["performanceAdvice"]["group"]
    filtered = list_shop_period_performance(
        1,
        start_day="2026-10-13",
        end_day="2026-10-14",
        advice_group=selected_group,
        limit=100,
        database=database,
    )
    assert filtered["rows"]
    assert all(row["performanceAdvice"]["group"] == selected_group for row in filtered["rows"])


def test_performance_advice_sort_orders_all_rows_by_priority_confidence_and_type():
    from projects.seller_workspace.services.ebay.performance_collection import _sort_performance_rows

    rows = [
        {
            "ebayId": "watch",
            "performanceAdvice": {"group": "watch", "confidence": "high", "actionable": False},
        },
        {
            "ebayId": "listing",
            "performanceAdvice": {"group": "listing", "confidence": "medium", "actionable": True},
        },
        {
            "ebayId": "price",
            "performanceAdvice": {"group": "price", "confidence": "high", "actionable": True},
        },
        {
            "ebayId": "missing",
            "performanceAdvice": {"group": "insufficient", "confidence": "none", "actionable": False},
        },
    ]

    assert [row["ebayId"] for row in _sort_performance_rows(rows, "advicePriority", "desc")] == [
        "price", "listing", "watch", "missing",
    ]
    assert [row["ebayId"] for row in _sort_performance_rows(rows, "adviceConfidence", "desc")][:2] == [
        "watch", "price",
    ]
    assert [row["ebayId"] for row in _sort_performance_rows(rows, "adviceType", "asc")] == [
        "price", "listing", "watch", "missing",
    ]


def test_period_performance_exposes_and_sorts_supplier_availability_rate(tmp_path):
    from datetime import datetime, timezone

    from projects.seller_workspace.services.ebay.performance_collection import (
        list_shop_period_performance,
    )

    database = _database(tmp_path)
    upsert_discovered_listing(
        _observation(ebay_id="111", marketplace_id="EBAY_DE", product_id=7),
        observed_at=1,
        database=database,
    )
    upsert_discovered_listing(
        _observation(ebay_id="222", marketplace_id="EBAY_DE", title="Always available", product_id=8),
        observed_at=1,
        database=database,
    )

    def stamp(day):
        return int(datetime.fromisoformat(day).replace(tzinfo=timezone.utc).timestamp())

    with sqlite3.connect(database) as conn:
        from projects.seller_workspace.services.ebay.listing_start_time import START_TIME_SCHEMA
        conn.executescript(START_TIME_SCHEMA)
        conn.executemany(
            """INSERT INTO ebayListingStartTimes
               (shopId, ebayId, marketplaceId, startTime, retrievedAt)
               VALUES (1, ?, 'EBAY_DE', '2026-09-01T00:00:00+02:00', 1)""",
            [("111",), ("222",)],
        )
        conn.execute(
            "CREATE TABLE trackings (productId INTEGER, available INTEGER, created INTEGER, updated INTEGER)"
        )
        conn.executemany(
            "INSERT INTO trackings VALUES (?, ?, ?, ?)",
            [
                (7, 1, stamp("2026-09-30"), stamp("2026-10-02")),
                (7, 0, stamp("2026-10-03"), stamp("2026-10-04")),
                (8, 1, stamp("2026-09-29"), stamp("2026-10-04")),
            ],
        )

    page = list_shop_period_performance(
        1,
        start_day="2026-10-01",
        end_day="2026-10-04",
        marketplace_id="EBAY_DE",
        sort_by="availabilityRate",
        sort_direction="desc",
        database=database,
        now=datetime(2026, 10, 6, tzinfo=timezone.utc),
    )

    assert [row["ebayId"] for row in page["rows"]] == ["222", "111"]
    by_id = {row["ebayId"]: row["availabilityRate"] for row in page["rows"]}
    assert by_id["222"]["label"] == "100 %"
    assert by_id["222"]["availableDays"] == 3
    assert by_id["111"]["label"] == "50 %"
    assert by_id["111"]["availableDays"] == 1
    assert by_id["111"]["knownDays"] == 2
    assert by_id["111"]["eligibleDays"] == 4
    assert by_id["111"]["partial"] is True


def test_skipped_traffic_is_not_recorded_as_a_timezone_error(tmp_path):
    database = _database(tmp_path)
    now = int(time.time())

    class Client:
        def get_json(self, *args, **kwargs):
            raise AssertionError("the order pass must not call eBay")

    result = collect_shop_day(
        1,
        "2026-10-13",
        Client(),
        "EBAY_FR",
        updated=now,
        database=database,
        include_traffic=False,
        include_orders=False,
    )
    assert result["trafficHeld"] is False
    assert result["trafficOmitted"] is True
    assert result["trafficCalls"] == 0
    outcome = finish_performance_collection(
        1,
        "2026-10-13",
        "EBAY_FR",
        result["errors"],
        summary=result,
        now=now,
        database=database,
    )
    assert outcome["status"] == "succeeded"
    assert outcome["kind"] == "orders"
    assert outcome["callCount"] == 0
    with sqlite3.connect(database) as conn:
        retry = conn.execute(
            "SELECT status, lastError, callCount FROM ebayListingPerformanceRetries"
        ).fetchone()
        event = conn.execute("SELECT title, outcome FROM ebayActivityEvents").fetchone()
    assert retry == ("succeeded", "", 0)
    assert event == ("Commandes du jour enregistrées", "success")


def test_daily_ad_reports_stay_on_france_and_germany(tmp_path):
    database = _database(tmp_path)
    for ebay_id, market in (("111", "EBAY_FR"), ("222", "EBAY_DE"), ("333", "EBAY_US")):
        upsert_discovered_listing(
            _observation(ebay_id=ebay_id, marketplace_id=market),
            observed_at=1,
            database=database,
        )

    class Client:
        def __init__(self):
            self.created = []

        def create_cps_listing_report(self, marketplace_id, day, listing_ids):
            self.created.append((marketplace_id, day, list(listing_ids)))
            return f"task-{marketplace_id}"

        def get_report_task(self, marketplace_id, task_id):
            return {"reportTaskStatus": "PENDING"}

    client = Client()
    result = collect_ad_spend(
        1, "2026-10-13", client, "EBAY_FR", updated=int(time.time()), database=database
    )
    assert result["errors"] == []
    assert client.created == [
        ("EBAY_FR", "2026-10-13", ["111"]),
        ("EBAY_DE", "2026-10-13", ["222"]),
    ]
    with sqlite3.connect(database) as conn:
        markets = [
            row[0]
            for row in conn.execute("SELECT marketplaceId FROM ebayListingAdReportTasks ORDER BY marketplaceId")
        ]
        events = conn.execute(
            "SELECT marketplaceId, outcome, title FROM ebayActivityEvents ORDER BY marketplaceId"
        ).fetchall()
    assert markets == ["EBAY_DE", "EBAY_FR"]
    assert events == [
        ("EBAY_DE", "pending", "Rapport publicitaire demandé"),
        ("EBAY_FR", "pending", "Rapport publicitaire demandé"),
    ]


def test_missing_traffic_stays_missing_even_when_the_listing_existed(tmp_path):
    from datetime import datetime, timezone

    from projects.seller_workspace.services.ebay.listing_start_time import START_TIME_SCHEMA
    from projects.seller_workspace.services.ebay.performance_collection import (
        initialize_performance_collection,
        list_shop_day_performance,
        listing_month_performance,
    )

    database = _database(tmp_path)
    for ebay_id in ("111", "222", "333"):
        upsert_discovered_listing(
            _observation(ebay_id=ebay_id, marketplace_id="EBAY_DE", currency="EUR"),
            observed_at=1,
            database=database,
        )
    initialize_performance_collection(database)
    with sqlite3.connect(database) as conn:
        conn.executescript(START_TIME_SCHEMA)
        conn.execute(
            """INSERT INTO ebayListingStartTimes
               (shopId, ebayId, marketplaceId, startTime, retrievedAt)
               VALUES (1, '333', 'EBAY_DE', '2026-10-01T10:00:00+02:00', 1)"""
        )
        for ebay_id, metric_day, metric, value in [
                ("111", "2026-10-12", "impressions", "0"),
                ("111", "2026-10-12", "total_impressions", "3"),
                ("111", "2026-10-12", "views", "0"),
            ]:
            _metric(conn, ebay_id, metric_day, metric, value, source="ebay_analytics")
        for ebay_id, metric in [
                (ebay_id, metric)
                for ebay_id in ("111", "333")
                for metric in ("impressions", "total_impressions", "views")
            ]:
            _metric(conn, ebay_id, "2026-10-13", metric, None, "missing", source="ebay_analytics")
        conn.execute(
            """INSERT INTO ebayListingTrafficDays (
                   shopId, marketplaceId, day, timeZone, periodStart, periodEnd, status, updated
               ) VALUES (1, 'EBAY_DE', '2026-10-13', 'Europe/Berlin', '', '', 'validated', 1)"""
        )
    moment = datetime(2026, 10, 14, 16, 0, tzinfo=timezone.utc)
    page = list_shop_day_performance(1, day="2026-10-13", marketplace_id="EBAY_DE", database=database, now=moment)
    by_id = {row["ebayId"]: row for row in page["rows"]}
    for ebay_id in ("111", "333"):
        assert by_id[ebay_id]["impressions"]["label"] == "Manquant"
        assert by_id[ebay_id]["totalImpressions"]["label"] == "Manquant"
        assert by_id[ebay_id]["views"]["label"] == "Manquant"
    assert by_id["222"]["impressions"]["label"] == "Manquant"
    assert by_id["222"]["views"]["label"] == "Manquant"
    assert by_id["111"]["clickRate"]["label"] == "Manquant"
    card = page["summary"][0]
    assert card["impressionsObserved"] == 0
    assert card["impressionsMissing"] == 3
    assert card["impressions"] is None
    month = listing_month_performance(1, "111", "2026-10", today="2026-10-14", database=database)
    by_day = {row["day"]: row for row in month["rows"]}
    assert by_day["2026-10-12"]["impressions"]["label"] == "0"
    assert by_day["2026-10-13"]["impressions"]["label"] == "Manquant"
    assert by_day["2026-10-13"]["views"]["label"] == "Manquant"
