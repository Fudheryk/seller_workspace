"""Explicitly persist structured score anomalies; never called by page rendering."""

from __future__ import annotations

import argparse
from datetime import date, timedelta

from projects.seller_workspace.core.database import DATABASE
from projects.seller_workspace.services.ebay.performance_collection import (
    list_shop_period_performance,
    record_score_anomalies,
)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--shop", type=int, required=True)
    parser.add_argument("--day", default=(date.today() - timedelta(days=1)).isoformat())
    args = parser.parse_args()
    scores = {}
    offset = 0
    while True:
        page = list_shop_period_performance(
            args.shop,
            start_day=args.day,
            end_day=args.day,
            limit=100,
            offset=offset,
            database=DATABASE,
        )
        for row in page["rows"]:
            scores[str(row["ebayId"])] = row.get("diagnosticScore") or {}
        offset += len(page["rows"])
        if offset >= int(page["total"]) or not page["rows"]:
            break
    inserted = record_score_anomalies(args.shop, args.day, scores, database=DATABASE)
    print({"shopId": args.shop, "day": args.day, "listings": len(scores), "inserted": inserted})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
