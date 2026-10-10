#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from projects.seller_workspace.core.database import DATABASE  # noqa: E402
from projects.seller_workspace.services.ebay.taxonomy.category_memory_backfill import (
    backfill_shop_category_memory,
)  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Learn eBay category mappings from active linked shop listings."
    )
    parser.add_argument("--shop-id", required=True, type=int)
    parser.add_argument("--database", default=DATABASE)
    args = parser.parse_args()
    result = backfill_shop_category_memory(
        args.shop_id,
        database=args.database,
    )
    print(
        json.dumps(
            {
                "shopId": result.shop_id,
                "scanned": result.scanned,
                "remembered": result.remembered,
                "skipped": result.skipped,
                "marketplaces": list(result.marketplaces),
                "categories": result.categories,
            },
            ensure_ascii=False,
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
