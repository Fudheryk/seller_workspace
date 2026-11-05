#!/usr/bin/env python3
"""Collect the prepared Germany days of 8 and 9 October. Nothing runs without --execute."""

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
    archive_germany_day_observations,
    collect_germany_historical_day,
    initialize_performance_collection,
    select_germany_historical_ids,
)
from projects.seller_workspace.services.ebay.rest_client import EbayRestClient  # noqa: E402

JOURNAL_BASELINE_USED = 40
JOURNALED_BEFORE_GERMANY = 16
DAYS = ("2026-10-08", "2026-10-09")
ARCHIVE_DAY = "2026-10-09"
CALLS_PER_DAY = 3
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
    return _digest(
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


def _observed_rows(database: str, day: str) -> list[tuple]:
    with connect_database(database) as conn:
        return list(conn.execute(
            """
            SELECT m.ebayId, m.metric, m.value, m.quality, m.source, m.updated
            FROM ebayListingDailyMetricsVertical m
            WHERE m.shopId=1 AND m.day=? AND m.quality='observed'
              AND m.metric IN ('impressions', 'views', 'total_impressions')
              AND (
                EXISTS (
                    SELECT 1 FROM ebayDiscoveredListings d
                    WHERE d.shopId=m.shopId AND d.ebayId=m.ebayId AND d.marketplaceId='EBAY_DE'
                )
                OR EXISTS (
                    SELECT 1 FROM ebayListingHistory h
                    WHERE h.shopId=m.shopId AND h.ebayId=m.ebayId AND h.marketplaceId='EBAY_DE'
                )
              )
            ORDER BY m.ebayId, m.metric
            """,
            (day,),
        ))


def _same_observations(database: str, day: str, previous: list[tuple]) -> bool:
    current = {(row[0], row[1]): row for row in _observed_rows(database, day)}
    return all(current.get((row[0], row[1])) == row for row in previous)


def _quota_view(log_path: Path) -> dict:
    quota = read_traffic_quota().as_dict()
    used = quota.get("used")
    remaining = quota.get("remaining")
    absorbed = 0 if not isinstance(used, int) else max(0, used - JOURNAL_BASELINE_USED)
    uncounted = max(0, _journaled(log_path) - absorbed)
    prudent = None if not isinstance(remaining, int) else remaining - uncounted
    active_fr = sum(1 for _ebay, market in active_listing_ids(1, DATABASE) if market == "EBAY_FR")
    daily_calls = 0 if active_fr == 0 else (active_fr + 199) // 200
    reserve = max(22, 20 + daily_calls)
    return {
        "quota": quota,
        "uncounted": uncounted,
        "prudentRemaining": prudent,
        "reserve": reserve,
        "dayAllowed": quota.get("state") == "KNOWN" and isinstance(prudent, int) and prudent >= CALLS_PER_DAY + reserve,
    }


def _archive_is_clean(database: str, archived_at: int) -> bool:
    with connect_database(database) as conn:
        markets = {
            str(row[0])
            for row in conn.execute(
                """
                SELECT DISTINCT marketplaceId FROM ebayListingTrafficObservationArchive
                WHERE shopId=1 AND day=? AND archivedAt=?
                """,
                (ARCHIVE_DAY, int(archived_at)),
            )
        }
        foreign = conn.execute(
            """
            SELECT COUNT(*) FROM ebayListingTrafficObservationArchive a
            JOIN ebayDiscoveredListings d
              ON d.shopId=a.shopId AND d.ebayId=a.ebayId
             AND d.marketplaceId IN ('EBAY_FR', 'EBAY_US')
            WHERE a.shopId=1 AND a.day=? AND a.archivedAt=?
            """,
            (ARCHIVE_DAY, int(archived_at)),
        ).fetchone()
    return markets <= {"EBAY_DE"} and int(foreign[0] if foreign else 0) == 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--shop-id", type=int, default=1)
    parser.add_argument("--database", default=DATABASE)
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args(argv)
    initialize_performance_collection(args.database)
    selection = select_germany_historical_ids(args.shop_id, args.database)
    log_path = PROJECT_ROOT / "projects" / "seller_workspace" / "runtime" / "logs" / "germany-pilot-traffic-http.log"
    budget = _quota_view(log_path)
    print(json.dumps({
        "selection": {key: value for key, value in selection.items() if key != "listingIds"},
        "days": list(DAYS),
        "callsPerDay": CALLS_PER_DAY,
        **budget,
        "dailyAuthorized": sorted(TRAFFIC_DAILY_AUTHORIZED),
        "backfillAuthorized": sorted(TRAFFIC_BACKFILL_AUTHORIZED),
        "execute": args.execute,
    }, ensure_ascii=False), flush=True)
    if not args.execute:
        return 0
    if selection.get("stopped"):
        print(json.dumps({"stopped": "refused", "reason": selection.get("reason")}), flush=True)
        return 1
    before_observed = _observed_rows(args.database, ARCHIVE_DAY)
    before_france = _france_digest(args.database)
    archived_at = int(time.time())
    try:
        first = archive_germany_day_observations(
            args.shop_id, ARCHIVE_DAY, archived_at=archived_at, database=args.database,
        )
        second = archive_germany_day_observations(
            args.shop_id, ARCHIVE_DAY, archived_at=archived_at + 1, database=args.database,
        )
    except Exception as exc:
        print(json.dumps({"stopped": "archive", "reason": str(exc)[:200]}), flush=True)
        return 1
    archive_ok = (
        first["candidates"] > 0
        and second["inserted"] == 0
        and second["alreadyArchived"] == first["candidates"]
        and _same_observations(args.database, ARCHIVE_DAY, before_observed)
        and _france_digest(args.database) == before_france
        and _archive_is_clean(args.database, archived_at)
    )
    print(json.dumps({"archive": first, "archiveAgain": second, "archiveOk": archive_ok}, ensure_ascii=False), flush=True)
    if not archive_ok:
        print(json.dumps({"stopped": "archive", "reason": "archive was not idempotent or mixed another marketplace"}), flush=True)
        return 1
    if not budget["dayAllowed"]:
        print(json.dumps({"stopped": "quota", "day": DAYS[0]}), flush=True)
        return 1

    def access_token(force_refresh, shop_id=args.shop_id):
        return get_valid_access_token(shop_id, force_refresh=force_refresh, database=args.database)

    client = EbayRestClient(access_token, transient_retries=0)
    results = []
    with analytics_collection_lock(blocking=True, timeout=30) as held:
        if not held:
            print(json.dumps({"stopped": "analytics lock busy"}), flush=True)
            return 1
        for day in DAYS:
            fresh_budget = _quota_view(log_path)
            print(json.dumps({"beforeDay": day, **fresh_budget}, ensure_ascii=False), flush=True)
            if not fresh_budget["dayAllowed"]:
                print(json.dumps({"stopped": "quota", "day": day}), flush=True)
                return 1
            started = len(client.http_attempts)
            result = collect_germany_historical_day(
                args.shop_id, client, day, updated=int(time.time()), database=args.database,
            )
            attempts = list(client.http_attempts)[started:]
            try:
                log_path.parent.mkdir(parents=True, exist_ok=True)
                with log_path.open("a", encoding="utf-8") as handle:
                    for item in attempts:
                        handle.write(json.dumps({"day": day, **item}, ensure_ascii=False) + "\n")
            except OSError as exc:
                result["httpLogError"] = str(exc)[:200]
            result["httpAttempts"] = attempts
            result["franceUnchanged"] = _france_digest(args.database) == before_france
            result["october9ObservationsUnchanged"] = _same_observations(args.database, ARCHIVE_DAY, before_observed)
            results.append(result)
            print(json.dumps(result, ensure_ascii=False), flush=True)
            bad = [
                item for item in attempts
                if item.get("status") in STOP_STATUSES or item.get("status") == "exception"
                or (isinstance(item.get("status"), int) and item["status"] >= 500)
            ]
            if bad or result.get("stopped") != "completed" or not result["franceUnchanged"] or not result["october9ObservationsUnchanged"]:
                return 1
            if len(attempts) != CALLS_PER_DAY:
                print(json.dumps({"stopped": "calls", "day": day, "calls": len(attempts)}), flush=True)
                return 1
    print(json.dumps({"quotaAfter": _quota_view(log_path), "days": [item["day"] for item in results]}, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
