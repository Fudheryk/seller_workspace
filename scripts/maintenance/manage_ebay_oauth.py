#!/usr/bin/env python3
import argparse
import os
import secrets
import sys
import time
from pathlib import Path
from urllib.parse import urlencode

PROJECT_ROOT = Path(__file__).resolve().parents[4]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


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

from projects.seller_workspace.services.ebay.accounts import (  # noqa: E402
    configure_shop_api,
    create_connect_grant,
    get_shop_connection,
    schedule_shop_enrollment_discovery,
    validate_encryption_configuration,
)
from projects.seller_workspace.services.ebay.client import EbayConfigurationError  # noqa: E402
from projects.seller_workspace.services.ebay.api_migration import (  # noqa: E402
    ApiMigrationError,
    ensure_api_activation_allowed,
)
from projects.seller_workspace.services.ebay.config import load_ebay_oauth_config  # noqa: E402
from projects.seller_workspace.services.ebay.listing.item_draft import has_item_draft_compatible_scope  # noqa: E402
from projects.seller_workspace.services.ebay.service import get_shop_ebay_marketplace, get_shop_ebay_site_id  # noqa: E402

GRANT_LIFETIME_SECONDS = 600


def create_connect_url(shop_id: int) -> int:
    load_ebay_oauth_config()
    validate_encryption_configuration()
    site_id = get_shop_ebay_site_id(shop_id)
    marketplace = get_shop_ebay_marketplace(shop_id)
    grant = secrets.token_urlsafe(32)
    create_connect_grant(shop_id, grant, int(time.time()) + GRANT_LIFETIME_SECONDS)
    base_url = os.getenv("EBAY_OAUTH_PUBLIC_BASE_URL", "https://w3line.pro").rstrip("/")
    print(f"Shop {shop_id}: {marketplace}, site ID {site_id}")
    print("Open this one-time URL within 10 minutes:")
    print(f"{base_url}/ebay/connect?{urlencode({'grant': grant})}")
    return 0


def show_status(shop_id: int) -> int:
    connection = get_shop_connection(shop_id)
    if not connection:
        print(f"Shop {shop_id}: no connected eBay account")
        return 1
    print(f"Shop {shop_id}: connected ({connection.environment})")
    print(f"API enabled: {'yes' if connection.enabled else 'no'}")
    print(f"Update mode: {connection.update_mode}")
    print(f"Maximum updates per run: {connection.max_updates_per_run}")
    print(f"Zero quantity allowed: {'yes' if connection.allow_zero_quantity else 'no'}")
    print(f"Seller draft-compatible scope: {'yes' if has_item_draft_compatible_scope(connection.scopes) else 'no'}")
    print(
        "Promoted Listings (sell.marketing): "
        + (
            "yes"
            if "https://api.ebay.com/oauth/api_scope/sell.marketing"
            in set(connection.scopes.split())
            else "no"
        )
    )
    return 0


def activate_api(shop_id: int, max_updates: int, allow_zero: bool, confirmation: str) -> int:
    if confirmation != f"ENABLE-{shop_id}":
        raise EbayConfigurationError(f"Confirmation must be ENABLE-{shop_id}")
    ensure_api_activation_allowed(shop_id)
    configure_shop_api(shop_id, True, "api", max_updates, allow_zero)
    print(f"Shop {shop_id}: eBay API enabled")
    print(f"Maximum updates per run: {max_updates}")
    print(f"Zero quantity allowed: {'yes' if allow_zero else 'no'}")
    return 0


def deactivate_api(shop_id: int) -> int:
    connection = get_shop_connection(shop_id)
    max_updates = connection.max_updates_per_run if connection else 1
    configure_shop_api(shop_id, False, "dry_run", max_updates, False)
    print(f"Shop {shop_id}: eBay writes disabled; read-only API mode retained")
    return 0


def schedule_discovery(shop_id: int) -> int:
    if get_shop_connection(shop_id) is None:
        raise EbayConfigurationError(f"No connected eBay account for shop {shop_id}")
    state = schedule_shop_enrollment_discovery(shop_id)
    print(f"Shop {shop_id}: marketplace/listing discovery scheduled")
    print(f"Status: {state.status}; next attempt timestamp: {state.next_attempt_at}")
    print("API write mode was not changed")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Manage eBay seller OAuth connections without exposing shop tokens.")
    subparsers = parser.add_subparsers(dest="command", required=True)
    for name in ("connect-url", "status", "deactivate", "schedule-discovery"):
        command = subparsers.add_parser(name)
        command.add_argument("--shop-id", type=int, required=True)
    activate = subparsers.add_parser("activate")
    activate.add_argument("--shop-id", type=int, required=True)
    activate.add_argument("--max-updates", type=int, required=True)
    activate.add_argument("--allow-zero", action="store_true")
    activate.add_argument("--confirm", required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "connect-url":
            return create_connect_url(args.shop_id)
        if args.command == "activate":
            return activate_api(args.shop_id, args.max_updates, args.allow_zero, args.confirm)
        if args.command == "deactivate":
            return deactivate_api(args.shop_id)
        if args.command == "schedule-discovery":
            return schedule_discovery(args.shop_id)
        return show_status(args.shop_id)
    except (ApiMigrationError, EbayConfigurationError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
