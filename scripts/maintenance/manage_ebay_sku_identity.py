#!/usr/bin/env python3
import argparse
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
os.chdir(PROJECT_ROOT)

from projects.seller_workspace.core.database import DATABASE  # noqa: E402
from projects.seller_workspace.services.ebay.sku_identity import reconcile_shop_sku_identities  # noqa: E402


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Create provider-neutral canonical SKU identities locally. "
            "This command never calls eBay and never relists an item."
        )
    )
    parser.add_argument("--shop-id", type=int, required=True)
    parser.add_argument("--database", default=DATABASE)
    args = parser.parse_args(argv)
    result = reconcile_shop_sku_identities(args.shop_id, database=args.database)
    print(f"Shop {args.shop_id}: {result.total} canonical SKU identity record(s).")
    print(f"Remote SKU already canonical: {result.canonical_remote}")
    print(f"Legacy remote aliases preserved: {result.legacy_remote_aliases}")
    print(f"Remote SKU unavailable: {result.remote_unavailable}")
    print("No eBay write performed; no listing or insertion fee can be created.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
