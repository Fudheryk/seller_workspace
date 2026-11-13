import os
import sqlite3
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

from projects.seller_workspace.services.ebay.ebay_api_quota import (
    TrafficQuota,
    analytics_collection_lock,
    evaluate_backfill,
    parse_traffic_quota,
    read_traffic_quota,
    reserve_covering,
    save_quota_observation,
    note_traffic_calls,
)
from projects.seller_workspace.services.ebay.performance_collection import (
    claim_due_performance_retry,
    collect_shop_day,
    finish_performance_collection,
    run_due_performance_retry,
)

ROOT = Path(__file__).resolve().parents[3]


def test_quota_observations_are_append_only_and_unknown_does_not_refresh_state(tmp_path):
    database = _database(tmp_path)
    known = _quota(80, limit=100)
    save_quota_observation(
        known, {"action": "allow"}, calls_for_one_day=6, pending_days=0,
        now=100, database=database, run_id="r1", shop_id=1, phase="before",
    )
    note_traffic_calls("daily", 6, now=110, database=database)
    save_quota_observation(
        TrafficQuota(state="UNKNOWN", reason="network"), {"action": "defer"},
        calls_for_one_day=6, pending_days=0, now=120, database=database,
        run_id="r1", shop_id=1, phase="after",
    )
    with sqlite3.connect(database) as conn:
        assert conn.execute("SELECT COUNT(*) FROM ebayAnalyticsQuotaObservations").fetchone()[0] == 2
        state, updated, calls = conn.execute(
            "SELECT state,updated,callsDaily FROM ebayAnalyticsQuotaState WHERE resource='traffic_report'"
        ).fetchone()
    assert (state, updated, calls) == ("KNOWN", 100, 6)


def _database(tmp_path):
    path = tmp_path / "quota.db"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE shops (id INTEGER PRIMARY KEY)")
        conn.execute("INSERT INTO shops VALUES (1)")
    return path


def _quota(remaining, limit=80, window=86400, reset="2026-10-11T00:00:00.000Z", short=None):
    rates = [
        {"limit": limit, "remaining": remaining, "reset": reset, "timeWindow": window},
    ]
    if short is not None:
        rates.append({"limit": 10, "remaining": short, "reset": reset, "timeWindow": 60})
    return parse_traffic_quota(
        {
            "rateLimits": [
                {
                    "apiContext": "sell",
                    "apiName": "analytics",
                    "resources": [{"name": "sell.analytics.getTrafficReport", "rates": rates}],
                }
            ]
        }
    )


class _Response:
    def __init__(self, status, payload=None):
        self.status_code = status
        self._payload = payload
        self.content = b"" if status == 204 or payload is None else b"{}"

    def json(self):
        if self._payload is None:
            raise ValueError("empty")
        return self._payload


class _Session:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append(url)
        token = kwargs["headers"]["Authorization"]
        assert token.startswith("Bearer ")
        assert "secret-token" not in url
        return self.responses.pop(0)


def test_empty_quota_response_is_unknown_and_blocks_backfill():
    assert parse_traffic_quota(None).state == "UNKNOWN"
    assert parse_traffic_quota({}).state == "UNKNOWN"
    decision = evaluate_backfill(parse_traffic_quota({"rateLimits": []}), 6)
    assert decision["action"] == "suspend"


def test_known_quota_uses_the_returned_limit_and_the_calls_of_one_day():
    quota = _quota(remaining=30, limit=80)
    assert quota.state == "KNOWN"
    assert quota.as_dict()["limit"] == 80
    assert quota.as_dict()["remaining"] == 30
    assert quota.as_dict()["window"] == 86400
    assert "secret-token" not in str(quota.as_dict())
    assert evaluate_backfill(quota, 6)["action"] == "allow"
    assert evaluate_backfill(_quota(remaining=25), 6)["action"] == "defer"
    assert evaluate_backfill(_quota(remaining=50, short=2), 6)["action"] == "defer"


def test_daily_reserve_keeps_twenty_calls_unless_the_shops_need_more():
    assert reserve_covering(0) == 20
    assert reserve_covering(6) == 20
    assert reserve_covering(28) == 28


def test_rate_limit_read_treats_an_empty_body_as_unknown():
    session = _Session([_Response(204), _Response(204)])
    quota = read_traffic_quota(session=session, token_provider=lambda force: "secret-token", base_url="https://api.test")
    assert quota.state == "UNKNOWN"
    assert quota.reason == "empty quota response"
    assert len(session.calls) == 2
    assert "secret-token" not in quota.reason


def test_rate_limit_read_finds_traffic_report_after_a_filtered_miss():
    other = {"rateLimits": [{"apiContext": "sell", "apiName": "analytics", "resources": [{"name": "other", "rates": []}]}]}
    found = {
        "rateLimits": [
            {
                "apiContext": "sell",
                "apiName": "analytics",
                "resources": [
                    {
                        "name": "traffic_report",
                        "rates": [
                            {
                                "limit": 80,
                                "remaining": 40,
                                "reset": "2026-10-11T00:00:00.000Z",
                                "timeWindow": 86400,
                            }
                        ],
                    }
                ],
            }
        ]
    }
    session = _Session([_Response(200, other), _Response(200, found)])
    quota = read_traffic_quota(session=session, token_provider=lambda force: "secret-token", base_url="https://api.test")
    assert quota.state == "KNOWN"
    assert quota.as_dict()["resource"] == "traffic_report"
    assert len(session.calls) == 2


