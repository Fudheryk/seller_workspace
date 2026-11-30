#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json

from projects.seller_workspace.services.ebay.sales_categories import (
    refresh_supplier_category_mappings,
)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Refresh cached supplier categories used by the sales category report."
    )
    parser.add_argument("--force", action="store_true", help="Refresh mappings already cached")
    parser.add_argument("--workers", type=int, default=12)
    parser.add_argument("--timeout", type=float, default=12)
    args = parser.parse_args()
    result = refresh_supplier_category_mappings(
        force=args.force, workers=args.workers, timeout=args.timeout
    )
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    # A supplier can retire or temporarily block an old category page. The
    # unresolved count is reported and retried later, but does not make the
    # whole maintenance task fail.
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
