#!/usr/bin/env python3
"""Diagnose and explicitly configure prerequisites for one connected eBay seller."""
from __future__ import annotations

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
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


load_env_file(PROJECT_ROOT / "projects" / "infra" / ".env")

from projects.seller_workspace.core.database import DATABASE  # noqa: E402
from projects.seller_workspace.services.ebay.accounts import (  # noqa: E402
    get_connected_shop_marketplace,
    get_shop_connection,
    get_valid_access_token,
)
from projects.seller_workspace.services.ebay.client import EbayApiError, EbayConfigurationError  # noqa: E402
from projects.seller_workspace.services.ebay.inventory_client import EbayInventoryClient  # noqa: E402
from projects.seller_workspace.services.ebay.listing.config import require_listing_creation_enabled  # noqa: E402
from projects.seller_workspace.services.ebay.listing.models import ListingContractError  # noqa: E402
from projects.seller_workspace.services.ebay.listing.readiness import check_seller_readiness  # noqa: E402
from projects.seller_workspace.services.ebay.listing.seller_onboarding import (  # noqa: E402
    BUSINESS_POLICIES_PROGRAM,
    SellerOnboardingClient,
    build_inventory_location,
    inspect_onboarding,
    policy_input_templates,
    validate_policy_payload,
)


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(
        description="Inspect OAuth, opt in to Business Policies and create seller-supplied policies/location."
    )
    root.add_argument("--database", default=DATABASE, help="SQLite database path")
    sub = root.add_subparsers(dest="command", required=True)
    status = sub.add_parser("status", help="Read OAuth/program/policies/location; no eBay write")
    status.add_argument("--shop-id", type=int, required=True)
    _add_marketplace(status)
    shipping = sub.add_parser("shipping-services", help="List current eBay shipping codes; no write")
    shipping.add_argument("--shop-id", type=int, required=True)
    _add_marketplace(shipping)
    shipping.add_argument("--carrier", help="Filter by exact/partial carrier code, for example DHL")
    templates = sub.add_parser("templates", help="Print JSON inputs the seller must complete; no eBay write")
    templates.add_argument("--marketplace", required=True)
    optin = sub.add_parser("opt-in", help="Opt the consenting seller in to Business Policies")
    optin.add_argument("--shop-id", type=int, required=True)
    _add_marketplace(optin)
    optin.add_argument("--confirm", required=True, help="Must equal OPT-IN-BUSINESS-POLICIES-<shop-id>")
    location = sub.add_parser("create-location", help="Create a warehouse from the seller's real address JSON")
    location.add_argument("--shop-id", type=int, required=True)
    _add_marketplace(location)
    location.add_argument("--input-json", type=Path, required=True)
    location.add_argument("--confirm", required=True, help="Must equal CREATE-INVENTORY-LOCATION-<key>")
    policy = sub.add_parser("create-policy", help="Create one exact seller-approved Account API policy JSON")
    policy.add_argument("--shop-id", type=int, required=True)
    _add_marketplace(policy)
    policy.add_argument("--type", choices=("payment", "return", "fulfillment"), required=True)
    policy.add_argument("--input-json", type=Path, required=True)
    policy.add_argument("--confirm-seller-terms", action="store_true")
    policy.add_argument("--confirm", required=True, help="Must equal CREATE-<TYPE>-POLICY-<shop-id>")
    return root


def _add_marketplace(command) -> None:
    command.add_argument(
        "--marketplace",
        choices=("EBAY_FR", "EBAY_DE", "EBAY_GB", "EBAY_US"),
        help="Target marketplace; defaults to the shop's historical platform.",
    )


def _connection(shop_id: int, database: str, marketplace_id: str | None = None):
    if shop_id <= 0:
        raise ListingContractError("--shop-id must be greater than zero")
    connection = get_shop_connection(shop_id, database=database)
    if connection is None:
        raise EbayConfigurationError(
            f"Shop {shop_id} has no OAuth connection; run manage_ebay_oauth.py connect-url first"
        )
    environment = os.getenv("EBAY_ENVIRONMENT", "production").strip().lower()
    if connection.environment != environment:
        raise EbayConfigurationError("connected account environment does not match EBAY_ENVIRONMENT")
    marketplace = marketplace_id or get_connected_shop_marketplace(
        shop_id, database=database
    )

    def token_provider(force_refresh: bool = False) -> str:
        return get_valid_access_token(shop_id, force_refresh=force_refresh, database=database)

    return connection, marketplace, SellerOnboardingClient(EbayInventoryClient(token_provider))


