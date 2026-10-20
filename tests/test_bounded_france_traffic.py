import sqlite3

from projects.seller_workspace.services.ebay.ebay_api_quota import RateWindow, TrafficQuota
from projects.seller_workspace.services.ebay.marketplace_calendar import (
    LOCAL_TRAFFIC_RANGE_VALIDATED,
    TRAFFIC_BACKFILL_AUTHORIZED,
    TRAFFIC_DAILY_AUTHORIZED,
    traffic_report_matches_requested_day,
)
from projects.seller_workspace.services.ebay.performance_collection import (
    FRANCE_BOUNDED_BACKFILL_DAYS,
    NEXT_FRANCE_BACKFILL_DAYS,
    collect_bounded_france_traffic,
    SEPTEMBER_FRANCE_BACKFILL_DAYS,
    describe_next_france_backfill,
    describe_september_france_backfill,
    initialize_performance_collection,
    reconcile_validated_france_retries,
)


def _quota(remaining: int) -> TrafficQuota:
    return TrafficQuota(
        state="KNOWN",
        windows=(RateWindow(limit=100, remaining=remaining, reset_at="2026-10-12T07:00:00.000Z", window=86400),),
    )


def _payload(day_start: str, day_end: str, updated: str, records: list[dict]) -> dict:
    return {
        "startDate": day_start,
        "endDate": day_end,
        "lastUpdatedDate": updated,
        "header": {"metrics": [
            {"key": "LISTING_IMPRESSION_TOTAL"},
            {"key": "LISTING_VIEWS_TOTAL"},
            {"key": "TOTAL_IMPRESSION_TOTAL"},
        ]},
        "records": records,
    }


def _record(ebay_id: str, impressions: str, views: str, total: str) -> dict:
    return {
        "dimensionValues": [{"value": ebay_id}],
        "metricValues": [
            {"value": impressions, "applicable": True},
            {"value": views, "applicable": True},
            {"value": total, "applicable": True},
        ],
    }


class Client:
    def __init__(self, payloads):
        self.payloads = list(payloads)
        self.calls = []

    def get_json(self, path, params=None, marketplace_id=None):
        self.calls.append((path, marketplace_id, params))
        return self.payloads.pop(0)


def _final(records):
    return _payload(
        "2026-10-07T22:00:00.000Z",
        "2026-10-08T21:59:59.000Z",
        "2026-10-09T08:00:00.000Z",
        records,
    )


def test_paris_window_must_match_the_requested_civil_day():
    payload = _final([_record("111", "2", "1", "4")])
    assert traffic_report_matches_requested_day(payload, "EBAY_FR", "2026-10-08") is True
    assert traffic_report_matches_requested_day(payload, "EBAY_FR", "2026-10-09") is False
    assert traffic_report_matches_requested_day(payload, "EBAY_DE", "2026-10-08") is True


def test_other_days_or_another_budget_make_no_call(tmp_path, monkeypatch):
    database = tmp_path / "bounded.db"
    client = Client([])
    monkeypatch.setattr(
        "projects.seller_workspace.services.ebay.performance_collection.active_listing_ids",
        lambda shop_id, database: [("111", "EBAY_FR")],
    )

    refused = collect_bounded_france_traffic(
        1, client, updated=10, database=database, days=("2026-10-09",),
    )

    assert refused["stopped"] == "refused"
    assert refused["calls"] == 0
    assert client.calls == []
    assert TRAFFIC_BACKFILL_AUTHORIZED == frozenset()
    assert TRAFFIC_DAILY_AUTHORIZED == frozenset({"EBAY_FR", "EBAY_DE"})
    assert LOCAL_TRAFFIC_RANGE_VALIDATED is False