def _due_day(database, day, now):
    from projects.seller_workspace.services.ebay.performance_collection import initialize_performance_collection

    initialize_performance_collection(database)
    with sqlite3.connect(database) as conn:
        conn.execute(
            """
            INSERT INTO ebayListingPerformanceRetries (
                shopId, day, marketplaceId, attemptIndex, callCount, nextRetryAt, status, lastError, updated
            ) VALUES (1, ?, 'EBAY_FR', 2, 1, ?, 'pending', 'traffic incomplete', ?)
            """,
            (day, now, now),
        )


@contextmanager
def _open_lock(**kwargs):
    yield True


def _patch_gate(monkeypatch, tmp_path, quota):
    import projects.seller_workspace.services.ebay.ebay_api_quota as quota_module

    monkeypatch.setattr(quota_module, "read_traffic_quota", lambda **kwargs: quota)
    monkeypatch.setattr(quota_module, "within_daily_priority_window", lambda now: False)
    monkeypatch.setattr(quota_module, "analytics_collection_lock", _open_lock)
    monkeypatch.setattr(quota_module, "QUOTA_LOG", tmp_path / "quota.log")
    monkeypatch.setattr(
        "projects.seller_workspace.services.ebay.performance_collection.traffic_report_calls_for_shop",
        lambda shop_id, database=None: 6,
    )
    monkeypatch.setattr(
        "projects.seller_workspace.services.ebay.performance_collection.traffic_backfill_authorized",
        lambda marketplace_id: True,
    )


def test_short_quota_does_not_call_traffic(tmp_path, monkeypatch):
    database = _database(tmp_path)
    now = int(time.time())
    _due_day(database, "2026-09-10", now)
    _patch_gate(monkeypatch, tmp_path, _quota(remaining=4))

    def forbidden(*args, **kwargs):
        raise AssertionError("traffic must not be called")

    monkeypatch.setattr(
        "projects.seller_workspace.services.ebay.rest_client.EbayRestClient",
        forbidden,
    )
    result = run_due_performance_retry(now=now, database=database)
    assert result["status"] == "deferred"
    again = run_due_performance_retry(now=now + 60, database=database)
    assert again["status"] == "suspended"
    with sqlite3.connect(database) as conn:
        attempt = conn.execute("SELECT attemptIndex, status FROM ebayListingPerformanceRetries").fetchone()
    assert attempt == (2, "pending")


def test_unknown_quota_suspends_backfill_without_a_burst(tmp_path, monkeypatch):
    database = _database(tmp_path)
    now = int(time.time())
    _due_day(database, "2026-09-10", now)
    _patch_gate(monkeypatch, tmp_path, TrafficQuota(state="UNKNOWN", reason="empty quota response"))
    monkeypatch.setattr(
        "projects.seller_workspace.services.ebay.rest_client.EbayRestClient",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("traffic must not be called")),
    )
    first = run_due_performance_retry(now=now, database=database)
    second = run_due_performance_retry(now=now + 60, database=database)
    assert first["status"] == "suspended"
    assert second["status"] == "suspended"


def test_available_quota_starts_one_historical_day(tmp_path, monkeypatch):
    database = _database(tmp_path)
    now = int(time.time())
    _due_day(database, "2026-09-10", now)
    with sqlite3.connect(database) as conn:
        conn.execute("""
            CREATE TABLE ebayDiscoveredListings (
                shopId INTEGER, ebayId TEXT, marketplaceId TEXT, remoteState TEXT
            )
            """)
        conn.execute("INSERT INTO ebayDiscoveredListings VALUES (1, '111', 'EBAY_DE', 'active')")
    _patch_gate(monkeypatch, tmp_path, _quota(remaining=40))
    calls = []

    class Client:
        def __init__(self, token_provider, **kwargs):
            calls.append("client")

        def get_json(self, path, params=None, marketplace_id=None):
            calls.append(path)
            if path.endswith("traffic_report"):
                return {"header": {"metrics": []}, "records": []}
            return {"orders": [], "total": 0}

    monkeypatch.setattr("projects.seller_workspace.services.ebay.rest_client.EbayRestClient", Client)
    monkeypatch.setattr(
        "projects.seller_workspace.services.ebay.accounts.get_valid_access_token",
        lambda *args, **kwargs: "user-token",
    )
    result = run_due_performance_retry(now=now, database=database)
    assert result["status"] == "succeeded"
    assert result["day"] == "2026-09-10"
    assert calls[0] == "client"
    assert any(str(path).endswith("traffic_report") for path in calls[1:])


