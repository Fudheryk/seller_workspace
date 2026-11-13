import sqlite3
from datetime import datetime, timezone

from projects.seller_workspace.services.ebay.performance_collection import (
    collect_germany_pilot_lot,
    enabled_performance_shop_ids,
    initialize_performance_collection,
    plan_daily_traffic,
    record_traffic_audit,
    schedule_daily_traffic_retry,
    watch_missed_daily_traffic,
)
from projects.seller_workspace.services.ebay.ebay_api_quota import RateWindow, TrafficQuota
from projects.seller_workspace.tests.sqlite_test_support import store_daily_metric


def _database(tmp_path):
    path = tmp_path / "audit.db"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE shops (id INTEGER PRIMARY KEY)")
        conn.execute("INSERT INTO shops VALUES (1)")
        conn.execute(
            """CREATE TABLE ebayDiscoveredListings (
                shopId INTEGER, ebayId TEXT, marketplaceId TEXT, remoteState TEXT, created INTEGER
            )"""
        )
    return path


def test_enabled_performance_shops_match_the_daily_collector(tmp_path):
    database = _database(tmp_path)
    with sqlite3.connect(database) as conn:
        conn.execute(
            "CREATE TABLE shopEbayAccounts (shopId INTEGER PRIMARY KEY, enabled INTEGER NOT NULL)"
        )
        conn.executemany(
            "INSERT INTO shopEbayAccounts VALUES (?, ?)",
            ((11, 1), (1, 1), (7, 0)),
        )

    assert enabled_performance_shop_ids(database) == [1, 11]


def _events(database):
    with sqlite3.connect(database) as conn:
        return conn.execute(
            "SELECT marketplaceId, subjectId, action, outcome, title FROM ebayActivityEvents ORDER BY id"
        ).fetchall()


def test_missed_france_day_is_detected_without_the_cron_and_then_closed(tmp_path):
    database = _database(tmp_path)
    initialize_performance_collection(database)
    with sqlite3.connect(database) as conn:
        conn.executemany(
            "INSERT INTO ebayDiscoveredListings VALUES (1, ?, ?, 'active', 1)",
            (("111", "EBAY_DE"), ("222", "EBAY_FR")),
        )
    early = datetime(2026, 10, 11, 4, 0, tzinfo=timezone.utc)
    assert watch_missed_daily_traffic(early, database=database)["opened"] == []
    late = datetime(2026, 10, 11, 6, 30, tzinfo=timezone.utc)
    first = watch_missed_daily_traffic(late, database=database)
    second = watch_missed_daily_traffic(late, database=database)
    assert first["opened"] == ["2026-10-10", "2026-10-10"]
    assert second["opened"] == ["2026-10-10", "2026-10-10"]
    assert _events(database) == [
        ("EBAY_DE", "2026-10-10", "daily_traffic_missed", "error", "Journée EBAY_DE non collectée"),
        ("EBAY_FR", "2026-10-10", "daily_traffic_missed", "error", "Journée EBAY_FR non collectée"),
    ]
    with sqlite3.connect(database) as conn:
        conn.execute(
            """INSERT INTO ebayListingPerformanceRetries
               (shopId, day, marketplaceId, attemptIndex, callCount, status, lastError, updated)
               VALUES (1, '2026-10-10', 'EBAY_FR', 1, 1, 'pending',
                       'traffic EBAY_DE: HTTP 429', 1)"""
        )
        conn.execute(
            """INSERT INTO ebayListingTrafficDays
               (shopId, marketplaceId, day, timeZone, periodStart, periodEnd, status, updated)
               VALUES (1, 'EBAY_FR', '2026-10-10', 'Europe/Paris', '', '', 'validated', 2)"""
        )
    closed = watch_missed_daily_traffic(late, database=database)
    assert closed["opened"] == ["2026-10-10"]
    french = [row for row in _events(database) if row[0] == "EBAY_FR"]
    assert french[0][3] == "success"
    assert french[0][4].startswith("Alerte close")
    assert [row for row in _events(database) if row[0] == "EBAY_DE"] == [(
        "EBAY_DE", "2026-10-10", "daily_traffic_missed", "error", "Journée EBAY_DE non collectée",
    )]