def test_bounded_france_fills_gaps_and_keeps_observed_history(tmp_path, monkeypatch):
    database = tmp_path / "bounded.db"
    initialize_performance_collection(database)
    with sqlite3.connect(database) as conn:
        conn.execute(
            """
            INSERT INTO ebayListingMetricDays
                (shopId, ebayId, day, metric, value, quality, source, updated)
            VALUES (1, '111', '2026-10-09', 'impressions', '5', 'observed', 'ebay_analytics', 111)
            """
        )
        conn.execute(
            """
            INSERT INTO ebayListingPerformanceRetries
                (shopId, day, marketplaceId, attemptIndex, nextRetryAt, status, updated)
            VALUES (1, '2026-09-10', 'EBAY_DE', 1, 10, 'pending', 10)
            """
        )
    monkeypatch.setattr(
        "projects.seller_workspace.services.ebay.performance_collection.active_listing_ids",
        lambda shop_id, database: [("111", "EBAY_FR"), ("222", "EBAY_DE")],
    )
    days = {
        "2026-10-09": ("2026-10-08T22:00:00.000Z", "2026-10-09T21:59:59.000Z", "2026-10-10T08:00:00.000Z"),
        "2026-10-08": ("2026-10-07T22:00:00.000Z", "2026-10-08T21:59:59.000Z", "2026-10-09T08:00:00.000Z"),
        "2026-10-07": ("2026-10-06T22:00:00.000Z", "2026-10-07T21:59:59.000Z", "2026-10-08T08:00:00.000Z"),
        "2026-10-06": ("2026-10-05T22:00:00.000Z", "2026-10-06T21:59:59.000Z", "2026-10-07T08:00:00.000Z"),
        "2026-10-05": ("2026-10-04T22:00:00.000Z", "2026-10-05T21:59:59.000Z", "2026-10-06T08:00:00.000Z"),
    }
    client = Client([
        _payload(*days[day], [_record("111", "9", "1", "4")])
        for day in FRANCE_BOUNDED_BACKFILL_DAYS
    ])

    result = collect_bounded_france_traffic(
        1, client, updated=50, database=database, quota_reader=lambda: _quota(100),
    )

    assert result["stopped"] == "completed"
    assert result["calls"] == 5
    assert [day["status"] for day in result["days"]] == ["bounded", "validated", "validated", "validated", "validated"]
    assert all(call[1] == "EBAY_FR" for call in client.calls)
    assert all("EBAY_DE" not in str(call[2]) for call in client.calls)
    with sqlite3.connect(database) as conn:
        kept = conn.execute(
            """
            SELECT value, quality, source, updated FROM ebayListingMetricDays
            WHERE ebayId='111' AND day='2026-10-09' AND metric='impressions'
            """
        ).fetchone()
        total = conn.execute(
            """
            SELECT value, quality FROM ebayListingMetricDays
            WHERE ebayId='111' AND day='2026-10-09' AND metric='total_impressions'
            """
        ).fetchone()
        missing = conn.execute(
            "SELECT value FROM ebayListingMetricDays WHERE ebayId='222' AND day='2026-10-08'"
        ).fetchone()
        retry = conn.execute(
            "SELECT day, marketplaceId, status, nextRetryAt FROM ebayListingPerformanceRetries"
        ).fetchone()
        daily = conn.execute("SELECT COUNT(*) FROM ebayListingDailyTrafficRetries").fetchone()[0]
    assert kept == ("5", "observed", "ebay_analytics", 111)
    assert total == ("4", "observed")
    assert missing is None
    assert retry == ("2026-09-10", "EBAY_DE", "pending", 10)
    assert daily == 0
    assert TRAFFIC_BACKFILL_AUTHORIZED == frozenset()

    again = collect_bounded_france_traffic(
        1, Client([]), updated=60, database=database, quota_reader=lambda: _quota(100),
    )
    assert again["calls"] == 0
    assert [day["status"] for day in again["days"]] == ["bounded", "validated", "validated", "validated", "validated"]


