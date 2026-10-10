#!/usr/bin/env python3
import argparse
import os
import sys
from pathlib import Path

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

from projects.seller_workspace.services.ebay.accounts import get_shop_connection  # noqa: E402
from projects.seller_workspace.services.ebay.client import EbayApiError, EbayConfigurationError  # noqa: E402
from projects.seller_workspace.services.ebay.listing.models import ListingContractError  # noqa: E402
from projects.seller_workspace.services.ebay.listing.readiness import check_seller_readiness  # noqa: E402
from projects.seller_workspace.services.ebay.listing.schema import initialize_seller_marketplace_config_schema  # noqa: E402
from projects.seller_workspace.services.ebay.listing.seller_config import (  # noqa: E402
    SellerMarketplaceConfig,
    save_seller_marketplace_config,
)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Validate and store one eBay seller/marketplace configuration.")
    parser.add_argument("--shop-id", type=int, required=True)
    parser.add_argument(
        "--marketplace",
        choices=("EBAY_FR", "EBAY_DE", "EBAY_GB", "EBAY_US"),
        help="Configure this marketplace instead of the shop's historical default.",
    )
    parser.add_argument("--payment-policy-id", required=True)
    parser.add_argument("--fulfillment-policy-id", required=True)
    parser.add_argument("--return-policy-id", required=True)
    parser.add_argument("--inventory-location-key", required=True)
    parser.add_argument("--enable", action="store_true")
    args = parser.parse_args(argv)
    try:
        connection = get_shop_connection(args.shop_id)
        if not connection:
            raise EbayConfigurationError(f"No connected eBay account for shop {args.shop_id}")
        report = check_seller_readiness(
            args.shop_id, marketplace_id=args.marketplace
        )
        if not report.ready:
            raise EbayConfigurationError(f"Shop {args.shop_id} is not ready: {', '.join(report.missing)}")
        _require_known_id("payment policy", args.payment_policy_id, report.payment_policies)
        _require_known_id("fulfillment policy", args.fulfillment_policy_id, report.fulfillment_policies)
        _require_known_id("return policy", args.return_policy_id, report.return_policies)
        enabled_locations = tuple(value for value in report.inventory_locations if value.status in {None, "ENABLED"})
        _require_known_id("enabled inventory location", args.inventory_location_key, enabled_locations)
        result = initialize_seller_marketplace_config_schema()
        config = SellerMarketplaceConfig(
            ebay_account_id=connection.account_id,
            marketplace_id=report.marketplace_id,
            payment_policy_id=args.payment_policy_id,
            fulfillment_policy_id=args.fulfillment_policy_id,
            return_policy_id=args.return_policy_id,
            inventory_location_key=args.inventory_location_key,
            enabled=args.enable,
        )
        save_seller_marketplace_config(config)
    except (EbayApiError, EbayConfigurationError, ListingContractError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    backup = str(result.backup_path) if result.backup_path else "none (new database)"
    print(
        f"Stored eBay seller configuration for account {config.ebay_account_id}, "
        f"{config.marketplace_id}; enabled={'yes' if config.enabled else 'no'}"
    )
    print(f"SQLite backup: {backup}")
    return 0


def _require_known_id(label, selected_id, resources) -> None:
    known_ids = {resource.resource_id for resource in resources}
    if selected_id not in known_ids:
        raise EbayConfigurationError(f"Unknown {label} ID for this seller/marketplace: {selected_id}")


if __name__ == "__main__":
    raise SystemExit(main())
