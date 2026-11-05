#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json

from projects.seller_workspace.core.database import DATABASE
from projects.seller_workspace.services.ebay.supplier_product_guard import backfill_active_policy_blocks


def main() -> int:
    parser = argparse.ArgumentParser(description="Backfill global supplier-product policy guards")
    parser.add_argument("--database", default=DATABASE)
    parser.add_argument("--apply", action="store_true", help="persist deterministic mappings")
    args = parser.parse_args()
    print(json.dumps(backfill_active_policy_blocks(apply=args.apply, database=args.database),
                     ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