def test_bounded_history_does_not_open_a_missed_alert(tmp_path):
    database = _database(tmp_path)
    initialize_performance_collection(database)
    with sqlite3.connect(database) as conn:
        conn.executemany(
            "INSERT INTO ebayDiscoveredListings VALUES (1, ?, ?, 'active', 1)",
            (("111", "EBAY_DE"), ("222", "EBAY_FR")),
        )
        conn.execute(
            """INSERT INTO ebayListingTrafficDays
               (shopId, marketplaceId, day, timeZone, periodStart, periodEnd, status, updated)
                   VALUES (1, 'EBAY_FR', '2026-10-10', 'Europe/Paris', '', '', 'bounded', 2),
                          (1, 'EBAY_DE', '2026-10-10', 'Europe/Berlin', '', '', 'unconfirmed', 2)"""
        )
    late = datetime(2026, 10, 11, 6, 30, tzinfo=timezone.utc)
    assert watch_missed_daily_traffic(late, database=database)["opened"] == []
    assert _events(database) == []


def test_open_report_with_a_scheduled_retry_is_not_a_missed_day(tmp_path):
    database = _database(tmp_path)
    initialize_performance_collection(database)
    with sqlite3.connect(database) as conn:
        conn.execute(
            "INSERT INTO ebayDiscoveredListings VALUES (1, '111', 'EBAY_DE', 'active', 1)"
        )
        conn.execute(
            """INSERT INTO ebayListingTrafficDays
               (shopId, marketplaceId, day, timeZone, periodStart, periodEnd, status, updated)
               VALUES (1, 'EBAY_DE', '2026-10-10', 'Europe/Berlin', '', '', 'partial', 2)"""
        )
        conn.execute(
            """INSERT INTO ebayListingDailyTrafficRetries
               (shopId, marketplaceId, day, attemptIndex, nextRetryAt, status, lastError, updated)
               VALUES (1, 'EBAY_DE', '2026-10-10', 1, ?, 'pending', 'report not final', 2)""",
            (int(datetime(2026, 10, 11, 9, 20, tzinfo=timezone.utc).timestamp()),),
        )
    record_traffic_audit(
        1, "EBAY_DE", "2026-10-10", "missed",
        title="Journée EBAY_DE non collectée",
        details={"status": "missing"},
        database=database,
    )
    late = datetime(2026, 10, 11, 6, 30, tzinfo=timezone.utc)
    watched = watch_missed_daily_traffic(late, database=database)
    assert watched["opened"] == []
    assert watched["closed"] == ["2026-10-10"]
    assert _events(database) == []


def test_quota_alert_is_deduplicated_and_can_be_closed(tmp_path):
    database = _database(tmp_path)
    record_traffic_audit(
        1, "EBAY_FR", "2026-10-10", "quota",
        title="Quota insuffisant avant le relevé quotidien",
        details={"status": "defer"},
        database=database,
    )
    record_traffic_audit(
        1, "EBAY_FR", "2026-10-10", "quota",
        title="Quota insuffisant avant le relevé quotidien",
        details={"status": "defer"},
        database=database,
    )
    assert len(_events(database)) == 1
    from projects.seller_workspace.services.ebay.performance_collection import close_traffic_audit
    close_traffic_audit(1, "EBAY_FR", "2026-10-10", "quota", database=database)
    row = _events(database)[0]
    assert row[3] == "success"
    assert row[4].startswith("Alerte close")


def test_daily_run_consumes_its_share_of_the_reserved_pool(tmp_path):
    database = _database(tmp_path)
    initialize_performance_collection(database)
    with sqlite3.connect(database) as conn:
        conn.execute(
            "INSERT INTO ebayDiscoveredListings VALUES (1, '111', 'EBAY_FR', 'active', 1)"
        )
    quota = TrafficQuota(
        state="KNOWN",
        windows=(RateWindow(limit=100, remaining=20, reset_at="", window=86400),),
    )
    moment = datetime(2026, 10, 11, 6, 20, tzinfo=timezone.utc)

    plan = plan_daily_traffic(
        1, "EBAY_FR", moment, quota=quota, reserve=20, database=database,
    )

    assert plan["action"] == "allow"
    assert plan["calls"] == 1
    assert plan["reserveAfter"] == 19


def test_deferred_daily_run_is_scheduled_for_automatic_retry(tmp_path):
    database = _database(tmp_path)
    initialize_performance_collection(database)
    started = int(datetime(2026, 10, 11, 6, 20, tzinfo=timezone.utc).timestamp())

    schedule_daily_traffic_retry(
        11, "EBAY_GB", "2026-10-10", updated=started, database=database,
    )

    with sqlite3.connect(database) as conn:
        retry = conn.execute(
            """SELECT attemptIndex, nextRetryAt, status, lastError
                 FROM ebayListingDailyTrafficRetries
                WHERE shopId=11 AND marketplaceId='EBAY_GB' AND day='2026-10-10'"""
        ).fetchone()
    assert retry == (0, started + 60 * 60, "pending", "")


