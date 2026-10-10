#!/usr/bin/env python3
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from projects.seller_workspace.services.ebay.listing_routes import initialize_ebay_listing_routes_schema  # noqa: E402


def main() -> int:
    result = initialize_ebay_listing_routes_schema()
    backup = str(result.backup_path) if result.backup_path else "none (already initialized)"
    print("eBay listing API routes are ready.")
    print(f"SQLite backup: {backup}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