def test_short_quota_open_report_and_rate_limit_store_nothing(tmp_path, monkeypatch):
    database = tmp_path / "bounded.db"
    monkeypatch.setattr(
        "projects.seller_workspace.services.ebay.performance_collection.active_listing_ids",
        lambda shop_id, database: [("111", "EBAY_FR")],
    )
    short = collect_bounded_france_traffic(
        1, Client([]), updated=10, database=database, quota_reader=lambda: _quota(21),
    )
    assert short["stopped"] == "quota"
    assert short["calls"] == 0

    open_report = Client([_payload(
        "2026-10-08T22:00:00.000Z",
        "2026-10-09T21:59:59.000Z",
        "2026-10-09T12:00:00.000Z",
        [_record("111", "1", "1", "1")],
    )])
    opened = collect_bounded_france_traffic(
        1, open_report, updated=10, database=database, quota_reader=lambda: _quota(100),
    )
    assert opened["days"][0]["status"] == "report_open"
    assert opened["stopped"] == "report_open"
    with sqlite3.connect(database) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM ebayListingMetricDays WHERE metric='impressions'"
        ).fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM ebayListingDailyTrafficRetries").fetchone()[0] == 0

    mismatch = Client([_payload(
        "2026-10-09T00:00:00.000Z",
        "2026-10-09T21:59:59.000Z",
        "2026-10-10T08:00:00.000Z",
        [_record("111", "1", "0", "1")],
    )])
    ranged = collect_bounded_france_traffic(
        1, mismatch, updated=10, database=tmp_path / "range.db", quota_reader=lambda: _quota(100),
    )
    assert ranged["days"][0]["status"] == "range_mismatch"
    assert ranged["calls"] == 1

    class Limited(Client):
        def get_json(self, path, params=None, marketplace_id=None):
            self.calls.append((path, marketplace_id, params))
            error = RuntimeError("HTTP 429")
            error.status_code = 429
            raise error

    limited = collect_bounded_france_traffic(
        1, Limited([]), updated=10, database=tmp_path / "limit.db", quota_reader=lambda: _quota(100),
    )
    assert limited["days"][0]["status"] == "rate_limited"
    assert limited["calls"] == 1


def test_the_next_france_lot_is_described_and_not_collected(tmp_path, monkeypatch):
    database = tmp_path / "next.db"
    client = Client([])
    monkeypatch.setattr(
        "projects.seller_workspace.services.ebay.performance_collection.active_listing_ids",
        lambda shop_id, database: [("1", "EBAY_FR")] * 201 + [("9", "EBAY_DE")],
    )

    plan = describe_next_france_backfill(1, database=database)
    refused = collect_bounded_france_traffic(
        1, client, updated=10, database=database, days=NEXT_FRANCE_BACKFILL_DAYS, max_calls=10,
    )

    assert plan["marketplace"] == "EBAY_FR"
    assert plan["days"] == ["2026-10-04", "2026-10-03", "2026-10-02", "2026-10-01"]
    assert plan["callsPerDay"] == 2
    assert plan["calls"] == 8
    assert plan["maxCalls"] == 8
    assert plan["reserve"] == 22
    assert plan["withinBudget"] is True
    assert plan["launched"] is False
    assert plan["otherMarketplaces"] == []
    assert refused["stopped"] == "refused"
    assert refused["calls"] == 0
    assert client.calls == []
    assert TRAFFIC_BACKFILL_AUTHORIZED == frozenset()
    monkeypatch.setattr(
        "projects.seller_workspace.services.ebay.performance_collection.active_listing_ids",
        lambda shop_id, database: [("1", "EBAY_FR")] * 401,
    )
    larger = describe_next_france_backfill(1, database=database)
    assert larger["calls"] == 12
    assert larger["withinBudget"] is False
    oversized = collect_bounded_france_traffic(
        1, client, updated=10, database=database, days=NEXT_FRANCE_BACKFILL_DAYS, max_calls=8,
    )
    assert oversized["stopped"] == "budget"
    assert oversized["calls"] == 0
    assert client.calls == []


