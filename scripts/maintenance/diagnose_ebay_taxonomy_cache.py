#!/usr/bin/env python3
import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from projects.seller_workspace.core.database import DATABASE  # noqa: E402
from projects.seller_workspace.services.ebay.taxonomy.repository import TaxonomyRepository  # noqa: E402


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Show the local eBay Taxonomy cache and persistent API call counters.")
    parser.add_argument("--marketplace", help="Limit the report, for example EBAY_FR")
    parser.add_argument("--database", default=DATABASE, help="SQLite database path")
    parser.add_argument("--json", action="store_true", help="Print machine-readable JSON")
    args = parser.parse_args(argv)

    stats = TaxonomyRepository(args.database).get_cache_stats(args.marketplace)
    if args.json:
        print(json.dumps({"marketplaces": [asdict(item) for item in stats]}, ensure_ascii=False, sort_keys=True))
        return 0
    if not stats:
        print("No eBay Taxonomy cache metadata found.")
        return 0
    for item in stats:
        print(
            f"{item.marketplace_id}: tree={item.category_tree_id} "
            f"version={item.category_tree_version} checked_at={item.checked_at}"
        )
        print(
            "  cache: "
            f"categories={item.current_categories}/{item.all_categories} "
            f"queries={item.current_queries}/{item.all_queries} "
            f"positive={item.positive_queries} negative={item.negative_queries}"
        )
        counters = ", ".join(f"{counter.operation}={counter.call_count}" for counter in item.api_calls)
        print(f"  API calls: {counters or 'none'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
