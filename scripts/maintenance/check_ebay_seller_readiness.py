#!/usr/bin/env python3
import argparse
import json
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

from projects.seller_workspace.services.ebay.client import EbayApiError, EbayConfigurationError  # noqa: E402
from projects.seller_workspace.services.ebay.listing.readiness import SellerReadinessReport, check_seller_readiness  # noqa: E402


def print_text_report(report: SellerReadinessReport) -> None:
    print(f"Shop {report.shop_id}: {report.marketplace_id}")
    print(f"OAuth REST scopes: {'OK' if report.scopes_ok else 'MISSING'}")
    _print_resources("Payment policies", report.payment_policies)
    _print_resources("Fulfillment policies", report.fulfillment_policies)
    _print_resources("Return policies", report.return_policies)
    _print_resources("Inventory locations", report.inventory_locations)
    print(f"Ready for Inventory listing preparation: {'yes' if report.ready else 'no'}")
    if report.missing:
        print(f"Missing: {', '.join(report.missing)}")
    for action in report.actions_required:
        print(f"Action required: {action}")


def _print_resources(label, values) -> None:
    print(f"{label}: {len(values)}")
    for value in values:
        status = f", {value.status}" if value.status else ""
        print(f"- {value.name} [{value.resource_id}{status}]")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Read eBay seller policies and locations without changing them.")
    parser.add_argument("--shop-id", type=int, required=True)
    parser.add_argument(
        "--marketplace",
        choices=("EBAY_FR", "EBAY_DE", "EBAY_GB", "EBAY_US"),
        help="Inspect this marketplace instead of the shop's historical default.",
    )
    parser.add_argument("--json", action="store_true", help="Print a machine-readable report")
    args = parser.parse_args(argv)
    try:
        report = check_seller_readiness(
            args.shop_id, marketplace_id=args.marketplace
        )
    except (EbayApiError, EbayConfigurationError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print_text_report(report)
    return 0 if report.ready else 1


if __name__ == "__main__":
    raise SystemExit(main())
