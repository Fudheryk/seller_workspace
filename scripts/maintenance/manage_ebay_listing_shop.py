#!/usr/bin/env python3
import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from projects.seller_workspace.services.ebay.listing.models import ListingContractError  # noqa: E402
from projects.seller_workspace.services.ebay.listing.shop_settings import (  # noqa: E402
    ShopIntegrationSettings,
    get_shop_integration_settings,
    save_shop_integration_settings,
)


def _switch(value: str) -> bool:
    normalized = value.strip().lower()
    if normalized not in {"yes", "no"}:
        raise argparse.ArgumentTypeError("expected yes or no")
    return normalized == "yes"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Manage eBay integration validation per shop.")
    subparsers = parser.add_subparsers(dest="command", required=True)
    status = subparsers.add_parser("status")
    status.add_argument("--shop-id", type=int, required=True)
    configure = subparsers.add_parser("configure")
    configure.add_argument("--shop-id", type=int, required=True)
    configure.add_argument("--integration-validated", type=_switch, required=True, metavar="yes|no")
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "configure":
            settings = save_shop_integration_settings(
                ShopIntegrationSettings(
                    shop_id=args.shop_id,
                    integration_validated=args.integration_validated,
                )
            )
        else:
            settings = get_shop_integration_settings(args.shop_id)
    except (ListingContractError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    print(f"Shop {settings.shop_id}")
    print(f"eBay integration validated: {'yes' if settings.integration_validated else 'no'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