def _read_json(path: Path) -> dict:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ListingContractError(f"unable to read valid JSON from {path}: {exc}") from exc
    if not isinstance(payload, dict):
        raise ListingContractError("input JSON must contain one object")
    return payload


def run(args: argparse.Namespace) -> int:
    if args.command == "templates":
        return _render(policy_input_templates(args.marketplace))
    connection, marketplace, client = _connection(
        args.shop_id, args.database, args.marketplace
    )
    onboarding = inspect_onboarding(connection.scopes, client, marketplace)
    if args.command == "shipping-services":
        services = client.get_shipping_services(marketplace, args.carrier)
        return _render({"shop_id": args.shop_id, "marketplace_id": marketplace,
                        "carrier_filter": args.carrier, "shipping_services": list(services)})
    if args.command == "status":
        payload = {"shop_id": args.shop_id, "marketplace_id": marketplace,
                   "oauth_connected": True, "onboarding": onboarding.to_dict()}
        if onboarding.may_read_or_create_policies:
            payload["seller_resources"] = check_seller_readiness(
                args.shop_id,
                marketplace_id=marketplace,
                database=args.database,
            ).to_dict()
        else:
            payload["blocking_message"] = (
                "Reconnect OAuth with sell.inventory, sell.account and sell.listing."
                if not onboarding.oauth_scopes_ok else
                "Business Policies opt-in is required before policies can be read or created."
            )
        return _render(payload)

    require_listing_creation_enabled()
    if not onboarding.oauth_scopes_ok:
        raise ListingContractError(
            "OAuth grant is incomplete; reconnect with: " + ", ".join(onboarding.missing_scopes)
        )
    if args.command == "opt-in":
        expected = f"OPT-IN-BUSINESS-POLICIES-{args.shop_id}"
        if args.confirm != expected:
            raise ListingContractError(f"--confirm must equal {expected}")
        if onboarding.business_policies_opted_in:
            return _render({"shop_id": args.shop_id, "program": BUSINESS_POLICIES_PROGRAM,
                            "already_opted_in": True})
        client.opt_in_business_policies(marketplace)
        return _render({"shop_id": args.shop_id, "program": BUSINESS_POLICIES_PROGRAM,
                        "opted_in": True, "next_step": "Run status and reuse existing policies first."})

    if not onboarding.business_policies_opted_in:
        raise ListingContractError("Business Policies opt-in must be completed first")
    if args.command == "create-location":
        key, payload = build_inventory_location(_read_json(args.input_json))
        expected = f"CREATE-INVENTORY-LOCATION-{key}"
        if args.confirm != expected:
            raise ListingContractError(f"--confirm must equal {expected}")
        client.create_inventory_location(key, payload, marketplace)
        return _render({"shop_id": args.shop_id, "merchant_location_key": key, "created": True})

    if not args.confirm_seller_terms:
        raise ListingContractError("--confirm-seller-terms is required; policy choices must come from the seller")
    expected = f"CREATE-{args.type.upper()}-POLICY-{args.shop_id}"
    if args.confirm != expected:
        raise ListingContractError(f"--confirm must equal {expected}")
    payload = validate_policy_payload(args.type, _read_json(args.input_json), marketplace)
    policy_id = client.create_policy(args.type, payload, marketplace)
    return _render({"shop_id": args.shop_id, "type": args.type, "policy_id": policy_id,
                    "created": True, "seller_terms_confirmed": True})


def _render(payload: dict) -> int:
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def main(argv=None) -> int:
    try:
        return run(parser().parse_args(argv))
    except (EbayApiError, EbayConfigurationError, ListingContractError, ValueError) as exc:
        print(f"Seller onboarding error: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"Technical error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
