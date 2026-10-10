#!/usr/bin/env python3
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
        if not line or line.startswith("#") or "=" not in line:
            continue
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
from projects.seller_workspace.services.ebay.listing.config import require_listing_creation_enabled  # noqa: E402
from projects.seller_workspace.services.ebay.listing.item_draft import (  # noqa: E402
    build_item_draft_preparation,
    require_item_draft_scope,
)
from projects.seller_workspace.services.ebay.listing.item_draft_client import EbayItemDraftClient  # noqa: E402
from projects.seller_workspace.services.ebay.listing.item_draft_repository import ItemDraftSubmissionRepository  # noqa: E402
from projects.seller_workspace.services.ebay.listing.item_draft_submission import submit_item_draft  # noqa: E402
from projects.seller_workspace.services.ebay.listing.models import ListingContractError, parse_prepared_listing_draft  # noqa: E402
from projects.seller_workspace.services.ebay.listing.repository import (  # noqa: E402
    get_listing_draft,
    get_listing_draft_product_id,
    get_product_source,
)
from projects.seller_workspace.services.ebay.listing.shop_pricing import get_shop_listing_pricing  # noqa: E402
from projects.seller_workspace.services.ebay.listing.shop_settings import get_shop_integration_settings  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Build or create an editable eBay Seller Hub draft through createItemDraft. "
            "The price is supplier price multiplied by the shop default GSheet margin. "
            "This command never publishes a listing."
        )
    )
    parser.add_argument("--database", default=DATABASE, help="SQLite database path")
    commands = parser.add_subparsers(dest="command", required=True)

    status = commands.add_parser("status", help="Show the locally persisted createItemDraft result")
    status.add_argument("--draft-id", type=int, required=True, help="Validated internal listing draft ID")

    for name, help_text in (
        ("dry-run", "Show payload and margin-derived price without writing to eBay"),
        ("submit", "Create the editable seller draft on eBay"),
    ):
        command = commands.add_parser(name, help=help_text)
        command.add_argument("--draft-id", type=int, required=True, help="Validated internal listing draft ID")
        command.add_argument("--condition", default="NEW", help="eBay item condition, default: NEW")
        if name == "submit":
            command.add_argument(
                "--confirm",
                required=True,
                help="Must equal CREATE-EBAY-ITEM-DRAFT-<draft-id>",
            )
            command.add_argument(
                "--confirm-image-rights",
                action="store_true",
                help="Confirm the seller may send the selected product images to eBay",
            )
    return parser


def _load_preparation(args):
    if args.draft_id <= 0:
        raise ListingContractError("--draft-id must be greater than zero")
    stored = get_listing_draft(args.draft_id, database=args.database)
    if stored is None:
        raise ListingContractError(f"listing draft does not exist: {args.draft_id}")
    draft = parse_prepared_listing_draft(stored.current_snapshot)
    product_draft_id = get_listing_draft_product_id(args.draft_id, database=args.database)
    source = get_product_source(product_draft_id, database=args.database)
    if source is None:
        raise ListingContractError(f"canonical product does not exist: {product_draft_id}")
    pricing = get_shop_listing_pricing(stored.shop_id, database=args.database)
    if pricing is None:
        raise ListingContractError(
            f"shop {stored.shop_id} pricing is missing; run RefreshProductsSheet once to import "
            "Paramètres currency and default margin"
        )
    preparation = build_item_draft_preparation(
        stored,
        draft,
        source,
        pricing,
        condition=args.condition,
        database=args.database,
    )
    return stored, preparation


def run(args: argparse.Namespace) -> int:
    repository = ItemDraftSubmissionRepository(args.database)
    if args.command == "status":
        submission = repository.get(args.draft_id)
        return _render(
            {
                "draft_id": args.draft_id,
                "created_on_ebay": bool(submission and submission.status == "CREATED"),
                "submission": _stored_payload(submission) if submission else None,
                "published": False,
            }
        )

    stored, preparation = _load_preparation(args)
    if args.command == "dry-run":
        payload = preparation.to_dict()
        payload.update(
            {
                "draft_id": args.draft_id,
                "shop_id": stored.shop_id,
                "mode": "dry-run",
                "published": False,
            }
        )
        return _render(payload)

    require_listing_creation_enabled()
    expected = f"CREATE-EBAY-ITEM-DRAFT-{args.draft_id}"
    if args.confirm != expected:
        raise ListingContractError(f"--confirm must equal {expected}")
    if not args.confirm_image_rights:
        raise ListingContractError("--confirm-image-rights is required before sending images to eBay")
    settings = get_shop_integration_settings(stored.shop_id, database=args.database)
    if not settings.integration_validated:
        raise ListingContractError(
            f"shop {stored.shop_id} eBay integration must be marked as validated before draft creation"
        )
    connection = get_shop_connection(stored.shop_id, database=args.database)
    if connection is None:
        raise EbayConfigurationError(f"No connected eBay account for shop {stored.shop_id}")
    if connection.environment != os.getenv("EBAY_ENVIRONMENT", "production").strip().lower():
        raise EbayConfigurationError("connected account environment does not match EBAY_ENVIRONMENT")
    shop_marketplace = get_connected_shop_marketplace(stored.shop_id, database=args.database)
    if stored.marketplace_id != shop_marketplace:
        raise ListingContractError(
            f"listing draft marketplace {stored.marketplace_id} does not match shop "
            f"{stored.shop_id} marketplace {shop_marketplace}; prepare a new internal draft "
            "for the shop marketplace"
        )
    require_item_draft_scope(connection.scopes)

    def token_provider(force_refresh: bool = False) -> str:
        return get_valid_access_token(
            stored.shop_id,
            force_refresh=force_refresh,
            database=args.database,
        )

    result = submit_item_draft(
        args.draft_id,
        connection.account_id,
        stored.marketplace_id,
        preparation,
        EbayItemDraftClient(token_provider),
        repository,
    )
    return _render(
        {
            "draft_id": args.draft_id,
            "shop_id": stored.shop_id,
            "status": result.submission.status,
            "item_draft_id": result.submission.item_draft_id,
            "sell_flow_url": result.submission.sell_flow_url,
            "created": result.created,
            "reused": result.reused,
            "pricing": preparation.to_dict()["pricing"],
            "published": False,
            "next_step": "Open sell_flow_url, reread/correct the seller draft, then publish manually on eBay.",
        }
    )


def _stored_payload(submission) -> dict:
    return {
        "status": submission.status,
        "ebay_account_id": submission.ebay_account_id,
        "marketplace_id": submission.marketplace_id,
        "item_draft_id": submission.item_draft_id,
        "sell_flow_url": submission.sell_flow_url,
        "sell_flow_native_uri": submission.sell_flow_native_uri,
        "source_price": submission.source_price,
        "source_currency": submission.source_currency,
        "default_margin": submission.default_margin,
        "selling_price": submission.selling_price,
        "selling_currency": submission.selling_currency,
        "last_error": submission.last_error,
        "created": submission.created,
        "updated": submission.updated,
    }


def _render(payload: dict) -> int:
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def main(argv=None) -> int:
    try:
        return run(build_parser().parse_args(argv))
    except (EbayApiError, EbayConfigurationError, ListingContractError, ValueError) as exc:
        print(f"Item draft error: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"Technical error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