def test_daily_window_stays_ahead_of_backfill(tmp_path, monkeypatch):
    database = _database(tmp_path)
    now = int(time.time())
    _due_day(database, "2026-09-10", now)
    import projects.seller_workspace.services.ebay.ebay_api_quota as quota_module

    def forbidden(**kwargs):
        raise AssertionError("quota must not be read during the daily window")

    monkeypatch.setattr(quota_module, "read_traffic_quota", forbidden)
    monkeypatch.setattr(quota_module, "within_daily_priority_window", lambda current: True)
    result = run_due_performance_retry(now=now, database=database)
    assert result["status"] == "deferred"
    assert result["reason"] == "daily collection has priority"


def test_unvalidated_local_range_does_not_call_traffic(tmp_path, monkeypatch):
    database = _database(tmp_path)
    now = int(time.time())
    _due_day(database, "2026-09-10", now)
    monkeypatch.setattr(
        "projects.seller_workspace.services.ebay.ebay_api_quota.within_daily_priority_window",
        lambda current: False,
    )
    monkeypatch.setattr(
        "projects.seller_workspace.services.ebay.rest_client.EbayRestClient",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("traffic must not be called")),
    )
    result = run_due_performance_retry(now=now, database=database)
    assert result["status"] == "deferred"
    assert result["reason"] == "traffic backfill is not authorized for this marketplace"
    assert result["day"] == "2026-09-10"


def test_http_429_keeps_the_day_and_the_ordinary_attempts(tmp_path):
    database = _database(tmp_path)
    now = int(time.time())
    _due_day(database, "2026-09-10", now)
    outcome = finish_performance_collection(
        1,
        "2026-09-10",
        "EBAY_FR",
        ["traffic EBAY_DE: eBay REST GET /sell/analytics/v1/traffic_report failed with HTTP 429: 2001: limit"],
        summary={"retryAfter": 120, "rateLimited": True},
        now=now,
        database=database,
    )
    assert outcome["status"] == "pending"
    assert outcome["failureCount"] == 2
    assert outcome["callCount"] == 2
    assert outcome["httpStatus"] == 429
    assert outcome["retryAfter"] == 120
    assert outcome["quotaStatus"] == "EXHAUSTED_OR_RATE_LIMITED"
    assert outcome["nextRetryAt"] == now + 120
    assert claim_due_performance_retry(now + 60, database) is None
    with sqlite3.connect(database) as conn:
        title = conn.execute("SELECT title FROM ebayActivityEvents ORDER BY id DESC LIMIT 1").fetchone()[0]
    assert title == "Relevé suspendu : quota eBay"


def test_collecting_a_day_twice_does_not_duplicate_rows(tmp_path):
    database = _database(tmp_path)
    with sqlite3.connect(database) as conn:
        conn.execute("""
            CREATE TABLE ebayDiscoveredListings (
                shopId INTEGER, ebayId TEXT, marketplaceId TEXT, remoteState TEXT
            )
            """)
        conn.execute("INSERT INTO ebayDiscoveredListings VALUES (1, '111', 'EBAY_DE', 'active')")

    class Client:
        def get_json(self, path, params=None, marketplace_id=None):
            if path.endswith("traffic_report"):
                return {
                    "startDate": "2026-09-09T22:00:00.000Z",
                    "endDate": "2026-09-10T21:59:59.000Z",
                    "lastUpdatedDate": "2026-09-10T22:00:00.000Z",
                    "header": {"metrics": [{"key": "LISTING_IMPRESSION_TOTAL"}, {"key": "LISTING_VIEWS_TOTAL"}]},
                    "records": [
                        {
                            "dimensionValues": [{"value": "111"}],
                            "metricValues": [{"value": "4", "applicable": True}, {"value": "1", "applicable": True}],
                        }
                    ],
                }
            return {"orders": [], "total": 0}

    collect_shop_day(1, "2026-09-10", Client(), "EBAY_FR", updated=10, database=database)
    collect_shop_day(1, "2026-09-10", Client(), "EBAY_FR", updated=11, database=database)
    with sqlite3.connect(database) as conn:
        count = conn.execute("SELECT COUNT(*) FROM ebayListingDailyMetricsVertical").fetchone()[0]
        impressions = conn.execute(
            "SELECT value, quality FROM ebayListingDailyMetricsVertical WHERE metric='impressions'"
        ).fetchone()
    # Seven Fulfillment cells (sales, net, refunds and fees) plus ten Analytics cells (the three totals and
    # seven source-level metrics). A second collection updates, never duplicates.
    assert count == 17
    assert impressions == ("4", "observed")
    total = conn.execute(
        "SELECT value, quality FROM ebayListingDailyMetricsVertical WHERE metric='total_impressions'"
    ).fetchone()
    assert total == (None, "missing")


def test_analytics_lock_is_exclusive_across_processes(tmp_path):
    path = tmp_path / "analytics.lock"
    script = """
import sys
from pathlib import Path
from projects.seller_workspace.services.ebay.ebay_api_quota import analytics_collection_lock
with analytics_collection_lock(blocking=False, path=Path(sys.argv[1])) as held:
    sys.exit(0 if held else 3)
"""
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT)
    with analytics_collection_lock(blocking=True, path=path):
        completed = subprocess.run(
            [sys.executable, "-c", script, str(path)],
            cwd=ROOT,
            env=env,
            check=False,
        )
    assert completed.returncode == 3
