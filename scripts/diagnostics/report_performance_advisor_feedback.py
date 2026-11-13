#!/usr/bin/env python3
"""Read-only aggregate of Performance Advisor operator feedback."""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from projects.seller_workspace.core.database import DATABASE
from projects.seller_workspace.services.ebay.performance_feedback import performance_feedback_report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", default=DATABASE)
    parser.add_argument("--shop-id", type=int)
    parser.add_argument("--days", type=int, default=28)
    args = parser.parse_args()
    if args.days <= 0:
        parser.error("--days must be positive")
    report = performance_feedback_report(
        shop_id=args.shop_id,
        since=int(time.time()) - args.days * 24 * 60 * 60,
        database=Path(args.database),
    )
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
