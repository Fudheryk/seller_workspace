#!/usr/bin/env python3
"""Report supported eBay marketplaces usable by one connected seller."""
import argparse
import json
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

from projects.seller_workspace.services.ebay.client import EbayApiError, EbayConfigurationError  # noqa: E402
from projects.seller_workspace.services.ebay.listing.marketplace_discovery import (  # noqa: E402
    discover_shop_seller_marketplaces,
)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Read policies and inventory locations for supported eBay marketplaces; "
            "no eBay or SQLite write."
        )
    )
    parser.add_argument("--shop-id", type=int, required=True)
    parser.add_argument("--refresh", action="store_true", help="Ignore the 15-minute in-process cache")
    args = parser.parse_args(argv)
    try:
        values = discover_shop_seller_marketplaces(
            args.shop_id, refresh=args.refresh
        )
    except (EbayApiError, EbayConfigurationError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    print(json.dumps({
        "shopId": args.shop_id,
        "marketplaces": [value.to_dict() for value in values],
        "interpretation": (
            "ready means the seller has usable policies/location for this workflow; "
            "it is not an eBay entitlement declaration"
        ),
    }, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
