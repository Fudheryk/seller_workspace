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
from projects.seller_workspace.services.ebay.accounts import get_shop_connection, get_valid_access_token  # noqa: E402
from projects.seller_workspace.services.ebay.client import EbayApiError, EbayConfigurationError  # noqa: E402
from projects.seller_workspace.services.ebay.inventory_client import EbayInventoryClient  # noqa: E402
from projects.seller_workspace.services.ebay.listing.config import require_listing_creation_enabled  # noqa: E402
from projects.seller_workspace.services.ebay.listing.image_repository import EbayImageRepository  # noqa: E402
from projects.seller_workspace.services.ebay.listing.images import (  # noqa: E402
    get_or_upload_ebay_images,
    normalize_source_image_url,
    prepare_approved_images,
)
from projects.seller_workspace.services.ebay.listing.models import ListingContractError, parse_prepared_listing_draft  # noqa: E402
from projects.seller_workspace.services.ebay.listing.publisher import build_publication_dry_run  # noqa: E402
from projects.seller_workspace.services.ebay.listing.repository import get_listing_draft  # noqa: E402
from projects.seller_workspace.services.ebay.listing.seller_config import get_seller_marketplace_config  # noqa: E402
from projects.seller_workspace.services.ebay.listing.shop_settings import get_shop_integration_settings  # noqa: E402
from projects.seller_workspace.services.ebay.listing.submission import submit_unpublished_ebay_offer  # noqa: E402
from projects.seller_workspace.services.ebay.listing.submission_repository import EbayDraftSubmissionRepository  # noqa: E402
from projects.seller_workspace.services.ebay.media_client import EbayMediaClient  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Prepare or create an eBay Inventory Item and unpublished Offer from a validated internal draft; "
            "this command never calls publishOffer."
        )
    )
    parser.add_argument("--database", default=DATABASE, help="SQLite database path")
    subparsers = parser.add_subparsers(dest="command", required=True)

    status = subparsers.add_parser("status", help="Show persisted eBay-side draft submission state")
    status.add_argument("--draft-id", type=int, required=True)

    for name, help_text in (
        ("dry-run", "Build and display both payloads without any eBay write"),
        ("submit", "Create/resume the Inventory Item and unpublished Offer"),
    ):
        command = subparsers.add_parser(name, help=help_text)
        command.add_argument("--draft-id", type=int, required=True)
        command.add_argument("--quantity", type=int, required=True)
        command.add_argument("--condition", default="NEW")
        command.add_argument("--price", required=True)
        command.add_argument("--currency", required=True)
        if name == "submit":
            command.add_argument(
                "--confirm",
                required=True,
                help="Must equal CREATE-EBAY-DRAFT-<draft-id>",
            )
            command.add_argument(
                "--confirm-image-rights",
                action="store_true",
                help="Confirm that the seller may transfer the selected images to eBay",
            )
    return parser


def _load_context(args):
    if args.draft_id <= 0:
        raise ListingContractError("--draft-id must be greater than zero")
    stored = get_listing_draft(args.draft_id, database=args.database)
    if stored is None:
        raise ListingContractError(f"listing draft does not exist: {args.draft_id}")
    if stored.status != "VALIDATED_DRAFT":
        raise ListingContractError(
            f"listing draft {args.draft_id} must be VALIDATED_DRAFT, current status is {stored.status}"
        )
    draft = parse_prepared_listing_draft(stored.current_snapshot)
    connection = get_shop_connection(stored.shop_id, database=args.database)
    if connection is None:
        raise EbayConfigurationError(f"No connected eBay account for shop {stored.shop_id}")
    if connection.environment != os.getenv("EBAY_ENVIRONMENT", "production").strip().lower():
        raise EbayConfigurationError("connected account environment does not match EBAY_ENVIRONMENT")
    seller_config = get_seller_marketplace_config(
        connection.account_id,
        stored.marketplace_id,
        database=args.database,
    )
    if seller_config is None:
        raise ListingContractError(
            f"seller configuration is missing for account {connection.account_id}, {stored.marketplace_id}"
        )
    return stored, draft, connection, seller_config


