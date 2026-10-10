#!/usr/bin/env python3
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from projects.seller_workspace.services.ebay.sync_schema import initialize_ebay_automatic_sync_schema  # noqa: E402


def main() -> int:
    result = initialize_ebay_automatic_sync_schema()
    backup = str(result.backup_path) if result.backup_path else "none (new database)"
    print("eBay automatic synchronization schema is ready.")
    print(f"SQLite backup: {backup}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