def test_germany_lot_stays_partial_and_keeps_france_rows(tmp_path):
    database = _database(tmp_path)
    initialize_performance_collection(database)
    with sqlite3.connect(database) as conn:
        conn.executemany(
            "INSERT INTO ebayDiscoveredListings VALUES (1, ?, ?, 'active', 1)",
            [(str(1000 + index), "EBAY_DE") for index in range(400)]
            + [("111", "EBAY_FR")],
        )
        store_daily_metric(
            conn, "111", "2026-10-10", "impressions", "7",
            source="ebay_analytics", updated=5,
        )

    class Client:
        def __init__(self):
            self.calls = 0

        def get_json(self, path, params=None, marketplace_id=None):
            assert marketplace_id == "EBAY_DE"
            self.calls += 1
            return {
                "startDate": "2026-10-09T22:00:00.000Z",
                "endDate": "2026-10-10T21:59:59.000Z",
                "lastUpdatedDate": "2026-10-10T22:00:01.000Z",
                "header": {"metrics": [
                    {"key": "LISTING_IMPRESSION_TOTAL"},
                    {"key": "LISTING_VIEWS_TOTAL"},
                    {"key": "TOTAL_IMPRESSION_TOTAL"},
                ]},
                "records": [{
                    "dimensionValues": [{"value": "1000"}],
                    "metricValues": [
                        {"value": "0", "applicable": True},
                        {"value": "2", "applicable": True},
                        {"value": "3", "applicable": True},
                    ],
                }],
            }

    client = Client()
    result = collect_germany_pilot_lot(1, client, 1, updated=20, database=database)
    assert client.calls == 1
    assert result["stopped"] == "completed"
    assert result["status"] == "partial"
    assert result["validated"] is False
    assert result["requested"] == 200
    assert result["returned"] == 1
    assert result["absent"] == 199
    assert result["observedZeros"] == 1
    with sqlite3.connect(database) as conn:
        status = conn.execute(
            "SELECT status FROM ebayListingTrafficDays WHERE marketplaceId='EBAY_DE'"
        ).fetchone()[0]
        french = conn.execute(
            "SELECT value FROM ebayListingDailyMetricsVertical WHERE ebayId='111'"
        ).fetchone()[0]
    assert status == "partial"
    assert french == "7"

    class Limited:
        def get_json(self, path, params=None, marketplace_id=None):
            raise AssertionError("lot 2 must not be called from lot 1")

    refused = collect_germany_pilot_lot(1, Limited(), 3, updated=21, database=database)
    assert refused["calls"] == 0


def test_germany_day_archive_is_idempotent_and_a_divergence_keeps_both_values(tmp_path):
    database = _database(tmp_path)
    initialize_performance_collection(database)
    with sqlite3.connect(database) as conn:
        conn.execute(
            "CREATE TABLE ebayListingHistory (shopId INTEGER, ebayId TEXT, marketplaceId TEXT)"
        )
        conn.executemany(
            "INSERT INTO ebayDiscoveredListings VALUES (1, ?, ?, 'active', 1)",
            [("10", "EBAY_DE"), ("11", "EBAY_FR"), ("12", "EBAY_US")],
        )
        for ebay_id, value in [("10", "0"), ("11", "7"), ("12", "8")]:
            store_daily_metric(
                conn, ebay_id, "2026-10-09", "impressions", value,
                source="ebay_analytics", updated=5,
            )
    from projects.seller_workspace.services.ebay.performance_collection import (
        _merge_germany_historical_rows,
        archive_germany_day_observations,
    )

    first = archive_germany_day_observations(1, "2026-10-09", archived_at=300, database=database)
    second = archive_germany_day_observations(1, "2026-10-09", archived_at=400, database=database)
    assert first["inserted"] == 1
    assert first["candidates"] == 1
    assert second["inserted"] == 0
    assert second["alreadyArchived"] == 1
    merged = _merge_germany_historical_rows(
        1,
        "2026-10-09",
        [(1, "10", "2026-10-09", "impressions", "4", "observed", "ebay_analytics", 50)],
        updated=50,
        database=database,
    )
    assert merged["preserved"] == 1
    assert merged["divergences"][0]["kind"] == "different_value"
    with sqlite3.connect(database) as conn:
        current = conn.execute(
            "SELECT value, updated FROM ebayListingDailyMetricsVertical WHERE ebayId='10'"
        ).fetchone()
        archived = conn.execute(
            """SELECT marketplaceId, ebayId, value, observedAt
               FROM ebayListingTrafficObservationArchive ORDER BY observedAt"""
        ).fetchall()
        french = conn.execute(
            "SELECT value FROM ebayListingDailyMetricsVertical WHERE ebayId='11'"
        ).fetchone()[0]
    assert current == ("0", 5)
    assert archived == [("EBAY_DE", "10", "0", 5), ("EBAY_DE", "10", "4", 50)]
    assert french == "7"


