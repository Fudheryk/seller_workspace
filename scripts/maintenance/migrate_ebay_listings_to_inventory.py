#!/usr/bin/env python3
import argparse
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
os.chdir(PROJECT_ROOT)


def load_env_file(path: Path) -> None:
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


load_env_file(PROJECT_ROOT / "projects" / "infra" / ".env")

from projects.seller_workspace.services.ebay.listing_migration import migrate_shop_trading_listings  # noqa: E402


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="List or migrate eligible active Trading listings to eBay Inventory API."
    )
    parser.add_argument("--shop-id", type=int, required=True)
    parser.add_argument(
        "--listing-id",
        action="append",
        default=None,
        help=(
            "Restrict the operation to this eBay ItemID. Repeat the option to "
            "select several listings."
        ),
    )
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--confirm", default="")
    args = parser.parse_args(argv)
    if args.execute and args.confirm != f"MIGRATE-INVENTORY-{args.shop_id}":
        parser.error(f"--confirm must equal MIGRATE-INVENTORY-{args.shop_id}")
    result = migrate_shop_trading_listings(
        args.shop_id,
        execute=args.execute,
        listing_ids=args.listing_id,
    )
    if not args.execute:
        print(f"Shop {args.shop_id}: {result.attempted} Trading listing(s) eligible for an eBay migration attempt.")
        for listing_id in result.candidate_listing_ids:
            print(f"CANDIDATE {listing_id}")
        print("Dry run only; eBay eligibility is authoritative during --execute.")
        return 0
    print(f"Attempted: {result.attempted}; migrated: {result.migrated}; failed: {len(result.failed)}")
    for failure in result.failed:
        print(f"FAILED {failure}")
    return 1 if result.failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
