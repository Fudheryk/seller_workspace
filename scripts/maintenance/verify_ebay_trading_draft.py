#!/usr/bin/env python3
"""Validate a reviewed internal draft with Trading VerifyAddFixedPriceItem."""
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
from projects.seller_workspace.services.ebay.accounts import get_shop_connection, get_valid_access_token  # noqa: E402
from projects.seller_workspace.services.ebay.client import EbayApiError, EbayConfigurationError  # noqa: E402
from projects.seller_workspace.services.ebay.config import load_ebay_config  # noqa: E402
from projects.seller_workspace.services.ebay.listing.item_draft import build_item_draft_preparation  # noqa: E402
from projects.seller_workspace.services.ebay.listing.models import ListingContractError, parse_prepared_listing_draft  # noqa: E402
from projects.seller_workspace.services.ebay.listing.publisher import generate_inventory_sku  # noqa: E402
from projects.seller_workspace.services.ebay.listing.readiness import build_shop_rest_client  # noqa: E402
from projects.seller_workspace.services.ebay.listing.repository import (  # noqa: E402
    get_listing_draft, get_listing_draft_product_id, get_product_source,
)
from projects.seller_workspace.services.ebay.listing.seller_config import get_seller_marketplace_config  # noqa: E402
from projects.seller_workspace.services.ebay.listing.shop_pricing import get_shop_listing_pricing  # noqa: E402
from projects.seller_workspace.services.ebay.listing.trading_verifier import (  # noqa: E402
    TradingListingVerifier, build_verify_fixed_price_xml,
)


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(
        description="Validate a VALIDATED_DRAFT through Trading VerifyAddFixedPriceItem; never creates a listing."
    )
    result.add_argument("--draft-id", type=int, required=True)
    result.add_argument("--quantity", type=int, default=1)
    result.add_argument("--database", default=DATABASE)
    result.add_argument("--output-json", type=Path)
    result.add_argument("--confirm", required=True, help="Must equal VERIFY-TRADING-<draft-id>")
    return result


def run(args) -> int:
    expected = f"VERIFY-TRADING-{args.draft_id}"
    if args.confirm != expected:
        raise ListingContractError(f"--confirm must equal {expected}")
    stored = get_listing_draft(args.draft_id, database=args.database)
    if stored is None or stored.status != "VALIDATED_DRAFT":
        raise ListingContractError("Trading verification requires a VALIDATED_DRAFT")
    draft = parse_prepared_listing_draft(stored.current_snapshot)
    source = get_product_source(get_listing_draft_product_id(args.draft_id, database=args.database),
                                database=args.database)
    pricing = get_shop_listing_pricing(stored.shop_id, database=args.database)
    connection = get_shop_connection(stored.shop_id, database=args.database)
    if source is None or pricing is None or connection is None:
        raise ListingContractError("source, shop pricing or OAuth connection is missing")
    seller = get_seller_marketplace_config(connection.account_id, stored.marketplace_id,
                                           database=args.database)
    if seller is None or not seller.enabled:
        raise ListingContractError("enabled seller marketplace configuration is missing")
    preparation = build_item_draft_preparation(
        stored, draft, source, pricing, condition="NEW", database=args.database
    )
    location = build_shop_rest_client(stored.shop_id).get_json(
        f"/sell/inventory/v1/location/{seller.inventory_location_key}",
        marketplace_id=stored.marketplace_id,
    )
    request_xml = build_verify_fixed_price_xml(
        sku=generate_inventory_sku(f"draft:{stored.draft_id}"),
        marketplace_id=stored.marketplace_id, preparation=preparation,
        seller_config=seller, location=location, quantity=args.quantity,
    )

    def token_provider(force_refresh: bool = False):
        return get_valid_access_token(stored.shop_id, force_refresh=force_refresh, database=args.database)

    config = load_ebay_config(stored.shop_id, 71)
    result = TradingListingVerifier(config, token_provider).verify(request_xml)
    payload = {"draft_id": args.draft_id, "shop_id": stored.shop_id,
               "marketplace_id": stored.marketplace_id, "source_id": stored.source_id,
               "price": preparation.to_dict()["pricing"], "trading": result.to_dict(),
               "note": "Cross-check only; Inventory API remains authoritative and no listing was created."}
    if args.output_json:
        args.output_json.parent.mkdir(parents=True, exist_ok=True)
        args.output_json.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def main(argv=None) -> int:
    try:
        return run(parser().parse_args(argv))
    except (EbayApiError, EbayConfigurationError, ListingContractError, ValueError) as exc:
        print(f"Trading verification error: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"Technical error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
