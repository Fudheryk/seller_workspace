#!/usr/bin/env python3
"""Complete 10 October and collect 7, 6 and 5 October for Germany. Nothing runs without --execute."""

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
    GERMANY_HISTORICAL_EXTRAS,
    active_listing_ids,
    archive_germany_day_observations,
    collect_germany_prepared_ids,
    initialize_performance_collection,
    select_germany_day_ids,
    select_germany_historical_ids,
)
from projects.seller_workspace.services.ebay.rest_client import EbayRestClient  # noqa: E402

JOURNAL_BASELINE_USED = 40
JOURNALED_BEFORE_GERMANY = 16
EARLIER_DAYS = ("2026-10-07", "2026-10-06", "2026-10-05")
COMPLEMENT_DAY = "2026-10-10"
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


def _digest(database: str, sql: str, params: tuple = ()) -> str:
    digest = hashlib.sha256()
    with connect_database(database) as conn:
        for row in conn.execute(sql, params):
            digest.update(repr(tuple(row)).encode("utf-8"))
    return digest.hexdigest()


def _france_digest(database: str) -> str:
    metrics = _digest(
        database,
        """
        SELECT m.ebayId, m.day, m.metric, m.value, m.quality, m.source, m.updated
        FROM ebayListingDailyMetricsVertical m
        JOIN ebayDiscoveredListings d
          ON d.shopId=m.shopId AND d.ebayId=m.ebayId AND d.marketplaceId='EBAY_FR'
        WHERE m.shopId=1 AND m.metric IN ('impressions', 'views', 'total_impressions')
        ORDER BY m.ebayId, m.day, m.metric
        """,
    )
    days = _digest(
        database,
        """
        SELECT day, status, reportStart, reportEnd, lastUpdated
        FROM ebayListingTrafficDays
        WHERE shopId=1 AND marketplaceId='EBAY_FR'
        ORDER BY day
        """,
    )
    return metrics + ":" + days


def _quota_view(log_path: Path, database: str, calls: int) -> dict:
    quota = read_traffic_quota().as_dict()
    used = quota.get("used")
    remaining = quota.get("remaining")
    absorbed = 0 if not isinstance(used, int) else max(0, used - JOURNAL_BASELINE_USED)
    uncounted = max(0, _journaled(log_path) - absorbed)
    prudent = None if not isinstance(remaining, int) else remaining - uncounted
    active_fr = sum(1 for _ebay, market in active_listing_ids(1, database) if market == "EBAY_FR")
    daily_calls = 0 if active_fr == 0 else (active_fr + 199) // 200
    reserve = max(22, 20 + daily_calls)
    return {
        "quota": quota,
        "uncounted": uncounted,
        "prudentRemaining": prudent,
        "reserve": reserve,
        "calls": calls,
        "dayAllowed": quota.get("state") == "KNOWN" and isinstance(prudent, int) and prudent >= calls + reserve,
    }