def test_october9_reconciliation_refuses_a_different_day_and_restore_returns_the_archive(tmp_path, monkeypatch):
    database = _database(tmp_path)
    initialize_performance_collection(database)
    from projects.seller_workspace.services.ebay.performance_collection import (
        BERLIN_OCTOBER9_COLLECTION,
        BERLIN_OCTOBER9_STAMP,
        reconcile_germany_october9_to_berlin,
        restore_germany_october9_before_berlin_switch,
    )

    monkeypatch.setattr(
        "projects.seller_workspace.services.ebay.performance_collection.select_germany_historical_ids",
        lambda *_args, **_kwargs: {"listingIds": ["10"]},
    )
    with sqlite3.connect(database) as conn:
        conn.execute(
            """INSERT INTO ebayListingTrafficDays
               (shopId, marketplaceId, day, timeZone, periodStart, periodEnd, status, updated)
               VALUES (1, 'EBAY_DE', '2026-10-09', 'Europe/Berlin', '', '', 'bounded', 1)"""
        )
        store_daily_metric(
            conn, "10", "2026-10-09", "impressions", "8",
            source="ebay_analytics", updated=5,
        )
        store_daily_metric(
            conn, "11", "2026-10-09", "impressions", "7",
            source="ebay_analytics", updated=5,
        )
    refused = reconcile_germany_october9_to_berlin(database=database, execute=True)
    assert refused["stopped"] == "incomplete"
    with sqlite3.connect(database) as conn:
        assert conn.execute("SELECT value FROM ebayListingDailyMetricsVertical WHERE ebayId='10'").fetchone()[0] == "8"
        store_daily_metric(
            conn, "10", "2026-10-09", "views", "1",
            source="ebay_analytics", updated=BERLIN_OCTOBER9_STAMP,
        )
        store_daily_metric(
            conn, "10", "2026-10-09", "total_impressions", None,
            quality="missing", source="ebay_analytics", updated=5,
        )
        conn.execute(
            """INSERT INTO ebayListingTrafficObservationArchive
               (shopId, marketplaceId, ebayId, day, metric, value, quality, source, observedAt, collectionId, archivedAt)
               VALUES (1, 'EBAY_DE', '10', '2026-10-09', 'impressions', '8', 'observed', 'ebay_analytics', 5, '', 1)"""
        )
    still_refused = reconcile_germany_october9_to_berlin(database=database, execute=True)
    assert still_refused["stopped"] == "fingerprint"
    with sqlite3.connect(database) as conn:
        store_daily_metric(
            conn, "10", "2026-10-09", "impressions", None,
            quality="missing", source="ebay_analytics",
            updated=BERLIN_OCTOBER9_STAMP,
        )
    restored = restore_germany_october9_before_berlin_switch(database=database, listing_ids=["10"])
    with sqlite3.connect(database) as conn:
        impressions = conn.execute(
            "SELECT value, quality, updated FROM ebayListingDailyMetricsVertical WHERE ebayId='10' AND metric='impressions'"
        ).fetchone()
        status = conn.execute(
            "SELECT status FROM ebayListingTrafficDays WHERE marketplaceId='EBAY_DE'"
        ).fetchone()[0]
        french = conn.execute("SELECT value FROM ebayListingDailyMetricsVertical WHERE ebayId='11'").fetchone()[0]
        archives = conn.execute(
            "SELECT collectionId FROM ebayListingTrafficObservationArchive"
        ).fetchall()
    assert restored["restored"] == 1
    assert impressions == ("8", "observed", 5)
    assert status == "bounded"
    assert french == "7"
    assert archives == [("",)]
    assert BERLIN_OCTOBER9_COLLECTION
