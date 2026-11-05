#!/usr/bin/env python3
"""Rebuild one missing marketplace-day of eBay traffic source metrics.

The job is intentionally bounded to one marketplace-day per invocation. It
shares the Analytics lock and quota reserve with the daily collector, so an
hourly cron can resume safely until every retained traffic day is complete.
"""

from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
os.chdir(PROJECT_ROOT)


def _load_env_file(path: Path) -> None:
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_env_file(PROJECT_ROOT / "projects" / "infra" / ".env")

from projects.seller_workspace.core.database import DATABASE, connect_database  # noqa: E402
from projects.seller_workspace.services.ebay.accounts import get_valid_access_token  # noqa: E402
from projects.seller_workspace.services.ebay.ebay_api_quota import (  # noqa: E402
    TrafficQuota,
    analytics_collection_lock,
    evaluate_backfill,
    note_traffic_calls,
    read_traffic_quota,
    save_quota_observation,
)
from projects.seller_workspace.services.ebay.marketplace_calendar import (  # noqa: E402
    traffic_daily_authorized,
)
from projects.seller_workspace.services.ebay.performance_collection import (  # noqa: E402
    TRAFFIC_BATCH,
    TRAFFIC_SOURCE_METRICS,
    analytics_call_reserve,
    collect_shop_day,
    initialize_performance_collection,
)
from projects.seller_workspace.services.ebay.rest_client import EbayRestClient  # noqa: E402


def _candidate(database: str | Path = DATABASE):
    """Return the newest retained day missing source metrics for active listings."""

    initialize_performance_collection(database)
    with connect_database(database) as conn:
        candidates = conn.execute(
            """
            SELECT d.shopId, d.marketplaceId, d.day
            FROM ebayListingTrafficDays d
            JOIN shopEbayAccounts a ON a.shopId=d.shopId AND a.enabled=1
            WHERE d.status IN ('pilot','validated','bounded','unconfirmed')
              AND d.day >= date('now', '-90 days')
            ORDER BY d.day DESC, d.shopId, d.marketplaceId
            """
        ).fetchall()
        prefixes = {
            "impressions_search": "impressionsSearch",
            "impressions_store": "impressionsStore",
            "views_direct": "viewsDirect",
            "views_off_ebay": "viewsOffEbay",
            "views_other_ebay": "viewsOtherEbay",
            "views_search": "viewsSearch",
            "views_store": "viewsStore",
        }
        state_columns = [f"{prefixes[name]}State" for name in sorted(TRAFFIC_SOURCE_METRICS)]
        for shop_id, marketplace_id, day in candidates:
            market = str(marketplace_id)
            if not traffic_daily_authorized(market):
                continue
            listing_ids = [
                str(row[0]) for row in conn.execute(
                    """SELECT ebayId FROM ebayDiscoveredListings
                       WHERE shopId=? AND marketplaceId=? AND remoteState='active'
                       ORDER BY ebayId""",
                    (int(shop_id), market),
                )
            ]
            if not listing_ids:
                continue
            incomplete = conn.execute(
                f"""
                SELECT COUNT(*)
                FROM (SELECT value AS ebayId FROM json_each(?)) wanted
                LEFT JOIN ebayListingDailyMetrics m
                  ON m.shopId=? AND m.ebayId=wanted.ebayId AND m.day=?
                WHERE {" OR ".join(f"m.{column} IS NULL" for column in state_columns)}
                """,
                (json.dumps(listing_ids), int(shop_id), str(day)),
            ).fetchone()[0]
            if int(incomplete):
                return int(shop_id), market, str(day), listing_ids
    return None


def _local_quota_guard(quota: TrafficQuota, calls: int, reserve: int, database: str | Path) -> dict | None:
    """Conservatively cover delayed getRateLimits counters with local call totals."""

    primary = quota.primary
    if primary is None:
        return None
    with connect_database(database) as conn:
        row = conn.execute(
            """SELECT resetAt, callsDaily, callsBackfill
               FROM ebayAnalyticsQuotaState WHERE resource='traffic_report'"""
        ).fetchone()
    if row is None or str(row[0] or "") != str(primary.reset_at or ""):
        return None
    tracked = int(row[1] or 0) + int(row[2] or 0)
    local_remaining = max(0, int(primary.limit) - tracked)
    required = int(calls) + int(reserve)
    if local_remaining >= required:
        return None
    return {
        "action": "defer",
        "reason": "locally tracked calls leave less than one backfill day plus the daily reserve",
        "remaining": local_remaining,
        "required": required,
        "resume_at": primary.reset_at,
    }


def main() -> int:
    database = DATABASE
    candidate = _candidate(database)
    if candidate is None:
        print(json.dumps({"status": "complete", "reason": "no retained source metrics are missing"}))
        return 0
    shop_id, marketplace_id, day, listing_ids = candidate
    calls = (len(listing_ids) + TRAFFIC_BATCH - 1) // TRAFFIC_BATCH
    reserve = analytics_call_reserve(database)
    try:
        quota = read_traffic_quota()
    except Exception as exc:
        quota = TrafficQuota(state="UNKNOWN", reason=str(exc)[:200])
    decision = evaluate_backfill(quota, calls, reserve=reserve)
    decision = _local_quota_guard(quota, calls, reserve, database) or decision
    if decision.get("action") != "allow":
        print(json.dumps({
            "status": "deferred", "shopId": shop_id, "marketplace": marketplace_id,
            "day": day, "calls": calls, "reserve": reserve,
            "reason": decision.get("reason") or decision.get("action"),
        }))
        return 0

    def access_token(force_refresh):
        return get_valid_access_token(shop_id, force_refresh=force_refresh, database=database)

    run_id = f"traffic-sources:{shop_id}:{marketplace_id}:{day}:{int(time.time())}"
    save_quota_observation(
        quota, decision, calls_for_one_day=calls, pending_days=1,
        now=int(time.time()), database=database, run_id=run_id, shop_id=shop_id,
        phase="before", trigger="traffic_source_backfill", reserve=reserve,
    )
    with analytics_collection_lock(blocking=True, timeout=180) as held:
        if not held:
            print(json.dumps({"status": "deferred", "reason": "analytics lock busy"}))
            return 0
        result = collect_shop_day(
            shop_id, day, EbayRestClient(access_token), marketplace_id,
            updated=int(time.time()), database=database, include_traffic=True,
            include_orders=False, collected_at=datetime.now(timezone.utc),
            only_marketplace=marketplace_id, force_traffic_refresh=True,
        )
    actual_calls = int(result.get("trafficCalls") or 0)
    note_traffic_calls("backfill", actual_calls, now=int(time.time()), database=database)
    try:
        after = read_traffic_quota()
    except Exception as exc:
        after = TrafficQuota(state="UNKNOWN", reason=str(exc)[:200])
    save_quota_observation(
        after, {"action": "observed", "reason": "after traffic source backfill"},
        calls_for_one_day=calls, pending_days=1, now=int(time.time()), database=database,
        run_id=run_id, shop_id=shop_id, phase="after", trigger="traffic_source_backfill",
        actual_calls=actual_calls, reserve=reserve,
    )
    print(json.dumps({
        "status": "failed" if result.get("errors") else "collected",
        "shopId": shop_id, "marketplace": marketplace_id, "day": day, **result,
    }, ensure_ascii=False))
    return 1 if result.get("errors") else 0


if __name__ == "__main__":
    raise SystemExit(main())
