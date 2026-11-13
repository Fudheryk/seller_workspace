#!/usr/bin/env python3
"""Collect listing impressions, views and sales for one day or a date range."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def load_env_file(path: Path) -> None:
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


load_env_file(PROJECT_ROOT / "projects" / "infra" / ".env")

from projects.seller_workspace.core.database import DATABASE, connect_database  # noqa: E402
from projects.seller_workspace.services.ebay.accounts import get_valid_access_token  # noqa: E402
from projects.seller_workspace.services.ebay.listing.marketing_client import (  # noqa: E402
    EbayMarketingClient,
)
from projects.seller_workspace.services.ebay.marketplace_calendar import (  # noqa: E402
    traffic_daily_authorized,
)
from projects.seller_workspace.services.ebay.performance_collection import (  # noqa: E402
    active_listing_ids,
    analytics_call_reserve,
    collect_ad_spend,
    collect_shop_day,
    finish_performance_collection,
    initialize_performance_collection,
    plan_daily_traffic,
    record_traffic_audit,
    refresh_recent_orders,
    schedule_daily_traffic_retry,
    snapshot_known_state,
    traffic_report_calls_for_shop,
)
from projects.seller_workspace.services.ebay.listing_daily_metrics import prune_daily_metrics  # noqa: E402
from projects.seller_workspace.services.ebay.ebay_api_quota import (  # noqa: E402
    analytics_collection_lock,
    evaluate_backfill,
    note_traffic_calls,
    read_traffic_quota,
    save_quota_observation,
    TrafficQuota,
)
from projects.seller_workspace.services.ebay.rest_client import EbayRestClient  # noqa: E402


def shops(database: str, shop_id: int | None) -> list[tuple[int, str]]:
    query = "SELECT shopId, marketplaceId FROM shopEbayAccounts WHERE enabled=1"
    parameters: tuple = ()
    if shop_id is not None:
        query += " AND shopId=?"
        parameters = (shop_id,)
    with connect_database(database) as conn:
        return [(int(row[0]), str(row[1])) for row in conn.execute(query, parameters)]


def parse_day(value: str) -> date:
    return date.fromisoformat(value)


def day_span(start: date, end: date) -> list[str]:
    if end < start:
        raise ValueError("--to must be on or after --from")
    return [(start + timedelta(days=offset)).isoformat() for offset in range((end - start).days + 1)]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--day", help="UTC day YYYY-MM-DD, default yesterday")
    parser.add_argument("--from", dest="start", type=parse_day, help="First UTC day YYYY-MM-DD")
    parser.add_argument("--to", dest="end", type=parse_day, help="Last UTC day YYYY-MM-DD")
    parser.add_argument("--shop-id", type=int)
    parser.add_argument("--database", default=DATABASE)
    parser.add_argument("--show-quota", action="store_true", help="Print the analytics quota and exit")
    args = parser.parse_args(argv)
    if args.show_quota:
        initialize_performance_collection(args.database)
        quota = read_traffic_quota()
        shop_rows = shops(args.database, args.shop_id)
        calls_by_shop = [
            {"shopId": shop_id, "calls": traffic_report_calls_for_shop(shop_id, args.database)}
            for shop_id, _marketplace in shop_rows
        ]
        calls_daily = sum(item["calls"] for item in calls_by_shop)
        calls_needed = max((item["calls"] for item in calls_by_shop), default=0)
        reserve = analytics_call_reserve(args.database)
        decision = evaluate_backfill(quota, calls_needed or 1, reserve=reserve)
        with connect_database(args.database) as conn:
            pending = conn.execute(
                "SELECT COUNT(*) FROM ebayListingPerformanceRetries WHERE status='pending'"
            ).fetchone()
        pending_days = 0 if pending is None else int(pending[0])
        observed = int(time.time())
        save_quota_observation(
            quota,
            decision,
            calls_for_one_day=calls_needed,
            pending_days=pending_days,
            now=observed,
            database=args.database,
        )
        print(
            json.dumps(
                {
                    **quota.as_dict(),
                    "calls_for_one_day": calls_needed,
                    "calls_daily": calls_daily,
                    "calls_by_shop": calls_by_shop,
                    "daily_reserve": reserve,
                    "backfill_pending_days": pending_days,
                    "decision": decision["action"],
                    "reason": decision.get("reason") or "",
                },
                ensure_ascii=False,
            ),
            flush=True,
        )
        return 0
    yesterday = datetime.now(timezone.utc).date() - timedelta(days=1)
    if args.start or args.end:
        period = day_span(args.start or yesterday, args.end or yesterday)
    else:
        period = [args.day or yesterday.isoformat()]
    updated = int(time.time())
    snapshot = snapshot_known_state(observed_at=updated, database=args.database)
    print(
        json.dumps(
            {
                "snapshot": snapshot,
                "days": len(period),
                "dailyReserve": analytics_call_reserve(args.database),
            },
            ensure_ascii=False,
        ),
        flush=True,
    )
    failures = 0
    daily_reserve = analytics_call_reserve(args.database)
    for shop_id, marketplace_id in shops(args.database, args.shop_id):

        def access_token(force_refresh, shop_id=shop_id):
            return get_valid_access_token(
                shop_id,
                force_refresh=force_refresh,
                database=args.database,
            )

        client = EbayRestClient(access_token)
        marketing = EbayMarketingClient(access_token)
        explicit_range = bool(args.day or args.start or args.end)
        if not explicit_range and period:
            listing_ids = [ebay_id for ebay_id, _market in active_listing_ids(shop_id, args.database)]
            refreshed = refresh_recent_orders(
                shop_id,
                client,
                period[-1],
                listing_ids=listing_ids,
                updated=updated,
                database=args.database,
            )
            print(json.dumps({"shopId": shop_id, "orderResync": refreshed}, ensure_ascii=False), flush=True)
            failures += len(refreshed["errors"])
        if not explicit_range:
            moment = datetime.now(timezone.utc)
            markets = sorted({
                market for _ebay, market in active_listing_ids(shop_id, args.database) if market
            })
            try:
                quota = read_traffic_quota()
            except Exception as exc:
                quota = TrafficQuota(state="UNKNOWN", reason=str(exc)[:200])
            for market in markets:
                if not traffic_daily_authorized(market):
                    record_traffic_audit(
                        shop_id, market, "", "marketplace",
                        title=f"Marketplace {market} refusée pour le relevé quotidien",
                        details={"status": "refused"},
                        database=args.database,
                    )
                    print(json.dumps({
                        "shopId": shop_id, "marketplace": market, "traffic": "skipped",
                        "reason": "daily traffic is not authorized",
                    }, ensure_ascii=False), flush=True)
                    continue
                plan = plan_daily_traffic(
                    shop_id, market, moment, quota=quota,
                    reserve=daily_reserve, database=args.database,
                )
                print(json.dumps({"shopId": shop_id, "dailyPlan": plan, "quota": quota.as_dict()}, ensure_ascii=False), flush=True)
                if plan["action"] != "allow":
                    if plan.get("day"):
                        schedule_daily_traffic_retry(
                            shop_id, market, str(plan["day"]),
                            updated=int(moment.timestamp()), database=args.database,
                        )
                    record_traffic_audit(
                        shop_id, market, str(plan.get("day") or ""), "quota",
                        title="Quota insuffisant avant le relevé quotidien",
                        details={"status": plan["action"], "reason": plan.get("reason") or "", "calls": plan.get("calls")},
                        database=args.database,
                    )
                    continue
                daily_reserve = int(plan.get("reserveAfter", daily_reserve))
                run_id = f"daily:{shop_id}:{market}:{plan['day']}:{int(moment.timestamp())}"
                save_quota_observation(
                    quota, plan, calls_for_one_day=int(plan.get("calls") or 0),
                    pending_days=0, now=int(time.time()), database=args.database,
                    run_id=run_id, shop_id=shop_id, phase="before", trigger="automatic_0620",
                    reserve=daily_reserve,
                )
                with analytics_collection_lock(blocking=True, timeout=180) as held:
                    if not held:
                        print("analytics lock busy; daily collection continues", file=sys.stderr)
                    result = collect_shop_day(
                        shop_id,
                        plan["day"],
                        client,
                        market,
                        updated=updated,
                        database=args.database,
                        include_traffic=True,
                        include_orders=False,
                        collected_at=moment,
                        only_marketplace=market,
                    )
                note_traffic_calls(
                    "daily",
                    int(result.get("trafficCalls") or 0),
                    now=int(time.time()),
                    database=args.database,
                )
                try:
                    after_quota = read_traffic_quota()
                except Exception as exc:
                    after_quota = TrafficQuota(state="UNKNOWN", reason=str(exc)[:200])
                save_quota_observation(
                    after_quota, {"action": "observed", "reason": "after daily collection"},
                    calls_for_one_day=int(plan.get("calls") or 0), pending_days=0,
                    now=int(time.time()), database=args.database, run_id=run_id,
                    shop_id=shop_id, phase="after", trigger="automatic_0620",
                    actual_calls=int(result.get("trafficCalls") or 0), reserve=daily_reserve,
                )
                print(json.dumps({
                    "shopId": shop_id,
                    "day": plan["day"],
                    "marketplace": market,
                    "dateRange": plan.get("dateRange"),
                    "metrics": plan.get("metrics"),
                    **result,
                }, ensure_ascii=False), flush=True)
                failures += len(result["errors"])
        for day in period:
            with analytics_collection_lock(blocking=True, timeout=180) as held:
                if not held:
                    print("analytics lock busy; daily collection continues", file=sys.stderr)
                result = collect_shop_day(
                    shop_id,
                    day,
                    client,
                    marketplace_id,
                    updated=updated,
                    database=args.database,
                    include_traffic=False,
                    collected_at=datetime.now(timezone.utc),
                )
            note_traffic_calls(
                "daily",
                int(result.get("trafficCalls") or 0),
                now=int(time.time()),
                database=args.database,
            )
            print(json.dumps({"shopId": shop_id, "day": day, **result}, ensure_ascii=False), flush=True)
            ads = collect_ad_spend(
                shop_id,
                day,
                marketing,
                marketplace_id,
                updated=int(time.time()),
                database=args.database,
            )
            print(json.dumps({"shopId": shop_id, "day": day, "ads": ads}, ensure_ascii=False), flush=True)
            outcome = finish_performance_collection(
                shop_id,
                day,
                marketplace_id,
                result["errors"],
                summary=result,
                now=int(time.time()),
                database=args.database,
            )
            print(json.dumps({"shopId": shop_id, "day": day, "retry": outcome}, ensure_ascii=False), flush=True)
            failures += len(result["errors"])
    # Retention applies only to the compact table.  The legacy table remains
    # untouched until its separately approved final removal.
    with connect_database(args.database) as conn:
        prune_daily_metrics(conn)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
