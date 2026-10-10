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

from projects.seller_workspace.core.database import DATABASE, sqlite3  # noqa: E402
from projects.seller_workspace.services.ebay.accounts import get_valid_access_token  # noqa: E402
from projects.seller_workspace.services.ebay.performance_collection import (  # noqa: E402
    collect_shop_day,
    finish_performance_collection,
    snapshot_known_state,
)
from projects.seller_workspace.services.ebay.rest_client import EbayRestClient  # noqa: E402


def shops(database: str, shop_id: int | None) -> list[tuple[int, str]]:
    query = "SELECT shopId, marketplaceId FROM shopEbayAccounts WHERE enabled=1"
    parameters: tuple = ()
    if shop_id is not None:
        query += " AND shopId=?"
        parameters = (shop_id,)
    with sqlite3.connect(database) as conn:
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
    args = parser.parse_args(argv)
    yesterday = datetime.now(timezone.utc).date() - timedelta(days=1)
    if args.start or args.end:
        period = day_span(args.start or yesterday, args.end or yesterday)
    else:
        period = [args.day or yesterday.isoformat()]
    updated = int(time.time())
    snapshot = snapshot_known_state(observed_at=updated, database=args.database)
    print(json.dumps({"snapshot": snapshot, "days": len(period)}, ensure_ascii=False), flush=True)
    failures = 0
    for shop_id, marketplace_id in shops(args.database, args.shop_id):
        client = EbayRestClient(
            lambda force_refresh, shop_id=shop_id: get_valid_access_token(
                shop_id,
                force_refresh=force_refresh,
                database=args.database,
            )
        )
        for day in period:
            result = collect_shop_day(
                shop_id,
                day,
                client,
                marketplace_id,
                updated=updated,
                database=args.database,
            )
            print(json.dumps({"shopId": shop_id, "day": day, **result}, ensure_ascii=False), flush=True)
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
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
