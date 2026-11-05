#!/usr/bin/env python3
"""Collect one prepared Germany traffic pilot lot. Nothing runs without --execute."""

from __future__ import annotations

import argparse
import hashlib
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
    TRAFFIC_BACKFILL_AUTHORIZED,
    TRAFFIC_DAILY_AUTHORIZED,
)
from projects.seller_workspace.services.ebay.performance_collection import (  # noqa: E402
    active_listing_ids,
    collect_germany_pilot_lot,
    initialize_performance_collection,
    select_germany_pilot_ids,
)
from projects.seller_workspace.services.ebay.rest_client import EbayRestClient  # noqa: E402

# Twelve responses from 14–3 September and four from 2 September–30 August
# followed the reading that showed 40 used calls. Germany pilot responses are
# added from this script's own journal.
JOURNAL_BASELINE_USED = 40
JOURNALED_BEFORE_GERMANY = 16
EXPECTED = {
    1: ("395678373177", "398366006983", 200),
    2: ("398366008878", "920004595976", 200),
    3: ("920004598554", "920006620193", 177),
}
STOP_STATUSES = {401, 403, 429}


def _journaled(log_path: Path) -> int:
    extra = 0
    if log_path.exists():
        for line in log_path.read_text(encoding="utf-8").splitlines():
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            if str(item.get("path", "")).endswith("traffic_report") and item.get("status") == 200:
                extra += 1
    return JOURNALED_BEFORE_GERMANY + extra


def _full_coverage(database: str, listing_ids: list[str]) -> int:
    if not listing_ids:
        return 0
    with connect_database(database) as conn:
        row = conn.execute(
            f"""
            SELECT COUNT(*) FROM (
                SELECT ebayId FROM ebayListingDailyMetricsVertical
                WHERE shopId=1 AND day='2026-10-10'
                  AND metric IN ('impressions', 'views', 'total_impressions')
                  AND ebayId IN ({",".join("?" * len(listing_ids))})
                GROUP BY ebayId
                HAVING COUNT(DISTINCT metric)=3
            )
            """,
            tuple(listing_ids),
        ).fetchone()
    return int(row[0] if row else 0)


def _france_digest(database: str) -> str:
    with connect_database(database) as conn:
        rows = conn.execute(
            """
            SELECT m.ebayId, m.day, m.metric, m.value, m.quality, m.source, m.updated
            FROM ebayListingDailyMetricsVertical m
            JOIN ebayDiscoveredListings d
              ON d.shopId=m.shopId AND d.ebayId=m.ebayId AND d.marketplaceId='EBAY_FR'
            WHERE m.shopId=1
            ORDER BY m.ebayId, m.day, m.metric
            """
        ).fetchall()
    return hashlib.sha256(repr(rows).encode()).hexdigest()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--shop-id", type=int, default=1)
    parser.add_argument("--database", default=DATABASE)
    parser.add_argument("--lot", type=int, choices=(1, 2, 3), required=True)
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args(argv)
    initialize_performance_collection(args.database)
    listing_ids = select_germany_pilot_ids(args.shop_id, args.database)
    if args.lot == 3:
        chosen = listing_ids[400:]
    else:
        chosen = listing_ids[(args.lot - 1) * 200 : args.lot * 200]
    first_expected, last_expected, count_expected = EXPECTED[args.lot]
    earlier = listing_ids[:400]
    overlap = len(set(chosen) & set(earlier))
    stored_earlier = _full_coverage(args.database, earlier)
    stored_remainder = _full_coverage(args.database, chosen) if args.lot == 3 else 0
    active_fr = sum(1 for _ebay, market in active_listing_ids(args.shop_id, args.database) if market == "EBAY_FR")
    daily_calls = 0 if active_fr == 0 else (active_fr + 199) // 200
    reserve = max(22, 20 + daily_calls)
    quota = read_traffic_quota()
    log_path = PROJECT_ROOT / "projects" / "seller_workspace" / "runtime" / "logs" / "germany-pilot-traffic-http.log"
    used = quota.as_dict().get("used")
    remaining = quota.as_dict().get("remaining")
    absorbed = 0 if not isinstance(used, int) else max(0, used - JOURNAL_BASELINE_USED)
    uncounted = max(0, _journaled(log_path) - absorbed)
    prudent = None if not isinstance(remaining, int) else remaining - uncounted
    calls_still_required = 1 if args.lot == 3 else 3 - args.lot
    endpoints_ok = bool(chosen) and chosen[0] == first_expected and chosen[-1] == last_expected
    lots_ready = args.lot < 3 or (stored_earlier == 400 and stored_remainder == 0 and overlap == 0)
    allowed = (
        quota.as_dict().get("state") == "KNOWN"
        and isinstance(prudent, int)
        and prudent >= calls_still_required + reserve
        and len(chosen) == count_expected
        and endpoints_ok
        and lots_ready
    )
    print(json.dumps({
        "lot": args.lot,
        "population": len(listing_ids),
        "requested": len(chosen),
        "firstId": chosen[0] if chosen else "",
        "lastId": chosen[-1] if chosen else "",
        "expected": [first_expected, last_expected],
        "storedEarlier": stored_earlier,
        "storedRemainder": stored_remainder,
        "overlap": overlap,
        "reserve": reserve,
        "uncounted": uncounted,
        "prudentRemaining": prudent,
        "callsStillRequired": calls_still_required,
        "lotAllowed": allowed,
        "quota": quota.as_dict(),
        "dailyAuthorized": sorted(TRAFFIC_DAILY_AUTHORIZED),
        "backfillAuthorized": sorted(TRAFFIC_BACKFILL_AUTHORIZED),
        "execute": args.execute,
    }, ensure_ascii=False), flush=True)
    if not args.execute:
        return 0
    if not allowed:
        print(json.dumps({"stopped": "refused", "reason": "prudent budget or listing selection"}), flush=True)
        return 1
    before = _france_digest(args.database)

    def access_token(force_refresh, shop_id=args.shop_id):
        return get_valid_access_token(shop_id, force_refresh=force_refresh, database=args.database)

    client = EbayRestClient(access_token, transient_retries=0)
    with analytics_collection_lock(blocking=True, timeout=30) as held:
        if not held:
            print(json.dumps({"stopped": "analytics lock busy"}), flush=True)
            return 1
        result = collect_germany_pilot_lot(
            args.shop_id, client, args.lot, updated=int(time.time()), database=args.database,
        )
    attempts = list(client.http_attempts)
    bad = [
        item for item in attempts
        if item.get("status") in STOP_STATUSES or item.get("status") == "exception"
        or (isinstance(item.get("status"), int) and item["status"] >= 500)
    ]
    result["httpAttempts"] = attempts
    result["franceUnchanged"] = _france_digest(args.database) == before
    result["quotaAfter"] = read_traffic_quota().as_dict()
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a", encoding="utf-8") as handle:
            for item in attempts:
                handle.write(json.dumps({"lot": args.lot, **item}, ensure_ascii=False) + "\n")
    except OSError as exc:
        result["httpLogError"] = str(exc)[:200]
    print(json.dumps(result, ensure_ascii=False), flush=True)
    if bad or result.get("stopped") != "completed" or not result["franceUnchanged"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
