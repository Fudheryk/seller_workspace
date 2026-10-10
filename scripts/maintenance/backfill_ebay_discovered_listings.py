#!/usr/bin/env python3
"""Backfill the unified eBay listings catalog from existing local data."""

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from projects.seller_workspace.core.database import DATABASE  # noqa: E402
from projects.seller_workspace.services.ebay.discovered_listings import (  # noqa: E402
    DiscoveredListingError,
    backfill_legacy_discovered_listings,
    list_discovered_listings,
)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Backfill one shop's unified listings catalog from legacy Seller Hub "
            "imports and its latest persisted API audit. This never calls eBay."
        )
    )
    parser.add_argument("--shop-id", type=int, required=True)
    parser.add_argument("--database", default=DATABASE)
    args = parser.parse_args(argv)
    try:
        replayed = backfill_legacy_discovered_listings(
            args.shop_id, database=args.database
        )
        _, total = list_discovered_listings(
            args.shop_id, limit=1, database=args.database
        )
    except DiscoveredListingError as exc:
        parser.error(str(exc))
    print(f"Shop {args.shop_id}: unified eBay listing backfill complete")
    print(f"Seller Hub CSV observations replayed: {replayed['sellerHubCsv']}")
    print(f"API audit observations replayed: {replayed['apiAudit']}")
    print(f"Unified listings now stored: {total}")
    print("No eBay API call or remote write was performed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