def test_next_france_lot_keeps_history_and_stays_inside_france(tmp_path, monkeypatch):
    database = tmp_path / "next-run.db"
    initialize_performance_collection(database)
    with sqlite3.connect(database) as conn:
        conn.executemany(
            """INSERT INTO ebayListingMetricDays
               (shopId, ebayId, day, metric, value, quality, source, updated)
               VALUES (1, ?, ?, 'impressions', ?, 'observed', ?, ?)""",
            [
                ("111", "2026-10-04", "5", "ebay_analytics", 111),
                ("111", "2026-10-09", "8", "ebay_analytics", 109),
                ("111", "2026-10-10", "2", "ebay_analytics", 110),
                ("222", "2026-10-03", "100", "ebay_analytics", 50),
            ],
        )
        conn.execute(
            """INSERT INTO ebayListingPerformanceRetries
               (shopId, day, marketplaceId, attemptIndex, nextRetryAt, status, lastError, updated)
               VALUES (1, '2026-10-01', 'EBAY_FR', 1, 10, 'pending', 'traffic incomplete', 1)"""
        )
    monkeypatch.setattr(
        "projects.seller_workspace.services.ebay.performance_collection.active_listing_ids",
        lambda shop_id, database: [("111", "EBAY_FR"), ("333", "EBAY_FR"), ("222", "EBAY_DE")],
    )
    windows = {
        "2026-10-04": ("2026-10-03T22:00:00.000Z", "2026-10-04T21:59:59.000Z", "2026-10-05T08:00:00.000Z"),
        "2026-10-03": ("2026-10-02T22:00:00.000Z", "2026-10-03T21:59:59.000Z", "2026-10-04T08:00:00.000Z"),
        "2026-10-02": ("2026-10-01T22:00:00.000Z", "2026-10-02T21:59:59.000Z", "2026-10-03T08:00:00.000Z"),
        "2026-10-01": ("2026-09-30T22:00:00.000Z", "2026-10-01T21:59:59.000Z", "2026-10-02T08:00:00.000Z"),
    }
    client = Client([
        _payload(*windows[day], [_record("111", "9", "1", "4")])
        for day in NEXT_FRANCE_BACKFILL_DAYS
    ])
    result = collect_bounded_france_traffic(
        1, client, updated=50, database=database, days=NEXT_FRANCE_BACKFILL_DAYS, max_calls=8,
        quota_reader=lambda: _quota(100),
    )
    assert result["stopped"] == "completed"
    assert result["calls"] == 4
    assert [day["status"] for day in result["days"]] == ["bounded", "validated", "validated", "validated"]
    assert result["days"][1]["totals"]["impressions"]["sum"] == 9
    assert all(call[1] == "EBAY_FR" for call in client.calls)
    assert all("222" not in str(call[2]) for call in client.calls)
    assert all("LISTING_IMPRESSION_TOTAL,LISTING_VIEWS_TOTAL,TOTAL_IMPRESSION_TOTAL" in str(call[2]) for call in client.calls)
    with sqlite3.connect(database) as conn:
        kept = conn.execute(
            """SELECT value, quality, source, updated FROM ebayListingMetricDays
               WHERE ebayId='111' AND day='2026-10-04' AND metric='impressions'"""
        ).fetchone()
        older = conn.execute(
            """SELECT day, value, updated FROM ebayListingMetricDays
               WHERE ebayId='111' AND metric='impressions' AND day IN ('2026-10-09', '2026-10-10')
               ORDER BY day"""
        ).fetchall()
        absent = conn.execute(
            """SELECT value, quality FROM ebayListingMetricDays
               WHERE ebayId='333' AND day='2026-10-01' AND metric='impressions'"""
        ).fetchone()
        germany = conn.execute(
            "SELECT value, updated FROM ebayListingMetricDays WHERE ebayId='222'"
        ).fetchone()
        retry = conn.execute(
            "SELECT status, lastError FROM ebayListingPerformanceRetries"
        ).fetchone()
        other_days = conn.execute(
            """SELECT day, marketplaceId FROM ebayListingTrafficDays
               WHERE marketplaceId!='EBAY_FR' OR day NOT IN ('2026-10-04','2026-10-03','2026-10-02','2026-10-01')"""
        ).fetchall()
    assert kept == ("5", "observed", "ebay_analytics", 111)
    assert older == [("2026-10-09", "8", 109), ("2026-10-10", "2", 110)]
    assert absent == (None, "missing")
    assert germany == ("100", 50)
    assert retry == ("pending", "traffic incomplete")
    assert other_days == []
    assert TRAFFIC_BACKFILL_AUTHORIZED == frozenset()
    assert LOCAL_TRAFFIC_RANGE_VALIDATED is False
    again = collect_bounded_france_traffic(
        1, Client([]), updated=60, database=database, days=NEXT_FRANCE_BACKFILL_DAYS, max_calls=8,
        quota_reader=lambda: _quota(100),
    )
    assert again["calls"] == 0


