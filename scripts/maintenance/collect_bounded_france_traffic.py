#!/usr/bin/env python3
"""Collect one explicit France traffic lot. The default lot is 9 October back to 5."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from projects.seller_workspace.core.database import connect_database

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

from projects.seller_workspace.core.database import DATABASE, sqlite3  # noqa: E402
from projects.seller_workspace.services.ebay.accounts import get_valid_access_token  # noqa: E402
from projects.seller_workspace.services.ebay.ebay_api_quota import (  # noqa: E402
    analytics_collection_lock,
    read_traffic_quota,
)
from projects.seller_workspace.services.ebay.marketplace_calendar import (  # noqa: E402
    LOCAL_TRAFFIC_RANGE_VALIDATED,
    TRAFFIC_BACKFILL_AUTHORIZED,
    TRAFFIC_DAILY_AUTHORIZED,
)
from projects.seller_workspace.services.ebay.performance_collection import (  # noqa: E402
    BOUNDED_BACKFILL_CALL_BUDGET,
    FRANCE_BOUNDED_BACKFILL_DAYS,
    NEXT_FRANCE_BACKFILL_CALL_BUDGET,
    NEXT_FRANCE_BACKFILL_DAYS,
    RESTART_FRANCE_LOT1_CALL_BUDGET,
    RESTART_FRANCE_LOT1_DAYS,
    RESTART_FRANCE_LOT2_CALL_BUDGET,
    RESTART_FRANCE_LOT2_DAYS,
    RESTART_FRANCE_LOT3_CALL_BUDGET,
    RESTART_FRANCE_LOT3_DAYS,
    SEPTEMBER_FRANCE_BACKFILL_CALL_BUDGET,
    SEPTEMBER_FRANCE_BACKFILL_DAYS,
    TRAFFIC_BATCH,
    active_listing_ids,
    collect_bounded_france_traffic,
    select_france_restart_lot1_listings,
    select_france_restart_lot2_listings,
    select_france_restart_lot3_listings,
)
from projects.seller_workspace.services.ebay.rest_client import EbayRestClient  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--shop-id", type=int, default=1)
    parser.add_argument("--database", default=DATABASE)
    parser.add_argument(
        "--lot",
        choices=("previous", "next", "september", "restart-1", "restart-2", "restart-3"),
        default="previous",
    )
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args(argv)
    if args.lot == "next":
        days = NEXT_FRANCE_BACKFILL_DAYS
        max_calls = NEXT_FRANCE_BACKFILL_CALL_BUDGET
    elif args.lot == "september":
        days = SEPTEMBER_FRANCE_BACKFILL_DAYS
        max_calls = SEPTEMBER_FRANCE_BACKFILL_CALL_BUDGET
    elif args.lot == "restart-1":
        days = RESTART_FRANCE_LOT1_DAYS
        max_calls = RESTART_FRANCE_LOT1_CALL_BUDGET
    elif args.lot == "restart-2":
        days = RESTART_FRANCE_LOT2_DAYS
        max_calls = RESTART_FRANCE_LOT2_CALL_BUDGET
    elif args.lot == "restart-3":
        days = RESTART_FRANCE_LOT3_DAYS
        max_calls = RESTART_FRANCE_LOT3_CALL_BUDGET
    else:
        days = FRANCE_BOUNDED_BACKFILL_DAYS
        max_calls = BOUNDED_BACKFILL_CALL_BUDGET
    quota = read_traffic_quota()
    selection = None
    if args.lot == "restart-1":
        selection = select_france_restart_lot1_listings(args.shop_id, args.database)
    elif args.lot == "restart-2":
        selection = select_france_restart_lot2_listings(args.shop_id, args.database)
    elif args.lot == "restart-3":
        selection = select_france_restart_lot3_listings(args.shop_id, args.database)
    if args.lot in {"restart-1", "restart-2", "restart-3"}:
        listed = len(selection["listingIds"])
        day_calls = 0 if listed == 0 else (listed + TRAFFIC_BATCH - 1) // TRAFFIC_BATCH
        active = sum(1 for _ebay, market in active_listing_ids(args.shop_id, args.database) if market == "EBAY_FR")
        active_daily = 0 if active == 0 else (active + TRAFFIC_BATCH - 1) // TRAFFIC_BATCH
        reserve = 20 + max(day_calls, active_daily)
        used = quota.as_dict().get("used")
        remaining = quota.as_dict().get("remaining")
        # Journaled successes still possibly outside getRateLimits.
        # Lots 1 and 2 use the 20 calls that followed the reading at 20 used.
        # Lot 3 uses the 12 calls that followed the reading at 40 used.
        baseline_used = 40 if args.lot == "restart-3" else 20
        journaled_after = 12 if args.lot == "restart-3" else 20
        uncounted = 0
        if isinstance(used, int):
            uncounted = max(0, journaled_after - max(0, used - baseline_used))
        prudent = None if not isinstance(remaining, int) else remaining - uncounted
        planned = day_calls * len(days)
        allowed = (
            quota.as_dict().get("state") == "KNOWN"
            and isinstance(prudent, int)
            and 0 < planned <= max_calls
            and prudent >= max_calls + reserve
        )
        print(json.dumps({
            "selection": {key: selection[key] for key in ("knownIds", "included", "excluded", "coverage")},
            "dayCalls": day_calls,
            "plannedCalls": planned,
            "reserve": reserve,
            "uncountedSeptemberCalls": uncounted,
            "prudentRemaining": prudent,
            "lotAllowed": allowed,
        }, ensure_ascii=False), flush=True)
        if args.execute and not allowed:
            print(json.dumps({"stopped": "refused", "reason": "prudent budget does not cover this lot"}), flush=True)
            return 1
    with connect_database(args.database) as conn:
        pending = conn.execute(
            "SELECT day, marketplaceId, status FROM ebayListingPerformanceRetries WHERE status='pending' ORDER BY day"
        ).fetchall()
    print(json.dumps({
        "quota": quota.as_dict(),
        "dailyAuthorized": sorted(TRAFFIC_DAILY_AUTHORIZED),
        "backfillAuthorized": sorted(TRAFFIC_BACKFILL_AUTHORIZED),
        "globalLock": LOCAL_TRAFFIC_RANGE_VALIDATED,
        "lot": args.lot,
        "days": list(days),
        "maxCalls": max_calls,
        "pendingRetries": len(pending),
        "execute": args.execute,
    }, ensure_ascii=False), flush=True)
    if not args.execute:
        return 0

    def access_token(force_refresh, shop_id=args.shop_id):
        return get_valid_access_token(
            shop_id, force_refresh=force_refresh, database=args.database,
        )

    client = EbayRestClient(access_token, transient_retries=0)
    with analytics_collection_lock(blocking=True, timeout=30) as held:
        if not held:
            print(json.dumps({"stopped": "analytics lock busy"}), flush=True)
            return 1
        result = collect_bounded_france_traffic(
            args.shop_id,
            client,
            updated=int(time.time()),
            database=args.database,
            days=days,
            max_calls=max_calls,
        )
    with connect_database(args.database) as conn:
        pending_after = conn.execute(
            "SELECT day, marketplaceId, status FROM ebayListingPerformanceRetries WHERE status='pending' ORDER BY day"
        ).fetchall()
    quota_after = read_traffic_quota()
    attempts = list(client.http_attempts)
    result["pendingRetriesAfter"] = len(pending_after)
    result["pendingRetriesUnchanged"] = pending == pending_after
    result["backfillAuthorized"] = sorted(TRAFFIC_BACKFILL_AUTHORIZED)
    result["globalLock"] = LOCAL_TRAFFIC_RANGE_VALIDATED
    result["quotaBefore"] = quota.as_dict()
    result["quotaAfter"] = quota_after.as_dict()
    result["httpAttempts"] = attempts
    result["httpAttemptCount"] = len(attempts)
    result["successfulReports"] = sum(
        1 for item in attempts
        if str(item.get("path", "")).endswith("traffic_report") and item.get("status") == 200
    )
    log_path = PROJECT_ROOT / "projects" / "seller_workspace" / "runtime" / "logs" / "bounded-france-traffic-http.log"
    try:
        with log_path.open("a", encoding="utf-8") as handle:
            for item in attempts:
                handle.write(json.dumps({"lot": args.lot, **item}, ensure_ascii=False) + "\n")
            handle.write(json.dumps({
                "lot": args.lot,
                "event": "quota",
                "before": quota.as_dict(),
                "after": quota_after.as_dict(),
                "httpAttemptCount": len(attempts),
                "successfulReports": result["successfulReports"],
            }, ensure_ascii=False) + "\n")
    except OSError as exc:
        result["httpLogError"] = str(exc)[:200]
    print(json.dumps(result, ensure_ascii=False), flush=True)
    return 0 if result.get("stopped") in {"completed", "quota", "budget"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
