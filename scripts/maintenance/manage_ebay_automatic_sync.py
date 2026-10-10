#!/usr/bin/env python3
import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from projects.seller_workspace.services.ebay.accounts import is_shop_api_enabled  # noqa: E402
from projects.seller_workspace.services.ebay.automatic_sync import (  # noqa: E402
    configure_automatic_sync,
    get_automatic_sync_settings,
)
from projects.seller_workspace.services.ebay.client import EbayConfigurationError  # noqa: E402


def show_status(shop_id: int) -> int:
    settings = get_automatic_sync_settings(shop_id)
    print(f"Shop {shop_id}: automatic price/stock update {'enabled' if settings.enabled else 'disabled'}")
    print(f"Interval: {settings.interval_seconds // 3600} hours")
    print(f"Last status: {settings.last_status}")
    print(f"Next due timestamp: {settings.next_due_at or 'not scheduled'}")
    if settings.last_error:
        print(f"Last error: {settings.last_error}")
    return 0


def enable(shop_id: int, confirmation: str) -> int:
    if confirmation != f"ENABLE-AUTO-{shop_id}":
        raise EbayConfigurationError(f"Confirmation must be ENABLE-AUTO-{shop_id}")
    if not is_shop_api_enabled(shop_id):
        raise EbayConfigurationError(f"Shop {shop_id} must first be connected and enabled for eBay API updates")
    configure_automatic_sync(shop_id, True)
    print(f"Shop {shop_id}: automatic price/stock update enabled every 12 hours")
    return 0


def disable(shop_id: int) -> int:
    configure_automatic_sync(shop_id, False)
    print(f"Shop {shop_id}: automatic price/stock update disabled; CSV remains available")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Manage 12-hour automatic eBay price/stock updates.")
    subparsers = parser.add_subparsers(dest="command", required=True)
    for name in ("status", "disable"):
        command = subparsers.add_parser(name)
        command.add_argument("--shop-id", type=int, required=True)
    enable_parser = subparsers.add_parser("enable")
    enable_parser.add_argument("--shop-id", type=int, required=True)
    enable_parser.add_argument("--confirm", required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "enable":
            return enable(args.shop_id, args.confirm)
        if args.command == "disable":
            return disable(args.shop_id)
        return show_status(args.shop_id)
    except (EbayConfigurationError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
