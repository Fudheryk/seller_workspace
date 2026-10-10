#!/usr/bin/env python3
"""Manage the temporary zero-stock Inventory API review workflow.

Commands are intentionally separate: create does not publish, publish does not
activate, and activate requires a second explicit confirmation.
"""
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
from projects.seller_workspace.services.ebay.listing.config import require_pending_offer_enabled  # noqa: E402
from projects.seller_workspace.services.ebay.listing.ebay_offer_service import (  # noqa: E402
    activate_offer,
    create_pending_offer,
    public_listing_url,
    publish_pending_offer,
    reject_offer,
    seller_hub_url,
)
from projects.seller_workspace.services.ebay.listing.image_repository import EbayImageRepository  # noqa: E402
from projects.seller_workspace.services.ebay.listing.images import (  # noqa: E402
    get_or_upload_ebay_images,
    normalize_source_image_url,
    prepare_approved_images,
)
from projects.seller_workspace.services.ebay.listing.item_draft import build_item_draft_preparation  # noqa: E402
from projects.seller_workspace.services.ebay.listing.models import ListingContractError, parse_prepared_listing_draft  # noqa: E402
from projects.seller_workspace.services.ebay.listing.pending_offer_client import EbayPendingOfferClient  # noqa: E402
from projects.seller_workspace.services.ebay.listing.pending_offer_repository import PendingOfferRepository  # noqa: E402
from projects.seller_workspace.services.ebay.listing.publisher import build_publication_dry_run  # noqa: E402
from projects.seller_workspace.services.ebay.listing.readiness import check_seller_readiness  # noqa: E402
from projects.seller_workspace.services.ebay.listing.repository import (  # noqa: E402
    get_listing_draft,
    get_listing_draft_product_id,
    get_product_source,
)
from projects.seller_workspace.services.ebay.listing.seller_resolution import (  # noqa: E402
    resolve_shop_seller_marketplace_config,
)
from projects.seller_workspace.services.ebay.listing.shop_pricing import get_shop_listing_pricing  # noqa: E402
from projects.seller_workspace.services.ebay.listing.shop_settings import get_shop_integration_settings  # noqa: E402
from projects.seller_workspace.services.ebay.media_client import EbayMediaClient  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Create, publish at stock zero, activate or reject a temporary eBay review offer."
    )
    parser.add_argument("--database", default=DATABASE, help="SQLite database path")
    sub = parser.add_subparsers(dest="command", required=True)
    status = sub.add_parser("status", help="Show state, identifiers and the immutable audit events")
    selector = status.add_mutually_exclusive_group(required=True)
    selector.add_argument("--draft-id", type=int)
    selector.add_argument("--offer-id")

    dry = sub.add_parser("dry-run", help="Build stock-zero payloads and automatic shop price; no API write")
    dry.add_argument("--draft-id", type=int, required=True)
    dry.add_argument("--condition", default="NEW")

    create = sub.add_parser("create", help="Upload images and create the unpublished stock-zero Offer")
    create.add_argument("--draft-id", type=int, required=True)
    create.add_argument("--condition", default="NEW")
    create.add_argument("--confirm", required=True, help="Must equal CREATE-PENDING-OFFER-<draft-id>")
    create.add_argument("--confirm-image-rights", action="store_true")

    publish = sub.add_parser("publish", help="Publish the Offer as a real out-of-stock listing")
    publish.add_argument("--offer-id", required=True)
    publish.add_argument("--confirm", required=True, help="Must equal PUBLISH-OUT-OF-STOCK-<offer-id>")

    activate = sub.add_parser("activate", help="Make a reviewed listing purchasable by setting real stock")
    activate.add_argument("--offer-id", required=True)
    activate.add_argument("--quantity", type=int, required=True)
    activate.add_argument("--confirm", required=True, help="Must equal ACTIVATE-OFFER-<offer-id>")

    reject = sub.add_parser("reject", help="Delete an unpublished Offer or withdraw a published listing")
    reject.add_argument("--offer-id", required=True)
    reject.add_argument("--confirm", required=True, help="Must equal REJECT-OFFER-<offer-id>")
    return parser


def _context(draft_id: int, database: str):
    if draft_id <= 0:
        raise ListingContractError("--draft-id must be greater than zero")
    stored = get_listing_draft(draft_id, database=database)
    if stored is None or stored.status != "VALIDATED_DRAFT":
        status = stored.status if stored else "missing"
        raise ListingContractError(f"draft {draft_id} must be VALIDATED_DRAFT, current status: {status}")
    draft = parse_prepared_listing_draft(stored.current_snapshot)
    source = get_product_source(get_listing_draft_product_id(draft_id, database=database), database=database)
    pricing = get_shop_listing_pricing(stored.shop_id, database=database)
    if source is None or pricing is None:
        raise ListingContractError("source capture or shop pricing is missing")
    preparation = build_item_draft_preparation(stored, draft, source, pricing, database=database)
    connection = get_shop_connection(stored.shop_id, database=database)
    if connection is None:
        raise EbayConfigurationError(f"No connected eBay account for shop {stored.shop_id}")
    environment = os.getenv("EBAY_ENVIRONMENT", "production").strip().lower()
    if connection.environment != environment:
        raise EbayConfigurationError("connected account environment does not match EBAY_ENVIRONMENT")
    seller, _ = resolve_shop_seller_marketplace_config(
        stored.shop_id,
        connection.account_id,
        stored.marketplace_id,
        database=database,
    )
    if not seller.enabled:
        raise ListingContractError("enabled seller marketplace configuration is missing")
    return stored, draft, pricing, preparation, connection, seller