def _archive_pair(shop_id: int, day: str, database: str, ebay_ids: list[str] | None) -> tuple[dict, dict]:
    archived_at = int(time.time())
    first = archive_germany_day_observations(
        shop_id, day, archived_at=archived_at, database=database, ebay_ids=ebay_ids,
    )
    second = archive_germany_day_observations(
        shop_id, day, archived_at=archived_at + 1, database=database, ebay_ids=ebay_ids,
    )
    return first, second


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--shop-id", type=int, default=1)
    parser.add_argument("--database", default=DATABASE)
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args(argv)
    initialize_performance_collection(args.database)
    log_path = PROJECT_ROOT / "projects" / "seller_workspace" / "runtime" / "logs" / "germany-pilot-traffic-http.log"
    prepared = select_germany_historical_ids(args.shop_id, args.database)
    days = []
    for day in EARLIER_DAYS:
        selection = select_germany_day_ids(args.shop_id, day, args.database)
        days.append({key: value for key, value in selection.items() if key != "listingIds"})
    complement = list(GERMANY_HISTORICAL_EXTRAS)
    print(json.dumps({
        "complement": complement,
        "prepared": {key: value for key, value in prepared.items() if key != "listingIds"},
        "days": days,
        "budget": _quota_view(log_path, args.database, 1),
        "dailyAuthorized": sorted(TRAFFIC_DAILY_AUTHORIZED),
        "backfillAuthorized": sorted(TRAFFIC_BACKFILL_AUTHORIZED),
        "execute": args.execute,
    }, ensure_ascii=False), flush=True)
    if not args.execute:
        return 0
    if prepared.get("stopped") or any(item.get("stopped") for item in days):
        print(json.dumps({"stopped": "refused", "reason": "population"}), flush=True)
        return 1
    active = set()
    with connect_database(args.database) as conn:
        active = {
            str(row[0])
            for row in conn.execute(
                """
                SELECT ebayId FROM ebayDiscoveredListings
                WHERE shopId=? AND marketplaceId='EBAY_DE' AND remoteState='active'
                """,
                (args.shop_id,),
            )
        }
    if any(ebay_id in active for ebay_id in complement) or len(complement) != 4:
        print(json.dumps({"stopped": "refused", "reason": "complement overlaps the active set"}), flush=True)
        return 1
    before_france = _france_digest(args.database)

    def access_token(force_refresh, shop_id=args.shop_id):
        return get_valid_access_token(shop_id, force_refresh=force_refresh, database=args.database)

    client = EbayRestClient(access_token, transient_retries=0)
    with analytics_collection_lock(blocking=True, timeout=30) as held:
        if not held:
            print(json.dumps({"stopped": "analytics lock busy"}), flush=True)
            return 1
        budget = _quota_view(log_path, args.database, 1)
        print(json.dumps({"before": COMPLEMENT_DAY, **budget}, ensure_ascii=False), flush=True)
        if not budget["dayAllowed"]:
            print(json.dumps({"stopped": "quota", "day": COMPLEMENT_DAY}), flush=True)
            return 1
        try:
            first, second = _archive_pair(args.shop_id, COMPLEMENT_DAY, args.database, complement)
        except Exception as exc:
            print(json.dumps({"stopped": "archive", "reason": str(exc)[:200]}), flush=True)
            return 1
        archive_ok = second["inserted"] == 0 and second["alreadyArchived"] == first["candidates"]
        print(json.dumps({"archive": first, "archiveAgain": second, "archiveOk": archive_ok}, ensure_ascii=False), flush=True)
        if not archive_ok:
            print(json.dumps({"stopped": "archive", "day": COMPLEMENT_DAY}), flush=True)
            return 1
        started = len(client.http_attempts)
        result = collect_germany_prepared_ids(
            args.shop_id, client, COMPLEMENT_DAY, complement,
            updated=int(time.time()), database=args.database, refresh_day_status=False,
        )
        attempts = list(client.http_attempts)[started:]
        _append(log_path, COMPLEMENT_DAY, attempts)
        result["httpAttempts"] = attempts
        result["franceUnchanged"] = _france_digest(args.database) == before_france
        print(json.dumps(result, ensure_ascii=False), flush=True)
        if not _accepted(result, attempts, 1):
            return 1
        for day in EARLIER_DAYS:
            selection = select_germany_day_ids(args.shop_id, day, args.database)
            calls = int(selection.get("calls") or 0)
            budget = _quota_view(log_path, args.database, calls)
            print(json.dumps({"before": day, "population": selection.get("population"), **budget}, ensure_ascii=False), flush=True)
            if selection.get("stopped") or calls != 3 or not budget["dayAllowed"]:
                print(json.dumps({"stopped": "quota" if not budget["dayAllowed"] else "refused", "day": day}), flush=True)
                return 1
            try:
                first, second = _archive_pair(args.shop_id, day, args.database, None)
            except Exception as exc:
                print(json.dumps({"stopped": "archive", "day": day, "reason": str(exc)[:200]}), flush=True)
                return 1
            if second["inserted"] != 0 or second["alreadyArchived"] != first["candidates"]:
                print(json.dumps({"stopped": "archive", "day": day, "archive": first, "archiveAgain": second}), flush=True)
                return 1
            print(json.dumps({"archive": first, "archiveAgain": second}, ensure_ascii=False), flush=True)
            started = len(client.http_attempts)
            result = collect_germany_prepared_ids(
                args.shop_id, client, day, selection["listingIds"],
                updated=int(time.time()), database=args.database, refresh_day_status=True,
            )
            attempts = list(client.http_attempts)[started:]
            _append(log_path, day, attempts)
            result["httpAttempts"] = attempts
            result["franceUnchanged"] = _france_digest(args.database) == before_france
            print(json.dumps(result, ensure_ascii=False), flush=True)
            if not _accepted(result, attempts, calls) or result.get("status") == "validated":
                return 1
    print(json.dumps({"quotaAfter": _quota_view(log_path, args.database, 0)}, ensure_ascii=False), flush=True)
    return 0


def _append(log_path: Path, day: str, attempts: list[dict]) -> None:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as handle:
        for item in attempts:
            handle.write(json.dumps({"day": day, **item}, ensure_ascii=False) + "\n")


def _accepted(result: dict, attempts: list[dict], calls: int) -> bool:
    bad = [
        item for item in attempts
        if item.get("status") in STOP_STATUSES or item.get("status") == "exception"
        or (isinstance(item.get("status"), int) and item["status"] >= 500)
    ]
    return not bad and result.get("stopped") == "completed" and result.get("franceUnchanged") and len(attempts) == calls


if __name__ == "__main__":
    raise SystemExit(main())