def test_september_france_lot_is_prepared_and_not_started(tmp_path, monkeypatch):
    from datetime import date, timedelta, timezone

    from projects.seller_workspace.services.ebay.marketplace_calendar import (
        local_day_bounds,
        marketplace_time_zone,
    )

    database = tmp_path / "september.db"
    initialize_performance_collection(database)
    with sqlite3.connect(database) as conn:
        conn.execute(
            """INSERT INTO ebayListingPerformanceRetries
               (shopId, day, marketplaceId, attemptIndex, nextRetryAt, status, lastError, updated)
               VALUES (1, '2026-09-30', 'EBAY_FR', 1, 10, 'pending', 'traffic incomplete', 1)"""
        )
    monkeypatch.setattr(
        "projects.seller_workspace.services.ebay.performance_collection.active_listing_ids",
        lambda shop_id, database: [("111", "EBAY_FR"), ("222", "EBAY_DE")],
    )
    plan = describe_september_france_backfill(1, database=database)
    refused = collect_bounded_france_traffic(
        1, Client([]), updated=10, database=database,
        days=SEPTEMBER_FRANCE_BACKFILL_DAYS, max_calls=10,
    )
    zone = marketplace_time_zone("EBAY_FR")
    payloads = []

    def _instant(moment):
        return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")

    for day in SEPTEMBER_FRANCE_BACKFILL_DAYS:
        start, exclusive_end = local_day_bounds(date.fromisoformat(day), zone)
        payloads.append(_payload(
            _instant(start),
            _instant(exclusive_end - timedelta(seconds=1)),
            _instant(exclusive_end + timedelta(hours=8)),
            [_record("111", "3", "0", "5")],
        ))
    client = Client(payloads)
    result = collect_bounded_france_traffic(
        1, client, updated=50, database=database,
        days=SEPTEMBER_FRANCE_BACKFILL_DAYS, max_calls=8,
        quota_reader=lambda: _quota(100),
    )
    assert plan["days"] == ["2026-09-30", "2026-09-29", "2026-09-28", "2026-09-27"]
    assert plan["maxCalls"] == 8
    assert plan["calls"] == 4
    assert plan["reserve"] == 21
    assert plan["launched"] is False
    assert plan["otherMarketplaces"] == []
    assert refused["stopped"] == "refused"
    assert refused["calls"] == 0
    assert result["stopped"] == "completed"
    assert result["calls"] == 4
    assert all(call[1] == "EBAY_FR" for call in client.calls)
    assert all("222" not in str(call[2]) for call in client.calls)
    with sqlite3.connect(database) as conn:
        absent = conn.execute(
            """SELECT value, quality FROM ebayListingMetricDays
               WHERE ebayId='111' AND day='2026-09-27' AND metric='views'"""
        ).fetchone()
        retry = conn.execute(
            "SELECT status, lastError FROM ebayListingPerformanceRetries"
        ).fetchone()
    assert absent == ("0", "observed")
    assert retry == ("pending", "traffic incomplete")
    assert TRAFFIC_BACKFILL_AUTHORIZED == frozenset()
    assert LOCAL_TRAFFIC_RANGE_VALIDATED is False