def _build(args, image_urls):
    stored, draft, pricing, preparation, connection, seller = _context(args.draft_id, args.database)
    payload = build_publication_dry_run(
        stored, draft, seller, image_urls, quantity=0, condition=args.condition,
        price=preparation.selling_price, currency=preparation.selling_currency,
    )
    return stored, draft, pricing, preparation, connection, seller, payload


def _client_for_shop(shop_id: int, database: str):
    def token_provider(force_refresh: bool = False) -> str:
        return get_valid_access_token(shop_id, force_refresh=force_refresh, database=database)
    return EbayPendingOfferClient(token_provider), token_provider


def _ensure_ready(stored, seller, database) -> None:
    report = check_seller_readiness(
        stored.shop_id, marketplace_id=stored.marketplace_id, database=database
    )
    if not report.ready:
        raise ListingContractError(f"seller prerequisites are missing: {', '.join(report.missing)}")
    available = {
        "payment": {value.resource_id for value in report.payment_policies},
        "fulfillment": {value.resource_id for value in report.fulfillment_policies},
        "return": {value.resource_id for value in report.return_policies},
        "location": {value.resource_id for value in report.inventory_locations if value.status in {None, "ENABLED"}},
    }
    configured = {
        "payment": seller.payment_policy_id,
        "fulfillment": seller.fulfillment_policy_id,
        "return": seller.return_policy_id,
        "location": seller.inventory_location_key,
    }
    missing = [name for name, resource_id in configured.items() if resource_id not in available[name]]
    if missing:
        raise ListingContractError(f"configured seller resources no longer exist or are disabled: {', '.join(missing)}")


def run(args: argparse.Namespace) -> int:
    repository = PendingOfferRepository(args.database)
    if args.command == "status":
        offer = (repository.get_by_draft(args.draft_id) if args.draft_id
                 else repository.get_by_offer(args.offer_id))
        return _render({"found": offer is not None, "offer": _offer_dict(offer, repository) if offer else None})

    if args.command == "dry-run":
        stored = get_listing_draft(args.draft_id, database=args.database)
        if stored is None:
            raise ListingContractError(f"listing draft does not exist: {args.draft_id}")
        draft = parse_prepared_listing_draft(stored.current_snapshot)
        source_images = tuple(normalize_source_image_url(url) for url in draft.proposal.images)
        stored, _, _, preparation, _, _, dry_run = _build(args, source_images)
        return _render({"mode": "dry-run", "shop_id": stored.shop_id,
                        "price": format(preparation.selling_price, "f"),
                        "currency": preparation.selling_currency,
                        "payloads": dry_run.to_dict(), "writes_performed": 0})

    require_pending_offer_enabled()
    if args.command == "create":
        expected = f"CREATE-PENDING-OFFER-{args.draft_id}"
        if args.confirm != expected or not args.confirm_image_rights:
            raise ListingContractError(f"--confirm must equal {expected} and --confirm-image-rights is required")
        stored, draft, _, _, connection, seller = _context(args.draft_id, args.database)
        settings = get_shop_integration_settings(stored.shop_id, database=args.database)
        if not settings.integration_validated:
            raise ListingContractError("shop eBay integration is not validated")
        _ensure_ready(stored, seller, args.database)
        client, token_provider = _client_for_shop(stored.shop_id, args.database)
        images = get_or_upload_ebay_images(
            connection.account_id, prepare_approved_images(list(draft.proposal.images)),
            EbayMediaClient(token_provider), EbayImageRepository(args.database), rights_confirmed=True,
        )
        *_, dry_run = _build(args, tuple(image.ebay_url for image in images))
        result = create_pending_offer(args.draft_id, connection.account_id, stored.marketplace_id,
                                      dry_run, client, repository)
        return _render({"status": result.offer.status, "offer_id": result.offer.offer_id,
                        "sku": result.offer.sku, "published": False,
                        "next_command": f"publish --offer-id {result.offer.offer_id}"})

    offer = repository.get_by_offer(args.offer_id)
    if offer is None:
        raise ListingContractError(f"pending offer does not exist: {args.offer_id}")
    stored = get_listing_draft(offer.listing_draft_id, database=args.database)
    if stored is None:
        raise ListingContractError("linked internal draft no longer exists")
    client, _ = _client_for_shop(stored.shop_id, args.database)
    expected = {
        "publish": f"PUBLISH-OUT-OF-STOCK-{args.offer_id}",
        "activate": f"ACTIVATE-OFFER-{args.offer_id}",
        "reject": f"REJECT-OFFER-{args.offer_id}",
    }[args.command]
    if args.confirm != expected:
        raise ListingContractError(f"--confirm must equal {expected}")
    if args.command == "publish":
        result = publish_pending_offer(args.offer_id, client, repository)
    elif args.command == "activate":
        result = activate_offer(args.offer_id, args.quantity, client, repository)
    else:
        result = reject_offer(args.offer_id, client, repository)
    return _render(_offer_dict(result, repository))


def _offer_dict(offer, repository) -> dict:
    payload = {
        "draft_id": offer.listing_draft_id, "status": offer.status, "sku": offer.sku,
        "offer_id": offer.offer_id, "listing_id": offer.listing_id,
        "live_quantity": offer.live_quantity, "last_error": offer.last_error,
        "seller_hub_url": seller_hub_url(offer.marketplace_id),
        "seller_hub_editable": False,
        "events": repository.events(offer.listing_draft_id),
    }
    if offer.listing_id:
        payload["public_listing_url"] = public_listing_url(offer.marketplace_id, offer.listing_id)
    return payload


def _render(payload: dict) -> int:
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def main(argv=None) -> int:
    try:
        return run(build_parser().parse_args(argv))
    except (EbayApiError, EbayConfigurationError, ListingContractError, ValueError) as exc:
        print(f"Pending offer error: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"Technical error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