def _dry_run(args, image_urls):
    stored, draft, connection, seller_config = _load_context(args)
    dry_run = build_publication_dry_run(
        stored,
        draft,
        seller_config,
        image_urls,
        quantity=args.quantity,
        condition=args.condition,
        price=args.price,
        currency=args.currency,
    )
    return stored, draft, connection, dry_run


def run(args: argparse.Namespace) -> int:
    repository = EbayDraftSubmissionRepository(args.database)
    if args.command == "status":
        submission = repository.get(args.draft_id)
        return _render(
            {
                "draft_id": args.draft_id,
                "submitted": submission is not None,
                "submission": _submission_payload(submission) if submission else None,
                "public_listing_created": False,
            }
        )

    stored = get_listing_draft(args.draft_id, database=args.database)
    if stored is None:
        raise ListingContractError(f"listing draft does not exist: {args.draft_id}")
    draft = parse_prepared_listing_draft(stored.current_snapshot)
    source_urls = tuple(normalize_source_image_url(url) for url in draft.proposal.images)
    if args.command == "dry-run":
        _, _, _, dry_run = _dry_run(args, source_urls)
        payload = dry_run.to_dict()
        payload.update(
            {
                "draft_id": args.draft_id,
                "mode": "dry-run",
                "note": "Source image URLs are shown; submit resolves cached eBay Media URLs.",
                "publish_offer_called": False,
            }
        )
        return _render(payload)

    require_listing_creation_enabled()
    expected_confirmation = f"CREATE-EBAY-DRAFT-{args.draft_id}"
    if args.confirm != expected_confirmation:
        raise ListingContractError(f"--confirm must equal {expected_confirmation}")
    if not args.confirm_image_rights:
        raise ListingContractError("--confirm-image-rights is required before transferring images to eBay")

    stored, draft, connection, _ = _load_context(args)
    settings = get_shop_integration_settings(stored.shop_id, database=args.database)
    if not settings.integration_validated:
        raise ListingContractError(
            f"shop {stored.shop_id} eBay integration must be marked as validated before draft submission"
        )

    def token_provider(force_refresh: bool = False) -> str:
        return get_valid_access_token(
            stored.shop_id,
            force_refresh=force_refresh,
            database=args.database,
        )

    prepared_images = prepare_approved_images(list(draft.proposal.images))
    media_images = get_or_upload_ebay_images(
        connection.account_id,
        prepared_images,
        EbayMediaClient(token_provider),
        EbayImageRepository(args.database),
        rights_confirmed=True,
    )
    ebay_urls = tuple(image.ebay_url for image in media_images)
    _, _, _, dry_run = _dry_run(args, ebay_urls)
    result = submit_unpublished_ebay_offer(
        args.draft_id,
        connection.account_id,
        stored.marketplace_id,
        dry_run,
        EbayInventoryClient(token_provider),
        repository,
    )
    return _render(
        {
            "draft_id": args.draft_id,
            "shop_id": stored.shop_id,
            "status": result.submission.status,
            "sku": result.submission.sku,
            "offer_id": result.submission.offer_id,
            "inventory_item_written": result.inventory_item_written,
            "offer_created": result.offer_created,
            "offer_reused": result.offer_reused,
            "published": False,
            "next_step": (
                "Review the internal validated snapshot and this API offer status; "
                "publication is a separate future command."
            ),
        }
    )


def _submission_payload(submission) -> dict:
    return {
        "listing_draft_id": submission.listing_draft_id,
        "ebay_account_id": submission.ebay_account_id,
        "marketplace_id": submission.marketplace_id,
        "sku": submission.sku,
        "offer_id": submission.offer_id,
        "status": submission.status,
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
        print(f"Submission error: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"Technical error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
