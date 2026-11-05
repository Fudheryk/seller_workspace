from __future__ import annotations

import sqlite3

from projects.seller_workspace.scripts.maintenance.backfill_traffic_sources import (
    _candidate,
    _local_quota_guard,
)
from projects.seller_workspace.services.ebay.ebay_api_quota import RateWindow, TrafficQuota, ensure_quota_state
from projects.seller_workspace.services.ebay.listing_daily_metrics import upsert_daily_metric
from projects.seller_workspace.services.ebay.performance_collection import (
    TRAFFIC_SOURCE_METRICS,
    initialize_performance_collection,
)


def test_backfill_selects_one_recent_incomplete_day_then_becomes_a_noop(tmp_path):
    database = tmp_path / "traffic-sources.db"
    with sqlite3.connect(database) as conn:
        conn.execute("CREATE TABLE shopEbayAccounts (shopId INTEGER PRIMARY KEY, enabled INTEGER)")
        conn.execute("INSERT INTO shopEbayAccounts VALUES (11, 1)")
        conn.execute(
            """CREATE TABLE ebayDiscoveredListings (
                   shopId INTEGER, ebayId TEXT, marketplaceId TEXT, remoteState TEXT)"""
        )
        conn.execute("INSERT INTO ebayDiscoveredListings VALUES (11, '123', 'EBAY_GB', 'active')")
    initialize_performance_collection(database)
    with sqlite3.connect(database) as conn:
        conn.execute(
            """INSERT INTO ebayListingTrafficDays
               (shopId, marketplaceId, day, timeZone, periodStart, periodEnd, status, updated)
               VALUES (11, 'EBAY_GB', date('now', '-1 day'), 'Europe/London', '', '', 'validated', 1)"""
        )
        day = conn.execute("SELECT day FROM ebayListingTrafficDays").fetchone()[0]

    candidate = _candidate(database)
    assert candidate[:3] == (11, "EBAY_GB", day)
    assert candidate[3] == ["123"]

    with sqlite3.connect(database) as conn:
        for metric in TRAFFIC_SOURCE_METRICS:
            upsert_daily_metric(conn, 11, "123", day, metric, 0, "observed", "ebay_analytics", 2)
    assert _candidate(database) is None


def test_backfill_uses_local_calls_when_ebay_quota_reading_is_delayed(tmp_path):
    database = tmp_path / "quota.db"
    ensure_quota_state(database)
    with sqlite3.connect(database) as conn:
        conn.execute(
            """INSERT INTO ebayAnalyticsQuotaState
               (resource, state, resetAt, callsDaily, callsBackfill, updated)
               VALUES ('traffic_report', 'KNOWN', 'tomorrow', 70, 9, 1)"""
        )
    quota = TrafficQuota(
        state="KNOWN",
        windows=(RateWindow(limit=100, remaining=70, reset_at="tomorrow", window=86400),),
    )
    decision = _local_quota_guard(quota, calls=2, reserve=20, database=database)
    assert decision["action"] == "defer"
    assert decision["remaining"] == 21