def test_reconcile_closes_only_a_validated_france_retry(tmp_path):
    from projects.seller_workspace.services.ebay.performance_collection import claim_due_performance_retry

    database = tmp_path / "retries.db"
    initialize_performance_collection(database)
    with sqlite3.connect(database) as conn:
        conn.executemany(
            """INSERT INTO ebayListingTrafficDays
               (shopId, marketplaceId, day, timeZone, periodStart, periodEnd, status, updated)
               VALUES (1, 'EBAY_FR', ?, 'Europe/Paris', '', '', ?, 1)""",
            [
                ("2026-10-07", "validated"),
                ("2026-10-08", "validated"),
                ("2026-10-09", "bounded"),
                ("2026-10-10", "validated"),
            ],
        )
        conn.executemany(
            """INSERT INTO ebayListingPerformanceRetries
               (shopId, day, marketplaceId, attemptIndex, nextRetryAt, status, lastError, updated)
               VALUES (1, ?, ?, 1, 10, 'pending', ?, 1)""",
            [
                ("2026-10-04", "EBAY_FR", "traffic incomplete"),
                ("2026-10-07", "EBAY_DE", "traffic incomplete"),
                ("2026-10-08", "EBAY_FR", "traffic incomplete"),
                ("2026-10-09", "EBAY_FR", "traffic incomplete"),
                ("2026-10-10", "EBAY_FR", "traffic EBAY_DE: HTTP 429"),
            ],
        )
    first = reconcile_validated_france_retries(1, now=20, database=database)
    second = reconcile_validated_france_retries(1, now=30, database=database)
    with sqlite3.connect(database) as conn:
        stored = {
            row[0]: row[1:]
            for row in conn.execute(
                "SELECT day, marketplaceId, status, lastError, closureReason, updated FROM ebayListingPerformanceRetries"
            )
        }
    assert first["reconciled"] == ["2026-10-08"]
    assert first["calls"] == 0
    assert second["reconciled"] == []
    assert second["alreadyReconciled"] == 1
    assert stored["2026-10-08"][:4] == ("EBAY_FR", "reconciled", "traffic incomplete", _closure())
    assert stored["2026-10-08"][4] == 20
    assert stored["2026-10-09"][1] == "pending"
    assert stored["2026-10-10"][1] == "pending"
    assert stored["2026-10-07"][:2] == ("EBAY_DE", "pending")
    assert stored["2026-10-04"][1] == "pending"
    kept = {item["day"]: item["reason"] for item in second["pending"]}
    assert kept["2026-10-10"] == "the recorded error names another marketplace"
    assert kept["2026-10-09"] == "the EBAY_FR traffic day is not validated"
    assert kept["2026-10-07"] == "the task marketplace is not EBAY_FR"
    assert claim_due_performance_retry(100, database=database)["day"] != "2026-10-08"
    assert TRAFFIC_BACKFILL_AUTHORIZED == frozenset()
    assert LOCAL_TRAFFIC_RANGE_VALIDATED is False


def _closure() -> str:
    from projects.seller_workspace.services.ebay.performance_collection import _FRANCE_CLOSURE_REASON

    return _FRANCE_CLOSURE_REASON


def test_restart_lot1_keeps_old_active_listings_and_drops_other_sites(tmp_path):
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from projects.seller_workspace.services.ebay.performance_collection import select_france_restart_lot1_listings

    database = tmp_path / "scope.db"
    paris = ZoneInfo("Europe/Paris")
    september = int(datetime(2026, 9, 1, tzinfo=paris).timestamp())
    october = int(datetime(2026, 10, 4, 12, tzinfo=paris).timestamp())
    ended = int(datetime(2026, 9, 8, 9, tzinfo=paris).timestamp())
    with sqlite3.connect(database) as conn:
        conn.execute(
            "CREATE TABLE ebayDiscoveredListings (shopId INTEGER, ebayId TEXT, marketplaceId TEXT, remoteState TEXT, created INTEGER)"
        )
        conn.execute(
            "CREATE TABLE ebayPendingReviewOffers (listingId TEXT, publishedAt INTEGER, marketplaceId TEXT)"
        )
        conn.execute(
            "CREATE TABLE ebayActivityEvents (detailsJson TEXT, marketplaceId TEXT, action TEXT, created INTEGER, subjectId TEXT)"
        )
        conn.execute(
            "CREATE TABLE ebayListingStartTimes (shopId INTEGER, ebayId TEXT, startTime TEXT, site TEXT, listingStatus TEXT, marketplaceId TEXT)"
        )
        conn.executemany(
            "INSERT INTO ebayDiscoveredListings VALUES (1, ?, 'EBAY_FR', ?, ?)",
            [
                ("111", "active", september),
                ("222", "ended", september),
                ("333", "active", september),
                ("666", "ended", september),
                ("777", "active", october),
            ],
        )
        conn.execute(
            "INSERT INTO ebayActivityEvents VALUES (?, 'EBAY_FR', 'published_live', ?, '')",
            ('{"listingId": "444"}', october),
        )
        conn.execute(
            "INSERT INTO ebayActivityEvents VALUES ('', '', 'listing_ended_by_seller', ?, '555')",
            (ended,),
        )
        conn.execute(
            "INSERT INTO ebayPendingReviewOffers VALUES ('555', ?, 'EBAY_FR')",
            (int(datetime(2026, 8, 30, 6, tzinfo=paris).timestamp()),),
        )
        conn.executemany(
            "INSERT INTO ebayListingStartTimes VALUES (1, ?, ?, ?, ?, ?)",
            [
                ("222", "2025-06-09T10:17:01.000Z", "eBayMotors", "Completed", "EBAY_MOTORS"),
                ("333", "2024-09-28T20:39:01.000Z", "France", "Active", "EBAY_FR"),
                ("555", "2026-08-30T04:04:38.000Z", "France", "Completed", "EBAY_FR"),
                ("666", "2024-09-12T22:24:34.000Z", "France", "Completed", "EBAY_FR"),
            ],
        )
    selected = select_france_restart_lot1_listings(1, database)
    assert selected["listingIds"] == ["111", "333", "777"]
    assert selected["included"]["olderStillActive"] == 1
    assert selected["excluded"]["otherSite"] == 1
    assert selected["excluded"]["publishedAfterWindow"] == 1
    assert selected["excluded"]["endedBeforeWindow"] == 1
    assert selected["excluded"]["completedBeforeWindow"] == 1
    from projects.seller_workspace.services.ebay.performance_collection import (
        select_france_restart_lot2_listings,
        select_france_restart_lot3_listings,
    )
    second = select_france_restart_lot2_listings(1, database)
    assert second["listingIds"] == ["111", "333", "555", "777"]
    assert "555" not in selected["listingIds"]
    third = select_france_restart_lot3_listings(1, database)
    assert third["listingIds"] == ["111", "333", "555", "777"]
    assert "444" not in third["listingIds"]
    assert "222" not in third["listingIds"]


