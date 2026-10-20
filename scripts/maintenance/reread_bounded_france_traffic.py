#!/usr/bin/env python3
"""Reread the France bounded days that are not yet a homogeneous Paris report.

Nothing runs without --execute. A day starts only when every one of its calls
fits above the 22-call reserve. Validated days and pending retries are not
modified.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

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
    traffic_report_is_final,
    traffic_report_matches_requested_day,
)
from projects.seller_workspace.services.ebay.performance_collection import (  # noqa: E402
    TRAFFIC_BATCH,
    fetch_traffic_report,
    parse_traffic_report,
    record_traffic_audit,
)
from projects.seller_workspace.services.ebay.rest_client import EbayRestClient  # noqa: E402

PARIS = ZoneInfo("Europe/Paris")
OLD_STAMPS = {1791656791, 1791657893}
METRICS = ("impressions", "views", "total_impressions")
DAYS = (
    "2026-10-09",
    "2026-09-10",
    "2026-09-09",
    "2026-09-08",
    "2026-09-07",
    "2026-09-06",
    "2026-09-05",
    "2026-09-04",
    "2026-09-03",
    "2026-09-02",
)
EXPECTED = {
    "2026-10-09": (246, 235),
    "2026-09-10": (71, 59),
    "2026-09-09": (7, 6),
    "2026-09-08": (5, 3),
    "2026-09-07": (3, 1),
    "2026-09-06": (3, 1),
    "2026-09-05": (3, 1),
    "2026-09-04": (2, 1),
    "2026-09-03": (2, 1),
    "2026-09-02": (4, 3),
}
RESERVE = 22
JOURNAL_BASELINE_USED = 40
JOURNALED_BEFORE_GERMANY = 16
GERMANY_LOG = PROJECT_ROOT / "projects" / "seller_workspace" / "runtime" / "logs" / "germany-pilot-traffic-http.log"
HTTP_LOG = PROJECT_ROOT / "projects" / "seller_workspace" / "runtime" / "logs" / "bounded-france-traffic-http.log"
BAD_STATUSES = {401, 403, 429, "exception"}


def _journaled(session_calls: int) -> int:
    extra = 0
    if GERMANY_LOG.exists():
        for line in GERMANY_LOG.read_text(encoding="utf-8").splitlines():
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            if str(item.get("path", "")).endswith("traffic_report") and item.get("status") == 200:
                extra += 1
    return JOURNALED_BEFORE_GERMANY + extra + int(session_calls)


def quota_view(session_calls: int) -> dict:
    quota = read_traffic_quota().as_dict()
    used = quota.get("used")
    remaining = quota.get("remaining")
    absorbed = 0 if not isinstance(used, int) else max(0, used - JOURNAL_BASELINE_USED)
    uncounted = max(0, _journaled(session_calls) - absorbed)
    prudent = None if not isinstance(remaining, int) else remaining - uncounted
    margin = None if prudent is None else prudent - RESERVE
    return {
        "quota": quota,
        "uncounted": uncounted,
        "prudent": prudent,
        "reserve": RESERVE,
        "margin": margin,
        "known": quota.get("state") == "KNOWN" and isinstance(prudent, int),
    }


def _ts(value: int) -> datetime:
    return datetime.fromtimestamp(int(value or 0), timezone.utc)


def _records(conn) -> dict:
    publish = {}
    for created, details in conn.execute(
        """
        SELECT created, detailsJson FROM ebayActivityEvents
        WHERE marketplaceId='EBAY_FR' AND action IN ('published_live', 'published_out_of_stock')
        """
    ):
        try:
            item = str(json.loads(details or "{}").get("listingId") or "")
        except json.JSONDecodeError:
            continue
        if not item:
            continue
        moment = _ts(created)
        if item not in publish or moment < publish[item]:
            publish[item] = moment
    offers = {}
    for ebay_id, published_at in conn.execute(
        """
        SELECT listingId, publishedAt FROM ebayPendingReviewOffers
        WHERE marketplaceId='EBAY_FR' AND listingId!='' AND publishedAt IS NOT NULL
        """
    ):
        moment = _ts(published_at)
        ebay_id = str(ebay_id)
        if ebay_id not in offers or moment < offers[ebay_id]:
            offers[ebay_id] = moment
    discovered = {
        str(ebay_id)
        for ebay_id, in conn.execute(
            "SELECT ebayId FROM ebayDiscoveredListings WHERE shopId=1 AND marketplaceId='EBAY_FR'"
        )
    }
    ends = {}
    for ebay_id, state, occurred in conn.execute(
        "SELECT ebayId, state, occurredAt FROM ebayListingHistory WHERE shopId=1"
    ):
        moment = _ts(occurred)
        previous = ends.get(str(ebay_id))
        if previous is None or moment < previous[0]:
            ends[str(ebay_id)] = (moment, str(state))
    starts = {}
    foreign = set()
    for ebay_id, start_time, site, market in conn.execute(
        "SELECT ebayId, startTime, site, marketplaceId FROM ebayListingStartTimes WHERE shopId=1"
    ):
        if str(site or "") not in {"", "France"} or str(market) == "EBAY_MOTORS":
            foreign.add(str(ebay_id))
            continue
        if start_time:
            starts[str(ebay_id)] = datetime.fromisoformat(str(start_time).replace("Z", "+00:00"))
    known = set(discovered) | set(publish) | set(offers) | set(starts)
    for ebay_id, created in conn.execute(
        "SELECT subjectId, MIN(created) FROM ebayActivityEvents WHERE action='listing_ended_by_seller' GROUP BY 1"
    ):
        if str(ebay_id) not in known:
            continue
        moment = _ts(created)
        previous = ends.get(str(ebay_id))
        if previous is None or moment < previous[0]:
            ends[str(ebay_id)] = (moment, "listing_ended_by_seller")
    records = {}
    for ebay_id in known - foreign:
        if ebay_id in starts:
            exist, source = starts[ebay_id], "ebay_start"
        elif ebay_id in publish:
            exist, source = publish[ebay_id], "local_publish"
        elif ebay_id in offers:
            exist, source = offers[ebay_id], "offer"
        else:
            continue
        records[ebay_id] = (exist, source, ends.get(ebay_id))
    return records


def _confirmed(records: dict, day: date) -> list[str]:
    start = datetime(day.year, day.month, day.day, tzinfo=PARIS)
    nxt = day + timedelta(days=1)
    end = datetime(nxt.year, nxt.month, nxt.day, tzinfo=PARIS)
    chosen = []
    for ebay_id, (exist, _source, ended) in records.items():
        if exist >= end:
            continue
        if ended is not None and ended[0] < start:
            continue
        if ended is not None and exist > ended[0]:
            continue
        chosen.append(ebay_id)
    return sorted(chosen)


def _needs(conn, day: str, confirmed: list[str]) -> list[str]:
    cells = {}
    if not confirmed:
        return []
    placeholders = ",".join("?" * len(confirmed))
    for ebay_id, metric, updated in conn.execute(
        f"""
        SELECT ebayId, metric, updated FROM ebayListingMetricDays
        WHERE shopId=1 AND day=? AND metric IN ('impressions','views','total_impressions')
          AND ebayId IN ({placeholders})
        """,
        (day, *confirmed),
    ):
        cells.setdefault(str(ebay_id), {})[str(metric)] = int(updated)
    needing = []
    for ebay_id in confirmed:
        present = cells.get(ebay_id, {})
        complete = len(present) == 3 and all(stamp not in OLD_STAMPS for stamp in present.values())
        if not complete:
            needing.append(ebay_id)
    return needing


def _bad_attempt(attempts: list[dict]) -> bool:
    if not attempts:
        return True
    if attempts[-1].get("status") != 200:
        return True
    return any(
        item.get("status") in BAD_STATUSES or (isinstance(item.get("status"), int) and int(item["status"]) >= 500)
        for item in attempts
        if item.get("status") != 401
    )


def _apply_day(database: str, day: str, client, confirmed: list[str], needing: list[str], updated: int) -> dict:
    batches = [needing[start : start + TRAFFIC_BATCH] for start in range(0, len(needing), TRAFFIC_BATCH)]
    parsed_rows = {}
    last_payload = {}
    calls = 0
    for batch in batches:
        before = len(client.http_attempts)
        try:
            payload = fetch_traffic_report(client, "EBAY_FR", day, batch)
        except Exception as exc:
            return {
                "stopped": "http",
                "day": day,
                "calls": calls + 1,
                "reason": str(exc)[:200],
                "httpStatus": getattr(exc, "status_code", None),
            }
        calls += 1
        fresh = list(client.http_attempts)[before:]
        if _bad_attempt(fresh):
            return {"stopped": "http", "day": day, "calls": calls, "httpStatus": fresh[-1].get("status") if fresh else None}
        echoed = str(payload.get("marketplaceId") or payload.get("marketplace_id") or "")
        if echoed and echoed != "EBAY_FR":
            return {"stopped": "marketplace", "day": day, "calls": calls, "echoed": echoed}
        if not traffic_report_matches_requested_day(payload, "EBAY_FR", day) or not traffic_report_is_final(payload, "EBAY_FR", day):
            return {
                "stopped": "range",
                "day": day,
                "calls": calls,
                "startDate": str(payload.get("startDate") or ""),
                "endDate": str(payload.get("endDate") or ""),
                "lastUpdatedDate": str(payload.get("lastUpdatedDate") or ""),
            }
        reported = {row["ebay_id"]: row for row in parse_traffic_report(payload)}
        foreign = [ebay_id for ebay_id in reported if ebay_id not in set(batch)]
        if foreign:
            return {"stopped": "unexpected", "day": day, "calls": calls, "unexpected": len(foreign)}
        for ebay_id, row in reported.items():
            parsed_rows[ebay_id] = row
        last_payload = payload
    collection = f"before_paris_reread:{day}"
    targets = {}
    for ebay_id in needing:
        row = parsed_rows.get(ebay_id)
        for metric in METRICS:
            if row is None:
                targets[(ebay_id, metric)] = (None, "missing")
            else:
                quality, value = row[metric]
                targets[(ebay_id, metric)] = (value, quality)
    with sqlite3.connect(database) as conn:
        status = conn.execute(
            "SELECT status, reportStart, reportEnd FROM ebayListingTrafficDays WHERE shopId=1 AND marketplaceId='EBAY_FR' AND day=?",
            (day,),
        ).fetchone()
        if status is None or str(status[0]) != "bounded":
            return {"stopped": "status", "day": day, "calls": calls, "status": None if status is None else status[0]}
        current = {}
        placeholders = ",".join("?" * len(needing))
        for ebay_id, metric, value, quality, source, observed_at in conn.execute(
            f"""
            SELECT ebayId, metric, value, quality, source, updated FROM ebayListingMetricDays
            WHERE shopId=1 AND day=? AND metric IN ('impressions','views','total_impressions')
              AND ebayId IN ({placeholders})
            """,
            (day, *needing),
        ):
            current[(str(ebay_id), str(metric))] = (value, str(quality), str(source), int(observed_at))
        archived = 0
        for (ebay_id, metric), (value, quality, source, observed_at) in current.items():
            cursor = conn.execute(
                """
                INSERT INTO ebayListingTrafficObservationArchive (
                    shopId, marketplaceId, ebayId, day, metric, value, quality,
                    source, observedAt, collectionId, archivedAt
                ) VALUES (1, 'EBAY_FR', ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(shopId, marketplaceId, ebayId, day, metric, observedAt) DO NOTHING
                """,
                (ebay_id, day, metric, value, quality, source, int(observed_at), collection, int(updated)),
            )
            archived += int(cursor.rowcount or 0)
        for (ebay_id, metric), (value, quality, source, observed_at) in current.items():
            kept = conn.execute(
                """
                SELECT value, quality FROM ebayListingTrafficObservationArchive
                WHERE shopId=1 AND marketplaceId='EBAY_FR' AND ebayId=? AND day=? AND metric=? AND observedAt=?
                """,
                (ebay_id, day, metric, int(observed_at)),
            ).fetchone()
            if kept is None or (kept[0], str(kept[1])) != (value, quality):
                conn.rollback()
                return {"stopped": "archive", "day": day, "calls": calls}
        for (ebay_id, metric), (value, quality) in targets.items():
            conn.execute(
                """
                INSERT INTO ebayListingMetricDays
                    (shopId, ebayId, day, metric, value, quality, source, updated)
                VALUES (1, ?, ?, ?, ?, ?, 'ebay_analytics', ?)
                ON CONFLICT(shopId, ebayId, day, metric) DO UPDATE SET
                    value=excluded.value, quality=excluded.quality,
                    source=excluded.source, updated=excluded.updated
                """,
                (ebay_id, day, metric, value, quality, int(updated)),
            )
        mismatch = 0
        for (ebay_id, metric), (value, quality) in targets.items():
            stored = conn.execute(
                """
                SELECT value, quality, updated FROM ebayListingMetricDays
                WHERE shopId=1 AND ebayId=? AND day=? AND metric=?
                """,
                (ebay_id, day, metric),
            ).fetchone()
            if stored is None or (stored[0], str(stored[1]), int(stored[2])) != (value, quality, int(updated)):
                mismatch += 1
        if mismatch:
            conn.rollback()
            return {"stopped": "verify", "day": day, "calls": calls, "mismatch": mismatch}
        again = 0
        for (ebay_id, metric), (value, quality) in targets.items():
            stored = conn.execute(
                """
                SELECT value, quality, updated FROM ebayListingMetricDays
                WHERE shopId=1 AND ebayId=? AND day=? AND metric=?
                """,
                (ebay_id, day, metric),
            ).fetchone()
            if (stored[0], str(stored[1]), int(stored[2])) != (value, quality, int(updated)):
                again += 1
        remaining = _needs(conn, day, confirmed)
        homogeneous = not remaining
        if homogeneous:
            conn.execute(
                """
                UPDATE ebayListingTrafficDays
                SET status='unconfirmed', lastUpdated=?
                WHERE shopId=1 AND marketplaceId='EBAY_FR' AND day=? AND status='bounded'
                """,
                (str(last_payload.get("lastUpdatedDate") or ""), day),
            )
        conn.commit()
    return {
        "stopped": "completed",
        "day": day,
        "calls": calls,
        "requested": len(needing),
        "returned": len(parsed_rows),
        "absent": len(needing) - len(parsed_rows),
        "archived": archived,
        "alreadyCurrent": len(current),
        "idempotentMismatch": again,
        "homogeneous": homogeneous,
        "status": "unconfirmed" if homogeneous else "bounded",
        "validated": False,
        "remainingNeeds": len(remaining),
        "startDate": str(last_payload.get("startDate") or ""),
        "endDate": str(last_payload.get("endDate") or ""),
        "lastUpdatedDate": str(last_payload.get("lastUpdatedDate") or ""),
        "confirmed": len(confirmed),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", default=DATABASE)
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args(argv)
    session_calls = 0
    view = quota_view(session_calls)
    print(json.dumps({"quotaBefore": view}, ensure_ascii=False, default=str), flush=True)
    if not args.execute:
        return 0
    with sqlite3.connect(args.database) as conn:
        records = _records(conn)
        pending_before = conn.execute(
            "SELECT COUNT(*) FROM ebayListingPerformanceRetries WHERE status='pending'"
        ).fetchone()[0]
        validated_before = conn.execute(
            "SELECT marketplaceId, day, status FROM ebayListingTrafficDays WHERE status='validated' ORDER BY 1, 2"
        ).fetchall()
    results = []

    def token(force_refresh: bool) -> str:
        return get_valid_access_token(1, force_refresh=force_refresh, database=args.database)

    client = EbayRestClient(token, transient_retries=0)
    with analytics_collection_lock(blocking=True, timeout=30) as held:
        if not held:
            print(json.dumps({"stopped": "analytics lock busy"}), flush=True)
            return 1
        for day in DAYS:
            view = quota_view(session_calls)
            with sqlite3.connect(args.database) as conn:
                confirmed = _confirmed(records, date.fromisoformat(day))
                needing = _needs(conn, day, confirmed)
            calls = 0 if not needing else (len(needing) + TRAFFIC_BATCH - 1) // TRAFFIC_BATCH
            allowed = view["known"] and view["margin"] is not None and view["margin"] >= calls and calls > 0
            print(json.dumps({
                "day": day, "confirmed": len(confirmed), "needs": len(needing), "calls": calls,
                "margin": view["margin"], "allowed": allowed,
            }, ensure_ascii=False), flush=True)
            expected = EXPECTED[day]
            if (len(confirmed), len(needing)) != expected:
                results.append({
                    "stopped": "population",
                    "day": day,
                    "confirmed": len(confirmed),
                    "needs": len(needing),
                    "expected": expected,
                })
                break
            if calls == 0:
                continue
            if not allowed:
                results.append({"stopped": "quota", "day": day, "calls": 0, "required": calls, "margin": view["margin"]})
                break
            outcome = _apply_day(args.database, day, client, confirmed, needing, int(time.time()))
            session_calls += int(outcome.get("calls") or 0)
            results.append(outcome)
            if outcome.get("stopped") != "completed" or not outcome.get("homogeneous"):
                break
            with sqlite3.connect(args.database) as conn:
                second = _needs(conn, day, confirmed)
            outcome["secondPassNeeds"] = len(second)
            if outcome.get("homogeneous") and second:
                results.append({"stopped": "idempotence", "day": day, "secondPassNeeds": len(second)})
                break
            record_traffic_audit(
                1, "EBAY_FR", day, "collected",
                title=f"Relecture Traffic EBAY_FR {day}",
                details={
                    "requested": outcome["requested"],
                    "returned": outcome["returned"],
                    "absent": outcome["absent"],
                    "calls": outcome["calls"],
                    "status": outcome["status"],
                    "validated": False,
                    "sellerHubCompared": False,
                    "startDate": outcome["startDate"],
                    "endDate": outcome["endDate"],
                    "lastUpdatedDate": outcome["lastUpdatedDate"],
                    "archived": outcome["archived"],
                    "homogeneous": outcome["homogeneous"],
                },
                outcome="success",
                suffix=f"reread-{day}",
                database=args.database,
            )
    with sqlite3.connect(args.database) as conn:
        pending_after = conn.execute(
            "SELECT COUNT(*) FROM ebayListingPerformanceRetries WHERE status='pending'"
        ).fetchone()[0]
        validated_after = conn.execute(
            "SELECT marketplaceId, day, status FROM ebayListingTrafficDays WHERE status='validated' ORDER BY 1, 2"
        ).fetchall()
    try:
        HTTP_LOG.parent.mkdir(parents=True, exist_ok=True)
        with HTTP_LOG.open("a", encoding="utf-8") as handle:
            for item in client.http_attempts:
                handle.write(json.dumps({"lot": "bounded-reread", **item}, ensure_ascii=False) + "\n")
    except OSError as exc:
        results.append({"httpLogError": str(exc)[:200]})
    print(json.dumps({
        "results": results,
        "sessionCalls": session_calls,
        "quotaAfter": quota_view(session_calls),
        "pendingUnchanged": pending_before == pending_after,
        "pending": pending_after,
        "validatedUnchanged": validated_before == validated_after,
        "validatedDays": len(validated_after),
    }, ensure_ascii=False, default=str), flush=True)
    return 0 if all(item.get("stopped") in {"completed", "quota"} for item in results if "stopped" in item) else 1


if __name__ == "__main__":
    raise SystemExit(main())