def test_restart_lot1_calls_france_once_per_day(tmp_path, monkeypatch):
    from datetime import date, timedelta, timezone

    from projects.seller_workspace.services.ebay.marketplace_calendar import local_day_bounds
    from projects.seller_workspace.services.ebay.performance_collection import RESTART_FRANCE_LOT1_DAYS

    database = tmp_path / "lot.db"
    initialize_performance_collection(database)
    monkeypatch.setattr(
        "projects.seller_workspace.services.ebay.performance_collection.select_france_restart_lot1_listings",
        lambda shop_id, database: {
            "listingIds": ["395737610407"],
            "knownIds": 1,
            "included": {"olderStillActive": 1, "publishedDuringRestart": 0, "endedOrWithdrawnDuringWindow": 0},
            "excluded": {"otherSite": 0, "completedBeforeWindow": 0, "endedBeforeWindow": 0, "publishedAfterWindow": 0},
            "coverage": "verified",
        },
    )
    monkeypatch.setattr(
        "projects.seller_workspace.services.ebay.performance_collection.active_listing_ids",
        lambda shop_id, database: [(str(i), "EBAY_FR") for i in range(201)],
    )
    payloads = []
    for day in RESTART_FRANCE_LOT1_DAYS:
        start, end = local_day_bounds(date.fromisoformat(day), "Europe/Paris")
        end_inclusive = end - timedelta(seconds=1)
        payloads.append(_payload(
            start.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z"),
            end_inclusive.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z"),
            "2026-10-11T08:00:00.000Z",
            [_record("395737610407", "1", "0", "2")],
        ))
    client = Client(payloads)
    result = collect_bounded_france_traffic(
        1, client, updated=10, database=database,
        days=RESTART_FRANCE_LOT1_DAYS, max_calls=24, quota_reader=lambda: _quota(80),
    )
    assert result["stopped"] == "completed"
    assert result["calls"] == 12
    assert result["reserve"] == 22
    assert {item[1] for item in client.calls} == {"EBAY_FR"}
    refused = collect_bounded_france_traffic(
        1, Client([]), updated=10, database=database,
        days=RESTART_FRANCE_LOT1_DAYS, max_calls=23, quota_reader=lambda: _quota(80),
    )
    assert refused["stopped"] == "refused"
    assert refused["calls"] == 0
