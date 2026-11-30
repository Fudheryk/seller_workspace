from __future__ import annotations
from projects.seller_workspace.core.database import connect_database

import copy
import hashlib
import json
from dataclasses import replace
from decimal import Decimal, InvalidOperation
from pathlib import Path

from projects.seller_workspace.core.database import DATABASE, sqlite3
from projects.seller_workspace.services.ebay.accounts import get_shop_connection, get_valid_access_token
from projects.seller_workspace.services.ebay.client import EbayApiError, EbayClient
from projects.seller_workspace.services.ebay.config import load_ebay_config
from projects.seller_workspace.services.ebay.listing.assisted_publication_repository import (
    AssistedPublicationRepository,
    workflow_to_dict,
)
from projects.seller_workspace.services.ebay.listing.aspect_completion import normalize_taxonomy_number_aspects
from projects.seller_workspace.services.ebay.listing.config import require_pending_offer_enabled
from projects.seller_workspace.services.ebay.listing.description_engine import video_urls_from_canonical_payload
from projects.seller_workspace.services.ebay.listing.vevor_supplier_layout import supplier_layout_from_payload
from projects.seller_workspace.services.ebay.listing.ebay_offer_service import (
    create_unpublished_offer,
    public_listing_url,
    publish_unpublished_offer,
    revise_listing_url,
    seller_hub_url,
)
from projects.seller_workspace.services.ebay.listing.image_repository import EbayImageRepository
from projects.seller_workspace.services.ebay.listing.images import get_or_upload_ebay_images, prepare_approved_images
from projects.seller_workspace.services.ebay.listing.item_draft import (
    build_item_draft_preparation,
    marketplace_currency,
)
from projects.seller_workspace.services.ebay.listing.compliance import (
    get_listing_compliance,
    is_vevor,
    record_compliance_applied,
    resolve_warranty_aspect,
    warranty_from_inventory_payload,
)
from projects.seller_workspace.services.ebay.listing.aspect_resolution import record_aspect_resolution
from projects.seller_workspace.services.ebay.listing.marketing_client import campaign_warning_after_publish
from projects.seller_workspace.services.ebay.listing.listing_regeneration import (
    apply_listing_content_revision,
    apply_listing_title_revision,
    apply_listing_description_revision,
    record_listing_regeneration,
    resolve_listing_for_regeneration,
)
from projects.seller_workspace.services.ebay.listing.models import ListingContractError, parse_prepared_listing_draft
from projects.seller_workspace.services.ebay.selling_limit import (
    assert_new_listing_within_selling_limit,
    selling_limit_guard_is_initialized,
)
from projects.seller_workspace.services.ebay.listing.video_repository import EbayVideoRepository
from projects.seller_workspace.services.ebay.listing.videos import get_or_upload_source_videos
from projects.seller_workspace.services.ebay.listing.source_videos import is_uploadable_source_video_url
from projects.seller_workspace.services.ebay.media_client import EbayMediaClient
from projects.seller_workspace.services.ebay.listing_economics import (
    shop_advertising_rate,
    normalize_percentage,
    save_listing_advertising_rate,
)
from projects.seller_workspace.services.ebay.listing.pending_offer_client import EbayPendingOfferClient
from projects.seller_workspace.services.ebay.listing.pending_offer_repository import PendingOfferRepository
from projects.seller_workspace.services.ebay.listing.publication_linker import (
    VALIDATION_REQUIRED_LABEL,
    link_published_listing,
)
from projects.seller_workspace.services.ebay.listing.publisher import (
    PublicationDryRun,
    build_publication_dry_run,
    generate_inventory_sku,
)
from projects.seller_workspace.services.ebay.listing.readiness import build_shop_rest_client, check_seller_readiness
from projects.seller_workspace.services.ebay.listing.repository import (
    StoredListingDraft,
    get_listing_draft_product_id,
    get_product_source,
)
from projects.seller_workspace.services.ebay.listing.seller_resolution import resolve_shop_seller_marketplace_config
from projects.seller_workspace.services.ebay.supplier_product_guard import (
    BLOCK_POLICY,
    evaluate_supplier_product,
)
from projects.seller_workspace.services.ebay.listing.shop_pricing import get_shop_listing_pricing
from projects.seller_workspace.services.ebay.listing.shop_settings import get_shop_integration_settings
from projects.seller_workspace.services.ebay.listing.trading_verifier import (
    TradingListingVerifier,
    build_verify_fixed_price_xml,
)
from projects.seller_workspace.services.ebay.listing.workflow_payload_compaction import (
    compact_workflow_payloads,
    workflow_payload_compaction_enabled,
)
from projects.seller_workspace.services.ebay.service import get_ebay_marketplace_site_id
from projects.seller_workspace.services.ebay.taxonomy.client import EbayTaxonomyClient
from projects.seller_workspace.services.ebay.taxonomy.repository import TaxonomyRepository
from projects.seller_workspace.services.ebay.taxonomy.resolver import LazyTaxonomyResolver

PUBLICATION_REVIEW = "review"
PUBLICATION_IMMEDIATE = "immediate"
PUBLICATION_MODES = frozenset({PUBLICATION_REVIEW, PUBLICATION_IMMEDIATE})
RESUME_PUBLISH_STATUSES = frozenset({"PUBLISHING", "PENDING_REVIEW", "PUBLISHED_LIVE"})
MARKETPLACE_FEE_CURRENCY = {
    "EBAY_FR": "EUR",
    "EBAY_DE": "EUR",
    "EBAY_GB": "GBP",
    "EBAY_US": "USD",
}


def _verify_with_return_policy_fallback(
    verifier,
    *,
    sku: str,
    marketplace_id: str,
    preparation,
    seller_config,
    location: dict,
    quantity: int,
):
    """Validate with the default return policy, then the category fallback.

    Error 21920443 is returned by Trading VerifyAddFixedPriceItem before the
    Inventory offer exists.  Handling it only in createOffer is therefore too
    late for categories on which eBay mandates seller-paid returns.
    """

    def request(config):
        return build_verify_fixed_price_xml(
            sku=sku,
            marketplace_id=marketplace_id,
            preparation=preparation,
            seller_config=config,
            location=location,
            quantity=quantity,
        )

    try:
        return verifier.verify(request(seller_config)), seller_config, False
    except EbayApiError as exc:
        fallback_id = str(seller_config.fallback_return_policy_id or "").strip()
        if (
            "21920443" not in str(exc)
            or not fallback_id
            or fallback_id == seller_config.return_policy_id
        ):
            raise
        fallback_config = replace(seller_config, return_policy_id=fallback_id)
        return verifier.verify(request(fallback_config)), fallback_config, True


def _pending_can_resume_publish(pending) -> bool:
    return bool(pending and pending.offer_id and pending.status in RESUME_PUBLISH_STATUSES)


def prepare_assisted_publication(
    stored: StoredListingDraft,
    *,
    publication_mode: str = PUBLICATION_REVIEW,
    advertising_rate: object | None = None,
    regeneration_options: dict | None = None,
    database: str | Path = DATABASE,
) -> dict:
    """Validate and create an unpublished offer, then retrieve Inventory fees."""

    require_pending_offer_enabled()
    if stored.target_ebay_id:
        return prepare_listing_regeneration(
            stored,
            publication_mode=publication_mode,
            advertising_rate=advertising_rate,
            regeneration_options=regeneration_options,
            database=database,
        )
    publication_mode = normalize_publication_mode(publication_mode)
    configured_rate = shop_advertising_rate(stored.shop_id, stored.marketplace_id, database=database)
    normalized_advertising_rate = configured_rate
    publication_quantity = (
        0 if publication_mode == PUBLICATION_REVIEW else get_shop_default_quantity(stored.shop_id, database=database)
    )
    repository = AssistedPublicationRepository(database)
    pending_repository = PendingOfferRepository(database)
    existing_pending = pending_repository.get_by_draft(stored.draft_id)
    if _pending_can_resume_publish(existing_pending):
        return confirm_assisted_publication(
            stored,
            publication_mode=publication_mode,
            database=database,
        )
    repository.set_status(stored.draft_id, "VALIDATING")
    try:
        context = _context(stored, database)
        pending_client = EbayPendingOfferClient(context["token_provider"])
        publication_seller = _seller_config_for_pending_offer(
            context["seller"], existing_pending
        )
        resumable = _resumable_dry_run(stored, context, existing_pending, publication_quantity=publication_quantity)
        dry_run = resumable[0] if resumable else None
        validation_warnings: tuple[str, ...] = ()
        return_policy_fallback_used = False
        video_ids: tuple[str, ...] = ()
        video_warning = ""
        if dry_run is None:
            _ensure_ready(context, database)
            repository.set_status(stored.draft_id, "ESTIMATING_FEES")
            location = build_shop_rest_client(stored.shop_id, database=str(database)).get_json(
                f"/sell/inventory/v1/location/{context['seller'].inventory_location_key}",
                marketplace_id=stored.marketplace_id,
            )
            trading, publication_seller, return_policy_fallback_used = _verify_with_return_policy_fallback(
                TradingListingVerifier(
                    load_ebay_config(stored.shop_id, get_ebay_marketplace_site_id(stored.marketplace_id)),
                    context["token_provider"],
                ),
                sku=generate_inventory_sku(f"draft:{stored.draft_id}"),
                marketplace_id=stored.marketplace_id,
                preparation=context["preparation"],
                seller_config=context["seller"],
                location=location,
                quantity=max(1, publication_quantity),
            )
            validation_warnings = tuple(trading.warnings)
            if return_policy_fallback_used:
                validation_warnings += (
                    "eBay requires the seller-paid return policy for this category; "
                    "the configured fallback was applied automatically.",
                )

            repository.set_status(stored.draft_id, "UPLOADING_MEDIA")
            images = get_or_upload_ebay_images(
                context["connection"].account_id,
                prepare_approved_images(list(context["draft"].proposal.images)),
                EbayMediaClient(context["token_provider"]),
                EbayImageRepository(database),
                rights_confirmed=True,
            )
            video_ids, video_warning = _best_effort_source_video_ids(context, database)
            dry_run = build_publication_dry_run(
                stored,
                context["draft"],
                publication_seller,
                tuple(image.ebay_url for image in images),
                quantity=publication_quantity,
                condition="NEW",
                price=context["preparation"].selling_price,
                currency=context["preparation"].selling_currency,
                video_ids=video_ids,
                video_urls=_source_video_urls(context),
                supplier_layout=_source_supplier_layout(context),
            )
        else:
            video_ids = _video_ids_from_payload(dry_run.inventory_item_payload)
            if not video_ids:
                video_ids, video_warning = _best_effort_source_video_ids(context, database)
                if video_ids:
                    dry_run = build_publication_dry_run(
                        stored,
                        context["draft"],
                        publication_seller,
                        tuple(dry_run.inventory_item_payload["product"]["imageUrls"]),
                        quantity=publication_quantity,
                        condition="NEW",
                        price=context["preparation"].selling_price,
                        currency=context["preparation"].selling_currency,
                        video_ids=video_ids,
                        video_urls=_source_video_urls(context),
                        supplier_layout=_source_supplier_layout(context),
                    )
                    resumable = (dry_run, True)
        if resumable and resumable[1]:
            # Rebuild a PREPARED payload (no durable eBay write yet), or apply
            # the locale-specific unavailable MPN on an already created item.
            if existing_pending.status == "PREPARED":
                existing_pending = pending_repository.upgrade_payloads(
                    existing_pending,
                    dry_run.inventory_item_payload,
                    dry_run.offer_payload,
                    event_type="PUBLICATION_PAYLOAD_REBUILT",
                    details={
                        "sku": dry_run.sku,
                        "marketplaceId": stored.marketplace_id,
                    },
                )
            else:
                pending_client.create_or_replace_inventory_item(
                    dry_run.sku, dry_run.inventory_item_payload, stored.marketplace_id
                )
                existing_pending = pending_repository.upgrade_inventory_payload(
                    existing_pending,
                    dry_run.inventory_item_payload,
                    details={
                        "sku": dry_run.sku,
                        "marketplaceId": stored.marketplace_id,
                        "mpn": dry_run.inventory_item_payload["product"]["mpn"],
                    },
                )
        repository.set_status(stored.draft_id, "CREATING_OFFER")
        pending = create_unpublished_offer(
            stored.draft_id,
            context["connection"].account_id,
            stored.marketplace_id,
            dry_run,
            pending_client,
            pending_repository,
            source_media_fingerprint=_source_media_fingerprint(
                context["draft"].proposal.images
            ),
        ).offer
        if return_policy_fallback_used:
            pending_repository.record_event(
                stored.draft_id,
                "SELLER_PAID_RETURN_POLICY_FALLBACK_APPLIED",
                {
                    "ebayErrorId": "21920443",
                    "defaultReturnPolicyId": context["seller"].return_policy_id,
                    "fallbackReturnPolicyId": publication_seller.return_policy_id,
                    "stage": "VerifyAddFixedPriceItem",
                },
            )
        if not pending.offer_id:
            raise ListingContractError("eBay did not return an offerId")

        repository.set_status(stored.draft_id, "ESTIMATING_FEES", offer_id=pending.offer_id)
        fee_response = pending_client.get_listing_fees([pending.offer_id], stored.marketplace_id)
        fee_estimate = summarize_inventory_listing_fees(
            fee_response,
            stored.marketplace_id,
            validation_warnings=validation_warnings,
        )
        fee_estimate["publicationMode"] = publication_mode
        fee_estimate["publicationQuantity"] = publication_quantity
        if normalized_advertising_rate is not None:
            fee_estimate["advertisingRate"] = format(normalized_advertising_rate, "f")
        workflow = repository.set_status(
            stored.draft_id,
            "AWAITING_CONFIRMATION",
            fee_estimate=fee_estimate,
            offer_id=pending.offer_id,
        )
        return {
            **workflow_to_dict(workflow),
            "stage": "AWAITING_CONFIRMATION",
            "price": context["preparation"].to_dict()["pricing"],
            "imageCount": len(context["draft"].proposal.images),
            "videoCount": len(context["source"].canonical_payload.get("videos", [])),
            "ebayVideoIds": list(video_ids),
            "videoWarning": video_warning or None,
            "published": False,
            "publicationMode": publication_mode,
            "publicationQuantity": publication_quantity,
            "warning": (
                "The offer is unpublished. Confirmation will publish it "
                + ("at zero stock." if publication_quantity == 0 else "immediately live.")
            ),
        }
    except Exception as exc:
        repository.set_status(stored.draft_id, "FAILED", last_error=str(exc))
        raise


def _completed_publication_response(stored, workflow, pending, *, database: str | Path) -> dict:
    """Return a durable COMPLETED result without rebuilding or calling eBay."""

    if (
        pending is None
        or pending.status != "PUBLISHED_LIVE"
        or not pending.listing_id
        or not pending.offer_id
        or str(pending.listing_id) != str(workflow.listing_id or "")
        or str(pending.offer_id) != str(workflow.offer_id or "")
    ):
        raise ListingContractError("completed publication state is inconsistent")
    fee_estimate = workflow.fee_estimate or {}
    mode = normalize_publication_mode(
        fee_estimate.get("publicationMode", PUBLICATION_REVIEW)
    )
    quantity = pending.live_quantity
    if quantity is None and fee_estimate.get("publicationQuantity") is not None:
        quantity = int(fee_estimate["publicationQuantity"])
    stock_status = None
    try:
        with connect_database(database) as conn:
            row = conn.execute(
                """
                SELECT quantity.label
                FROM listings AS listing
                LEFT JOIN quantities AS quantity ON quantity.id=listing.quantityId
                WHERE listing.shopId=? AND CAST(listing.ebayId AS TEXT)=?
                """,
                (stored.shop_id, str(pending.listing_id)),
            ).fetchone()
        stock_status = str(row[0]) if row and row[0] is not None else None
    except sqlite3.OperationalError:
        stock_status = None
    return {
        **workflow_to_dict(workflow),
        "stage": "COMPLETED",
        "published": True,
        "publicationMode": mode,
        "availableQuantity": quantity,
        "stockStatus": stock_status,
        "sellerHubUrl": seller_hub_url(stored.marketplace_id),
        "reviseItemUrl": revise_listing_url(stored.marketplace_id, pending.listing_id),
        "publicListingUrl": public_listing_url(stored.marketplace_id, pending.listing_id),
        "sheetWarning": None,
        "campaignWarning": workflow.last_error,
    }


def confirm_assisted_publication(
    stored: StoredListingDraft,
    *,
    publication_mode: str = PUBLICATION_REVIEW,
    database: str | Path = DATABASE,
) -> dict:
    """Publish with the fee-confirmed mode, then link DB, Sheet, and general campaign."""

    require_pending_offer_enabled()
    if stored.target_ebay_id:
        return confirm_listing_regeneration(
            stored,
            publication_mode=publication_mode,
            database=database,
        )
    workflow_repository = AssistedPublicationRepository(database)
    workflow = workflow_repository.get(stored.draft_id)
    pending_repository = PendingOfferRepository(database)
    pending = pending_repository.get_by_draft(stored.draft_id)
    if workflow is not None and workflow.status == "COMPLETED":
        return _completed_publication_response(stored, workflow, pending, database=database)
    already_published = bool(pending and pending.status in {"PENDING_REVIEW", "PUBLISHED_LIVE"} and pending.listing_id)
    resume_started_publish = _pending_can_resume_publish(pending)
    if not already_published and not resume_started_publish:
        product_source = get_product_source(
            get_listing_draft_product_id(stored.draft_id, database=database), database=database
        )
        if product_source is None:
            raise ListingContractError("canonical product source is missing")
        guard = evaluate_supplier_product(
            source_type=product_source.source_type,
            source_id=product_source.source_id,
            source_url=product_source.source_url,
            database=database,
        )
        if guard.decision == BLOCK_POLICY:
            error = ListingContractError("supplier product is blocked after an eBay policy violation")
            error.code = "supplier_product_policy_blocked"
            error.guard = guard.to_dict()
            raise error
        if workflow is None or workflow.fee_estimate is None:
            status = workflow.status if workflow else "missing"
            raise ListingContractError(
                f"fee estimation must be completed before confirmation; current status: {status}"
            )
        if workflow.status not in {"AWAITING_CONFIRMATION", "PUBLISHING", "FAILED"}:
            raise ListingContractError(
                f"fee estimation must be completed before confirmation; current status: {workflow.status}"
            )
        if workflow.fee_estimate.get("source") != "eBay Inventory API getListingFees":
            raise ListingContractError(
                "the stored fee estimate predates Inventory getListingFees; rerun publication preparation"
            )
    requested_mode = normalize_publication_mode(publication_mode)
    stored_mode = normalize_publication_mode(
        (workflow.fee_estimate or {}).get("publicationMode", PUBLICATION_REVIEW)
        if workflow and workflow.fee_estimate
        else publication_mode
    )
    if not already_published and not resume_started_publish and requested_mode != stored_mode:
        raise ListingContractError("publication mode changed after fee estimation")
    if workflow and workflow.fee_estimate and workflow.fee_estimate.get("publicationQuantity") is not None:
        publication_quantity = int(workflow.fee_estimate["publicationQuantity"])
    elif pending and (pending.offer_payload or {}).get("availableQuantity") is not None:
        publication_quantity = int(pending.offer_payload["availableQuantity"])
    else:
        publication_quantity = (
            0 if stored_mode == PUBLICATION_REVIEW else get_shop_default_quantity(stored.shop_id, database=database)
        )
    expected_quantity = (
        0 if stored_mode == PUBLICATION_REVIEW else get_shop_default_quantity(stored.shop_id, database=database)
    )
    if not already_published and not resume_started_publish and publication_quantity != expected_quantity:
        raise ListingContractError("shop publication quantity changed after fee estimation; rerun preparation")
    try:
        context = _context(stored, database)
        pending_client = EbayPendingOfferClient(context["token_provider"])
        pending = pending_repository.get_by_draft(stored.draft_id)
        if pending is None or not pending.offer_id:
            raise ListingContractError("the fee-confirmed unpublished eBay offer is missing or has changed")
        if pending.status not in {"OFFER_CREATED", "PUBLISHING", "PENDING_REVIEW", "PUBLISHED_LIVE"}:
            raise ListingContractError("the fee-confirmed unpublished eBay offer is missing or has changed")
        if (
            workflow
            and workflow.offer_id
            and pending.offer_id != workflow.offer_id
            and pending.status not in {"PENDING_REVIEW", "PUBLISHED_LIVE"}
        ):
            raise ListingContractError("the fee-confirmed unpublished eBay offer is missing or has changed")
        if (
            not resume_started_publish
            and pending.status in {"OFFER_CREATED", "PUBLISHING"}
            and (pending.offer_payload or {}).get("availableQuantity") != publication_quantity
        ):
            raise ListingContractError("the fee-confirmed Offer quantity does not match the publication mode")
        if not already_published and publication_quantity > 0 and selling_limit_guard_is_initialized(database):
            assert_new_listing_within_selling_limit(
                stored.shop_id,
                publication_quantity,
                context["preparation"].selling_price,
                context["preparation"].selling_currency,
                database=database,
            )
        if pending.status in {"OFFER_CREATED", "PUBLISHING"}:
            workflow_repository.set_status(stored.draft_id, "PUBLISHING", offer_id=pending.offer_id)
        published = publish_unpublished_offer(pending.offer_id, pending_client, pending_repository)
        if not published.listing_id:
            raise ListingContractError("eBay did not return a listingId")
        configured_rate = shop_advertising_rate(stored.shop_id, stored.marketplace_id, database=database)
        advertising_rate = format(configured_rate, "f") if configured_rate is not None else None
        if advertising_rate is not None:
            save_listing_advertising_rate(
                stored.shop_id,
                published.listing_id,
                advertising_rate,
                source="shop_settings",
                database=database,
            )

        workflow_repository.set_status(
            stored.draft_id,
            "LINKING_PRODUCT",
            offer_id=pending.offer_id,
            listing_id=published.listing_id,
        )
        if stored_mode == PUBLICATION_REVIEW:
            quantity_label = VALIDATION_REQUIRED_LABEL
        else:
            from projects.seller_workspace.services.ebay.stock_strategy import get_marketplace_stock_settings

            quantity_label = get_marketplace_stock_settings(
                stored.shop_id, stored.marketplace_id, database=database
            ).default_stock_mode
        linked = link_published_listing(
            stored.shop_id,
            published.listing_id,
            context["source"],
            context["pricing"].default_margin,
            quantity_label=quantity_label,
            marketplace_id=stored.marketplace_id,
            ebay_account_id=context["connection"].account_id,
            offer_id=pending.offer_id,
            sku=pending.sku,
            database=database,
        )
        published_warranty = warranty_from_inventory_payload(
            stored.marketplace_id, pending.inventory_payload or {}, database=database
        )
        managed_warranty = is_vevor(context["source"].source_type)
        record_compliance_applied(
            stored.shop_id,
            published.listing_id,
            stored.marketplace_id,
            duration=1 if managed_warranty else None,
            unit="YEAR" if managed_warranty else None,
            source="vevor" if managed_warranty else "none",
            aspect_name=published_warranty[0] if published_warranty else None,
            ebay_value=published_warranty[1] if published_warranty else None,
            location_applied=True,
            warranty_applied=published_warranty is not None,
            database=database,
        )
        try:
            campaign_warning = campaign_warning_after_publish(
                context["token_provider"],
                listing_id=published.listing_id,
                marketplace_id=stored.marketplace_id,
                advertising_rate=advertising_rate,
                scopes=context["connection"].scopes,
                sku=pending.sku,
                available_quantity=publication_quantity,
            )
        except Exception as exc:
            campaign_warning = f"Campagne générale non activée : {exc}"
        combined_warning = campaign_warning or None
        completed = workflow_repository.set_status(
            stored.draft_id,
            "COMPLETED",
            offer_id=pending.offer_id,
            listing_id=published.listing_id,
            product_id=linked.product_id,
            last_error=combined_warning,
        )
        if workflow_payload_compaction_enabled():
            try:
                compact_workflow_payloads(
                    database=database,
                    listing_draft_ids=(stored.draft_id,),
                )
            except Exception as exc:
                # Storage optimization must never turn a successful publication
                # into an operator-visible failure. Keep an auditable diagnostic.
                pending_repository.record_event(
                    stored.draft_id,
                    "WORKFLOW_PAYLOAD_COMPACTION_FAILED",
                    {"message": str(exc)[:2000]},
                )
        return {
            **workflow_to_dict(completed),
            "stage": "COMPLETED",
            "published": True,
            "publicationMode": stored_mode,
            "availableQuantity": publication_quantity,
            "stockStatus": linked.quantity_label,
            "sellerHubUrl": seller_hub_url(stored.marketplace_id),
            "reviseItemUrl": revise_listing_url(stored.marketplace_id, published.listing_id),
            "publicListingUrl": public_listing_url(stored.marketplace_id, published.listing_id),
            "sheetWarning": None,
            "campaignWarning": campaign_warning,
        }
    except Exception as exc:
        workflow_repository.set_status(stored.draft_id, "FAILED", last_error=str(exc))
        raise


def summarize_trading_fees(fees, warnings=()) -> dict:
    normalized = []
    total = None
    for fee in fees:
        name = str(fee.get("name") or "")
        value = str(fee.get("value") or "0")
        currency = str(fee.get("currency") or "")
        try:
            amount = Decimal(value)
        except (InvalidOperation, ValueError):
            continue
        entry = {"name": name, "value": format(amount, "f"), "currency": currency}
        if name == "ListingFee":
            total = {"value": format(amount, "f"), "currency": currency}
        elif amount != 0:
            normalized.append(entry)
    if total is None:
        amount = sum((Decimal(entry["value"]) for entry in normalized), Decimal("0"))
        currency = normalized[0]["currency"] if normalized else ""
        total = {"value": format(amount, "f"), "currency": currency}
    return {
        "total": total,
        "components": normalized,
        "warnings": list(warnings),
        "accountSpecific": True,
        "subscriptionContext": "seller OAuth account used by eBay Trading verification",
        "disclaimer": "Estimate only; the amount charged by eBay at publication is authoritative.",
    }


def summarize_inventory_listing_fees(
    payload: dict,
    marketplace_id: str,
    *,
    validation_warnings=(),
) -> dict:
    """Normalize getListingFees for one unpublished offer and marketplace."""

    if isinstance(payload.get("feeSummaries"), list):
        return _summarize_current_inventory_listing_fees(
            payload["feeSummaries"],
            marketplace_id,
            validation_warnings=validation_warnings,
        )

    # Backward-compatible parsing for the grouped response shape used by older
    # fixtures/integrations.
    groups = payload.get("fees")
    if not isinstance(groups, list):
        raise ListingContractError("eBay getListingFees returned an invalid fees field")
    group = next(
        (
            candidate
            for candidate in groups
            if isinstance(candidate, dict) and str(candidate.get("marketplaceId") or "") == marketplace_id
        ),
        None,
    )
    if group is None:
        raise ListingContractError(f"eBay getListingFees returned no fee summary for {marketplace_id}")
    summaries = group.get("feeSummaries")
    if not isinstance(summaries, list):
        raise ListingContractError("eBay getListingFees returned invalid feeSummaries")

    components = []
    total = Decimal("0")
    currency = ""
    for summary in summaries:
        if not isinstance(summary, dict) or not isinstance(summary.get("fee"), dict):
            continue
        fee = summary["fee"]
        try:
            amount = Decimal(str(fee.get("value") or "0"))
        except (InvalidOperation, ValueError):
            continue
        fee_currency = str(fee.get("currency") or "")
        if fee_currency:
            if currency and currency != fee_currency:
                raise ListingContractError("eBay getListingFees mixed fee currencies")
            currency = fee_currency
        total += amount
        components.append(
            {
                "name": str(summary.get("feeType") or "UNKNOWN_FEE"),
                "value": format(amount, "f"),
                "currency": fee_currency,
            }
        )
    return {
        "total": {"value": format(total, "f"), "currency": currency},
        "components": components,
        "warnings": list(validation_warnings),
        "accountSpecific": True,
        "source": "eBay Inventory API getListingFees",
        "excludesSaleFees": True,
        "disclaimer": (
            "Expected listing fees for the unpublished offer; transaction and other "
            "sale-dependent fees are excluded."
        ),
    }


def _summarize_current_inventory_listing_fees(groups: list, marketplace_id: str, *, validation_warnings=()) -> dict:
    group = next(
        (
            candidate
            for candidate in groups
            if isinstance(candidate, dict) and str(candidate.get("marketplaceId") or "") == marketplace_id
        ),
        None,
    )
    if group is None:
        raise ListingContractError(f"eBay getListingFees returned no fee summary for {marketplace_id}")
    raw_fees = group.get("fees")
    if not isinstance(raw_fees, list):
        raise ListingContractError("eBay getListingFees returned invalid fees")

    components = []
    listing_total = None
    currency = ""
    for raw in raw_fees:
        if not isinstance(raw, dict):
            continue
        amount = _inventory_fee_amount(raw.get("amount"), "amount")
        discount = _inventory_fee_amount(raw.get("promotionalDiscount"), "promotionalDiscount", optional=True)
        if amount is None:
            continue
        gross, fee_currency = amount
        reduction = discount[0] if discount is not None else Decimal("0")
        discount_currency = discount[1] if discount is not None else fee_currency
        if discount_currency and fee_currency and discount_currency != fee_currency:
            raise ListingContractError("eBay getListingFees mixed fee currencies")
        if fee_currency:
            if currency and currency != fee_currency:
                raise ListingContractError("eBay getListingFees mixed fee currencies")
            currency = fee_currency
        net = max(gross - reduction, Decimal("0"))
        fee_type = str(raw.get("feeType") or "UNKNOWN_FEE")
        if fee_type.casefold() == "listingfee":
            listing_total = net
            continue
        if gross == 0 and reduction == 0:
            continue
        components.append(
            {
                "name": fee_type,
                "value": format(net, "f"),
                "currency": fee_currency,
                "grossValue": format(gross, "f"),
                "promotionalDiscount": format(reduction, "f"),
            }
        )
    total = listing_total
    if total is None:
        total = sum((Decimal(component["value"]) for component in components), Decimal("0"))
    api_warnings = group.get("warnings") if isinstance(group.get("warnings"), list) else []
    return {
        "total": {"value": format(total, "f"), "currency": currency},
        "components": components,
        "warnings": [*validation_warnings, *api_warnings],
        "accountSpecific": True,
        "source": "eBay Inventory API getListingFees",
        "excludesSaleFees": True,
        "disclaimer": (
            "Expected net listing fees after eBay promotional discounts; transaction "
            "and other sale-dependent fees are excluded."
        ),
    }


def _inventory_fee_amount(value, field: str, *, optional: bool = False):
    if value is None and optional:
        return None
    if not isinstance(value, dict):
        raise ListingContractError(f"eBay getListingFees returned invalid {field}")
    try:
        amount = Decimal(str(value.get("value") or "0"))
    except (InvalidOperation, ValueError) as exc:
        raise ListingContractError(f"eBay getListingFees returned invalid {field}") from exc
    if not amount.is_finite() or amount < 0:
        raise ListingContractError(f"eBay getListingFees returned invalid {field}")
    return amount, str(value.get("currency") or "")


def build_listing_regeneration_fee_estimate(
    *,
    marketplace_id: str,
    currency: str,
    publication_mode: str,
    publication_quantity: int,
    regenerable,
    dry_run: PublicationDryRun,
    advertising_rate: object | None = None,
    regeneration_options: dict | None = None,
) -> dict:
    """Shape a zero insertion-fee estimate that the confirmation UI can display."""

    fee_currency = str(currency or "").strip() or MARKETPLACE_FEE_CURRENCY.get(marketplace_id, "EUR")
    estimate = {
        "source": "listing_regeneration",
        "total": {"value": "0.00", "currency": fee_currency},
        "components": [
            {
                "name": "CONTENT_REVISION",
                "value": "0.00",
                "currency": fee_currency,
            }
        ],
        "warnings": [],
        "accountSpecific": False,
        "excludesSaleFees": True,
        "disclaimer": (
            "Content revision of a live listing does not add insertion fees. "
            "Transaction fees after a sale are excluded; eBay remains authoritative."
        ),
        "publicationMode": publication_mode,
        "publicationQuantity": publication_quantity,
        "regenerateEbayId": regenerable.ebay_id,
        "apiModel": regenerable.api_model,
        "sku": regenerable.sku,
        "offerId": regenerable.offer_id,
        "inventoryItemPayload": dry_run.inventory_item_payload,
        "offerPayload": dry_run.offer_payload,
    }
    if regeneration_options is not None:
        estimate["regenerationOptions"] = dict(regeneration_options)
    current = getattr(regenerable, "current", None)
    if isinstance(current, dict):
        product = dry_run.inventory_item_payload.get("product") or {}
        estimate["regenerationChanges"] = {
            "currentTitle": str(current.get("title") or ""),
            "proposedTitle": str(product.get("title") or ""),
            "currentCategoryId": str(current.get("category_id") or ""),
            "proposedCategoryId": str(dry_run.offer_payload.get("categoryId") or ""),
        }
    if advertising_rate is not None:
        estimate["advertisingRate"] = format(normalize_percentage(advertising_rate, "advertising rate"), "f")
    return estimate


def prepare_listing_regeneration(
    stored: StoredListingDraft,
    *,
    publication_mode: str = PUBLICATION_REVIEW,
    advertising_rate: object | None = None,
    regeneration_options: dict | None = None,
    database: str | Path = DATABASE,
) -> dict:
    """Stage a scoped content revision of the live listing."""

    publication_mode = normalize_publication_mode(publication_mode)
    configured_rate = shop_advertising_rate(stored.shop_id, stored.marketplace_id, database=database)
    if configured_rate is not None:
        advertising_rate = configured_rate
    regenerable = resolve_listing_for_regeneration(stored.shop_id, stored.target_ebay_id, database=database)
    repository = AssistedPublicationRepository(database)
    repository.set_status(stored.draft_id, "VALIDATING")
    try:
        normalized_options = normalize_regeneration_options(regeneration_options)
        if _title_only_regeneration_options(normalized_options):
            title = _title_only_snapshot_title(stored)
            dry_run = PublicationDryRun(
                sku=str(regenerable.sku or ""),
                inventory_item_payload={"product": {"title": title}},
                offer_payload={"categoryId": regenerable.category_id},
            )
            fee_estimate = build_listing_regeneration_fee_estimate(
                marketplace_id=stored.marketplace_id,
                currency=MARKETPLACE_FEE_CURRENCY.get(stored.marketplace_id, "EUR"),
                publication_mode=publication_mode,
                publication_quantity=1,
                regenerable=regenerable,
                dry_run=dry_run,
                advertising_rate=advertising_rate,
                regeneration_options=normalized_options,
            )
            workflow = repository.set_status(
                stored.draft_id,
                "AWAITING_CONFIRMATION",
                fee_estimate=fee_estimate,
                offer_id=regenerable.offer_id,
                listing_id=regenerable.ebay_id,
            )
            return {
                **workflow_to_dict(workflow),
                "stage": "AWAITING_CONFIRMATION",
                "purpose": "regenerate",
                "regenerateEbayId": regenerable.ebay_id,
                "price": {
                    "mode": "preserve_live",
                    "message": "Existing eBay price and stock are preserved.",
                },
                "imageCount": 0,
                "videoCount": 0,
                "ebayVideoIds": [],
                "videoWarning": None,
                "published": False,
                "publicationMode": publication_mode,
                "publicationQuantity": 1,
                "warning": "Only the existing eBay listing title will be revised.",
            }
        context = _context(stored, database, preserve_live_price=True)
        _ensure_ready(context, database)
        if normalized_options["fullContent"]:
            repository.set_status(stored.draft_id, "UPLOADING_MEDIA")
            images = get_or_upload_ebay_images(
                context["connection"].account_id,
                prepare_approved_images(list(context["draft"].proposal.images)),
                EbayMediaClient(context["token_provider"]),
                EbayImageRepository(database),
                rights_confirmed=True,
            )
            image_urls = tuple(image.ebay_url for image in images)
            video_ids, video_warning = _best_effort_source_video_ids(context, database)
            video_urls = _source_video_urls(context)
        else:
            # A selective regeneration preserves live media. Avoiding supplier
            # media preparation/upload is what keeps title/category runs light.
            image_urls = tuple(
                str(url).strip()
                for url in (regenerable.current.get("images") or ())
                if str(url).strip()
            )
            if not image_urls:
                raise ListingContractError(
                    "live listing images could not be read; selective regeneration is blocked"
                )
            video_ids = ()
            video_warning = ""
            video_urls = ()
        existing_quantity = 1
        if regenerable.api_model == "inventory" and regenerable.offer_id:
            pending_client = EbayPendingOfferClient(context["token_provider"])
            snapshot = pending_client.get_offer(regenerable.offer_id, stored.marketplace_id)
            existing_quantity = max(0, snapshot.available_quantity)
        dry_run = build_publication_dry_run(
            stored,
            context["draft"],
            context["seller"],
            image_urls,
            quantity=existing_quantity,
            condition="NEW",
            price=context["preparation"].selling_price,
            currency=context["preparation"].selling_currency,
            video_ids=video_ids,
            video_urls=video_urls,
            sku=regenerable.sku,
            supplier_layout=_source_supplier_layout(context),
        )
        if normalized_options["reevaluateCategory"]:
            dry_run = _apply_stored_regeneration_warranty(
                stored,
                context,
                regenerable.ebay_id,
                dry_run,
                database,
            )
        dry_run = _apply_regeneration_scope(dry_run, regenerable, normalized_options)
        fee_estimate = build_listing_regeneration_fee_estimate(
            marketplace_id=stored.marketplace_id,
            currency=context["preparation"].selling_currency,
            publication_mode=publication_mode,
            publication_quantity=existing_quantity,
            regenerable=regenerable,
            dry_run=dry_run,
            advertising_rate=advertising_rate,
            regeneration_options=normalized_options,
        )
        workflow = repository.set_status(
            stored.draft_id,
            "AWAITING_CONFIRMATION",
            fee_estimate=fee_estimate,
            offer_id=regenerable.offer_id,
            listing_id=regenerable.ebay_id,
        )
        return {
            **workflow_to_dict(workflow),
            "stage": "AWAITING_CONFIRMATION",
            "purpose": "regenerate",
            "regenerateEbayId": regenerable.ebay_id,
            "price": {
                "mode": "preserve_live",
                "message": "Existing eBay price and stock are preserved.",
            },
            "imageCount": len(image_urls),
            "videoCount": len(video_ids),
            "ebayVideoIds": list(video_ids),
            "videoWarning": video_warning or None,
            "published": False,
            "publicationMode": publication_mode,
            "publicationQuantity": existing_quantity,
            "warning": (
                "Confirmation will apply only the selected regeneration scope. "
                "Price and stock stay unchanged."
            ),
        }
    except Exception as exc:
        repository.set_status(stored.draft_id, "FAILED", last_error=str(exc))
        raise


def normalize_regeneration_options(value: dict | None) -> dict:
    """Normalize the optional extension scope while preserving legacy full regeneration."""

    if value is None:
        return {
            "optimizeTitle": True,
            "reevaluateCategory": True,
            "refreshSupplier": True,
            "regenerateDescription": True,
            "humanReview": False,
            "fullContent": True,
        }
    if not isinstance(value, dict):
        raise ListingContractError("regenerationOptions must be a JSON object")
    optimize_title = value.get("optimizeTitle") is True
    reevaluate_category = value.get("reevaluateCategory") is True
    refresh_supplier = value.get("refreshSupplier") is True
    regenerate_description = value.get("regenerateDescription") is True
    if not (optimize_title or reevaluate_category or refresh_supplier or regenerate_description):
        raise ListingContractError("select at least one regeneration option")
    return {
        "optimizeTitle": optimize_title,
        "reevaluateCategory": reevaluate_category,
        "refreshSupplier": refresh_supplier,
        "regenerateDescription": regenerate_description,
        "humanReview": reevaluate_category or value.get("humanReview") is not False,
        "fullContent": (
            optimize_title and reevaluate_category and refresh_supplier
            and regenerate_description
        ),
    }


def _title_only_regeneration_options(options: dict) -> bool:
    return bool(
        options.get("optimizeTitle") is True
        and options.get("reevaluateCategory") is False
        and options.get("refreshSupplier") is False
        and options.get("regenerateDescription") is False
    )


def _description_only_regeneration_options(options: dict) -> bool:
    return bool(
        options.get("regenerateDescription") is True
        and options.get("optimizeTitle") is False
        and options.get("reevaluateCategory") is False
    )


def _title_only_snapshot_title(stored: StoredListingDraft) -> str:
    snapshot = stored.current_snapshot if isinstance(stored.current_snapshot, dict) else {}
    proposal = snapshot.get("proposal") if isinstance(snapshot.get("proposal"), dict) else {}
    title = str(proposal.get("title") or "").strip()
    if not title or len(title) > 80:
        raise ListingContractError("title must contain between 1 and 80 characters")
    return title


def _current_aspect_payload(current: dict) -> dict[str, list[str]]:
    aspects: dict[str, list[str]] = {}
    for item in current.get("aspects") or ():
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        value = str(item.get("value") or "").strip()
        if name and value:
            aspects.setdefault(name, []).append(value)
    return aspects


def _apply_regeneration_scope(
    dry_run: PublicationDryRun,
    regenerable,
    options: dict,
) -> PublicationDryRun:
    """Preserve every live field that the operator did not select."""

    if options.get("fullContent"):
        return dry_run
    current = getattr(regenerable, "current", None)
    if not isinstance(current, dict):
        raise ListingContractError("live listing content is required for selective regeneration")
    current_images = [str(url).strip() for url in current.get("images") or () if str(url).strip()]
    if not current_images:
        raise ListingContractError(
            "live listing images could not be read; selective regeneration is blocked"
        )
    inventory_payload = copy.deepcopy(dry_run.inventory_item_payload)
    offer_payload = copy.deepcopy(dry_run.offer_payload)
    product = inventory_payload.setdefault("product", {})
    if not options.get("optimizeTitle"):
        product["title"] = str(current.get("title") or "")
    if not options.get("reevaluateCategory"):
        offer_payload["categoryId"] = str(current.get("category_id") or "")
        current_aspects = _current_aspect_payload(current)
        if current_aspects:
            product["aspects"] = current_aspects
        else:
            product.pop("aspects", None)
    if not options.get("regenerateDescription"):
        offer_payload["listingDescription"] = str(current.get("description") or "")
    # Selective regeneration never rewrites photos.
    product["imageUrls"] = current_images
    return PublicationDryRun(
        dry_run.sku,
        inventory_payload,
        offer_payload,
        dry_run.writes_performed,
        dry_run.fallback_return_policy_id,
    )


def _apply_stored_regeneration_warranty(
    stored: StoredListingDraft,
    context: dict,
    ebay_id: str,
    dry_run: PublicationDryRun,
    database: str | Path,
) -> PublicationDryRun:
    """Overlay managed/manual warranty after GPT so regeneration cannot remove it."""

    managed = is_vevor(context["source"].source_type)
    setting = get_listing_compliance(stored.shop_id, ebay_id, database=database)
    duration = 1 if managed else (setting.warranty_duration if setting else None)
    unit = "YEAR" if managed else (setting.warranty_unit if setting else None)
    if not duration or not unit:
        return dry_run
    taxonomy = LazyTaxonomyResolver(TaxonomyRepository(database), EbayTaxonomyClient())
    definitions = taxonomy.get_or_refresh_category_aspects(
        stored.marketplace_id, str(dry_run.offer_payload.get("categoryId") or "")
    )
    category_id = str(dry_run.offer_payload.get("categoryId") or "")
    resolution = resolve_warranty_aspect(stored.marketplace_id, definitions, duration, unit, database=database)
    try:
        record_aspect_resolution(
            resolution,
            shop_id=stored.shop_id,
            ebay_id=ebay_id,
            marketplace_id=stored.marketplace_id,
            category_id=category_id,
            details={"workflow": "regeneration", "message": resolution.message},
            database=database,
        )
    except Exception:
        pass
    if resolution.outcome == "required_missing":
        raise ListingContractError(resolution.message or "a required manufacturer warranty value is missing")
    if resolution.outcome != "resolved":
        return dry_run
    definition = resolution.definition
    value = resolution.value
    inventory_payload = copy.deepcopy(dry_run.inventory_item_payload)
    inventory_payload.setdefault("product", {}).setdefault("aspects", {})[definition.name] = [value]
    return PublicationDryRun(
        dry_run.sku, inventory_payload, dry_run.offer_payload, dry_run.writes_performed,
        dry_run.fallback_return_policy_id,
    )


def confirm_listing_regeneration(
    stored: StoredListingDraft,
    *,
    publication_mode: str = PUBLICATION_REVIEW,
    database: str | Path = DATABASE,
) -> dict:
    """Write regenerated content onto the existing eBay listing."""

    workflow_repository = AssistedPublicationRepository(database)
    workflow = workflow_repository.get(stored.draft_id)
    if workflow is None or not isinstance(workflow.fee_estimate, dict):
        raise ListingContractError("listing regeneration must be prepared before confirmation")
    if workflow.fee_estimate.get("source") != "listing_regeneration":
        raise ListingContractError("stored preparation is not a listing regeneration")
    if workflow.status not in {"AWAITING_CONFIRMATION", "PUBLISHING", "FAILED"}:
        raise ListingContractError(f"listing regeneration cannot be confirmed from status {workflow.status}")
    requested_mode = normalize_publication_mode(publication_mode)
    stored_mode = normalize_publication_mode(workflow.fee_estimate.get("publicationMode", PUBLICATION_REVIEW))
    if requested_mode != stored_mode:
        raise ListingContractError("publication mode changed after regeneration preparation")
    regenerable = resolve_listing_for_regeneration(stored.shop_id, stored.target_ebay_id, database=database)
    dry_run = PublicationDryRun(
        sku=str(workflow.fee_estimate.get("sku") or regenerable.sku or ""),
        inventory_item_payload=workflow.fee_estimate.get("inventoryItemPayload") or {},
        offer_payload=workflow.fee_estimate.get("offerPayload") or {},
    )
    if not isinstance(dry_run.inventory_item_payload, dict) or not isinstance(dry_run.offer_payload, dict):
        raise ListingContractError("stored regeneration payloads are missing")
    normalized_options = normalize_regeneration_options(
        workflow.fee_estimate.get("regenerationOptions")
    )
    if _title_only_regeneration_options(normalized_options):
        title = _title_only_snapshot_title(stored)

        def title_token_provider(force_refresh: bool = False):
            return get_valid_access_token(
                stored.shop_id,
                force_refresh=force_refresh,
                database=str(database),
            )

        pending_client = (
            EbayPendingOfferClient(title_token_provider)
            if regenerable.api_model == "inventory"
            else None
        )
        trading_client = (
            None
            if regenerable.api_model == "inventory"
            else EbayClient(
                load_ebay_config(
                    stored.shop_id,
                    get_ebay_marketplace_site_id(stored.marketplace_id),
                ),
                token_provider=title_token_provider,
            )
        )
        workflow_repository.set_status(
            stored.draft_id,
            "PUBLISHING",
            listing_id=regenerable.ebay_id,
        )
        try:
            from projects.seller_workspace.services.ebay.listing_protection import (
                assert_listings_writable,
            )

            assert_listings_writable(
                stored.shop_id,
                [regenerable.ebay_id],
                database=database,
            )
            apply_listing_title_revision(
                api_model=regenerable.api_model,
                ebay_id=regenerable.ebay_id,
                marketplace_id=stored.marketplace_id,
                title=title,
                sku=regenerable.sku,
                inventory_client=pending_client,
                trading_client=trading_client,
            )
            verified = resolve_listing_for_regeneration(
                stored.shop_id,
                regenerable.ebay_id,
                database=database,
                trading_client=trading_client,
                inventory_client=pending_client,
            )
            verified_title = str(
                verified.current.get("title") or verified.listing_title or ""
            ).strip()
            if verified_title != title:
                raise ListingContractError(
                    "eBay did not apply the regenerated title: "
                    f"expected {title!r}, got {verified_title!r}"
                )
        except Exception as exc:
            workflow_repository.set_status(
                stored.draft_id,
                "FAILED",
                offer_id=regenerable.offer_id,
                listing_id=regenerable.ebay_id,
                last_error=str(exc),
            )
            raise
        completed = workflow_repository.set_status(
            stored.draft_id,
            "COMPLETED",
            offer_id=regenerable.offer_id,
            listing_id=regenerable.ebay_id,
            last_error=None,
        )
        record_listing_regeneration(
            stored.shop_id,
            regenerable.ebay_id,
            category_id=verified.category_id,
            category_name=verified.category_name,
            database=database,
        )
        return {
            **workflow_to_dict(completed),
            "stage": "COMPLETED",
            "purpose": "regenerate",
            "published": True,
            "regenerateEbayId": regenerable.ebay_id,
            "listingId": regenerable.ebay_id,
            "categoryId": verified.category_id,
            "publicListingUrl": public_listing_url(
                stored.marketplace_id, regenerable.ebay_id
            ),
            "publicationMode": requested_mode,
        }

    if _description_only_regeneration_options(normalized_options):
        description = str(
            dry_run.offer_payload.get("listingDescription") or ""
        ).strip()
        if not description:
            raise ListingContractError("the supplier description is empty")

        def description_token_provider(force_refresh: bool = False):
            return get_valid_access_token(
                stored.shop_id,
                force_refresh=force_refresh,
                database=str(database),
            )

        pending_client = (
            EbayPendingOfferClient(description_token_provider)
            if regenerable.api_model == "inventory"
            else None
        )
        trading_client = (
            None
            if regenerable.api_model == "inventory"
            else EbayClient(
                load_ebay_config(
                    stored.shop_id,
                    get_ebay_marketplace_site_id(stored.marketplace_id),
                ),
                token_provider=description_token_provider,
            )
        )
        workflow_repository.set_status(
            stored.draft_id,
            "PUBLISHING",
            listing_id=regenerable.ebay_id,
        )
        try:
            from projects.seller_workspace.services.ebay.listing_protection import (
                assert_listings_writable,
            )

            assert_listings_writable(
                stored.shop_id,
                [regenerable.ebay_id],
                database=database,
            )
            apply_listing_description_revision(
                api_model=regenerable.api_model,
                ebay_id=regenerable.ebay_id,
                marketplace_id=stored.marketplace_id,
                description=description,
                offer_id=regenerable.offer_id,
                inventory_client=pending_client,
                trading_client=trading_client,
            )
            if regenerable.api_model == "inventory":
                verified_document = pending_client.get_offer_document(
                    regenerable.offer_id, stored.marketplace_id
                )
                verified_description = str(
                    verified_document.get("listingDescription") or ""
                ).strip()
            else:
                verified_description = str(
                    trading_client.get_listing_content(
                        regenerable.ebay_id
                    ).description_html
                    or ""
                ).strip()
            if verified_description != description:
                raise ListingContractError(
                    "eBay did not apply the regenerated supplier description"
                )
        except Exception as exc:
            workflow_repository.set_status(
                stored.draft_id,
                "FAILED",
                offer_id=regenerable.offer_id,
                listing_id=regenerable.ebay_id,
                last_error=str(exc),
            )
            raise
        completed = workflow_repository.set_status(
            stored.draft_id,
            "COMPLETED",
            offer_id=regenerable.offer_id,
            listing_id=regenerable.ebay_id,
            last_error=None,
        )
        record_listing_regeneration(
            stored.shop_id,
            regenerable.ebay_id,
            category_id=regenerable.category_id,
            category_name=regenerable.category_name,
            database=database,
        )
        return {
            **workflow_to_dict(completed),
            "stage": "COMPLETED",
            "purpose": "regenerate",
            "published": True,
            "regenerateEbayId": regenerable.ebay_id,
            "listingId": regenerable.ebay_id,
            "categoryId": regenerable.category_id,
            "publicListingUrl": public_listing_url(
                stored.marketplace_id, regenerable.ebay_id
            ),
            "publicationMode": requested_mode,
        }

    # Broader regeneration scopes still build and validate a complete content
    # payload. Their price and quantity remain preserved.
    context = _context(stored, database, preserve_live_price=True)
    workflow_repository.set_status(stored.draft_id, "PUBLISHING", listing_id=regenerable.ebay_id)
    pending_client = EbayPendingOfferClient(context["token_provider"])
    trading_client = None
    item_location = None
    if regenerable.api_model != "inventory":
        trading_client = EbayClient(
            load_ebay_config(stored.shop_id, get_ebay_marketplace_site_id(stored.marketplace_id)),
            token_provider=context["token_provider"],
        )
        location_document = build_shop_rest_client(stored.shop_id, database=str(database)).get_json(
            f"/sell/inventory/v1/location/{context['seller'].inventory_location_key}",
            marketplace_id=stored.marketplace_id,
        )
        item_location = location_document.get("location", {}).get("address", {})
    try:
        from projects.seller_workspace.services.ebay.listing_protection import (
            assert_listings_writable,
        )

        assert_listings_writable(
            stored.shop_id,
            [regenerable.ebay_id],
            database=database,
        )
        apply_listing_content_revision(
            api_model=regenerable.api_model,
            ebay_id=regenerable.ebay_id,
            marketplace_id=stored.marketplace_id,
            sku=regenerable.sku,
            offer_id=regenerable.offer_id,
            dry_run=dry_run,
            inventory_client=pending_client if regenerable.api_model == "inventory" else None,
            trading_client=trading_client,
            item_location=item_location,
            current_listing_aspects=regenerable.current.get("aspects") or (),
        )
        verified = resolve_listing_for_regeneration(
            stored.shop_id,
            regenerable.ebay_id,
            database=database,
            trading_client=trading_client,
        )
        expected_category_id = str(dry_run.offer_payload.get("categoryId") or "").strip()
        if verified.category_id != expected_category_id:
            raise ListingContractError(
                "eBay did not apply the regenerated category: "
                f"expected {expected_category_id}, got {verified.category_id}"
            )
    except Exception as exc:
        workflow_repository.set_status(
            stored.draft_id,
            "FAILED",
            offer_id=regenerable.offer_id,
            listing_id=regenerable.ebay_id,
            last_error=str(exc),
        )
        raise
    completed = workflow_repository.set_status(
        stored.draft_id,
        "COMPLETED",
        offer_id=regenerable.offer_id,
        listing_id=regenerable.ebay_id,
        last_error=None,
    )
    record_listing_regeneration(
        stored.shop_id,
        regenerable.ebay_id,
        category_id=verified.category_id,
        category_name=verified.category_name,
        database=database,
    )
    regenerated_warranty = warranty_from_inventory_payload(
        stored.marketplace_id, dry_run.inventory_item_payload, database=database
    )
    managed = is_vevor(context["source"].source_type)
    previous_compliance = get_listing_compliance(stored.shop_id, regenerable.ebay_id, database=database)
    record_compliance_applied(
        stored.shop_id,
        regenerable.ebay_id,
        stored.marketplace_id,
        duration=(1 if managed else (previous_compliance.warranty_duration if previous_compliance else None)),
        unit=("YEAR" if managed else (previous_compliance.warranty_unit if previous_compliance else None)),
        source=("vevor" if managed else (previous_compliance.warranty_source if previous_compliance else "none")),
        aspect_name=(regenerated_warranty[0] if regenerated_warranty else None),
        ebay_value=(regenerated_warranty[1] if regenerated_warranty else None),
        location_applied=True,
        warranty_applied=regenerated_warranty is not None,
        database=database,
    )
    return {
        **workflow_to_dict(completed),
        "stage": "COMPLETED",
        "purpose": "regenerate",
        "published": True,
        "regenerateEbayId": regenerable.ebay_id,
        "listingId": regenerable.ebay_id,
        "categoryId": verified.category_id,
        "publicListingUrl": public_listing_url(stored.marketplace_id, regenerable.ebay_id),
        "publicationMode": requested_mode,
    }


def _context(
    stored: StoredListingDraft,
    database: str | Path,
    *,
    preserve_live_price: bool = False,
) -> dict:
    if stored.status != "VALIDATED_DRAFT":
        raise ListingContractError("assisted publication requires a VALIDATED_DRAFT")
    settings = get_shop_integration_settings(stored.shop_id, database=database)
    if not settings.integration_validated:
        raise ListingContractError("shop eBay integration is not validated")
    connection = get_shop_connection(stored.shop_id, database=str(database))
    if connection is None:
        raise ListingContractError("connected eBay account is missing")
    source = get_product_source(get_listing_draft_product_id(stored.draft_id, database=database), database=database)
    pricing = get_shop_listing_pricing(stored.shop_id, database=database)
    if source is None:
        raise ListingContractError("canonical product source is missing")
    if pricing is None:
        raise ListingContractError("shop pricing configuration is missing")

    def token_provider(force_refresh: bool = False):
        return get_valid_access_token(stored.shop_id, force_refresh=force_refresh, database=str(database))

    seller, resolved_readiness = resolve_shop_seller_marketplace_config(
        stored.shop_id,
        connection.account_id,
        stored.marketplace_id,
        database=database,
    )
    if not seller.enabled:
        raise ListingContractError(f"seller configuration for {stored.marketplace_id} is disabled")
    draft = parse_prepared_listing_draft(stored.current_snapshot)
    taxonomy_repository = TaxonomyRepository(database)
    tree = taxonomy_repository.get_tree_metadata(stored.marketplace_id)
    if tree is not None:
        cached_aspects = taxonomy_repository.get_category_aspects(
            stored.marketplace_id,
            tree.category_tree_version,
            draft.category.selected_category_id,
        )
        if cached_aspects is not None:
            draft = replace(
                draft,
                proposal=normalize_taxonomy_number_aspects(draft.proposal, cached_aspects.definitions),
            )
    preparation_source = source
    if preserve_live_price:
        # A regeneration updates content only. The nominal price exists solely
        # to build the transient payload; Inventory merging restores the live
        # offer price, while Trading revision never sends a price or quantity.
        preparation_source = replace(
            source,
            raw_payload={
                **source.raw_payload,
                "source_price": "1.00",
                "source_currency": marketplace_currency(stored.marketplace_id),
            },
        )
    preparation = build_item_draft_preparation(stored, draft, preparation_source, pricing, database=database)

    return {
        "database": database,
        "draft": draft,
        "source": source,
        "pricing": pricing,
        "seller": seller,
        "connection": connection,
        "preparation": preparation,
        "token_provider": token_provider,
        "resolved_readiness": resolved_readiness,
    }


def _ensure_ready(context: dict, database: str | Path) -> None:
    """Honor a live readiness report, but skip eBay policy GETs when config is already local."""

    report = context.get("resolved_readiness")
    if report is None:
        if context.get("seller") is not None:
            return
        report = check_seller_readiness(
            context["connection"].shop_id,
            database=str(database),
        )
    if not report.ready:
        raise ListingContractError(f"seller prerequisites are missing: {', '.join(report.missing)}")


def _resumable_dry_run(stored, context: dict, pending, *, publication_quantity: int = 0):
    """Reuse audited eBay media/payloads only when the current draft still matches."""

    if pending is None or pending.status not in {"PREPARED", "INVENTORY_ITEM_CREATED", "OFFER_CREATED"}:
        return None
    image_urls = pending.inventory_payload.get("product", {}).get("imageUrls")
    if not isinstance(image_urls, list) or not image_urls:
        raise ListingContractError("stored pending offer has no reusable eBay images")
    if len(image_urls) != len(context["draft"].proposal.images):
        if not getattr(pending, "listing_draft_id", None):
            raise ListingContractError(
                "validated draft media changed after eBay preparation; create a new internal draft"
            )
        current_fingerprint = _source_media_fingerprint(context["draft"].proposal.images)
        repository = PendingOfferRepository(context.get("database", DATABASE))
        stored_fingerprint = repository.source_media_fingerprint(pending.listing_draft_id)
        if stored_fingerprint:
            media_unchanged = stored_fingerprint == current_fingerprint
        else:
            media_unchanged = _legacy_pending_media_matches(
                context, pending, image_urls, repository
            )
            if media_unchanged:
                repository.record_source_media_fingerprint(
                    pending.listing_draft_id,
                    current_fingerprint,
                    event_type="SOURCE_MEDIA_FINGERPRINT_BACKFILLED",
                )
        if not media_unchanged:
            raise ListingContractError(
                "validated draft media changed after eBay preparation; create a new internal draft"
            )
    candidate = build_publication_dry_run(
        stored,
        context["draft"],
        _seller_config_for_pending_offer(context["seller"], pending),
        tuple(str(url) for url in image_urls),
        quantity=publication_quantity,
        condition="NEW",
        price=context["preparation"].selling_price,
        currency=context["preparation"].selling_currency,
        video_ids=_video_ids_from_payload(pending.inventory_payload),
        video_urls=_source_video_urls(context),
        supplier_layout=_source_supplier_layout(context),
    )
    identifier_upgrade = _is_identifier_fallback_upgrade(pending.inventory_payload, candidate.inventory_item_payload)
    if candidate.sku != pending.sku:
        raise ListingContractError(
            "validated draft or shop pricing changed after eBay preparation; "
            "create and validate a new internal draft"
        )
    if pending.status == "PREPARED":
        rebuilt = (
            candidate.inventory_item_payload != pending.inventory_payload
            or candidate.offer_payload != pending.offer_payload
        )
        return candidate, rebuilt or identifier_upgrade
    if candidate.offer_payload != pending.offer_payload:
        raise ListingContractError(
            "validated draft or shop pricing changed after eBay preparation; "
            "create and validate a new internal draft"
        )
    if candidate.inventory_item_payload != pending.inventory_payload and not identifier_upgrade:
        raise ListingContractError(
            "validated draft product changed after eBay preparation; " "create and validate a new internal draft"
        )
    return candidate, identifier_upgrade


def _source_media_fingerprint(images) -> str:
    encoded = json.dumps(
        [str(value) for value in images],
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _legacy_pending_media_matches(context, pending, image_urls, repository) -> bool:
    """Validate an older pending offer created before source fingerprints existed."""

    if repository.draft_unchanged_since_preparation(pending.listing_draft_id):
        return True
    prepared = prepare_approved_images(list(context["draft"].proposal.images))
    current_hashes = tuple(image.sha256 for image in prepared.images)
    pending_hashes = EbayImageRepository(repository.database).source_hashes_for_ebay_urls(
        pending.ebay_account_id,
        tuple(str(url) for url in image_urls),
    )
    return pending_hashes is not None and current_hashes == pending_hashes


def _seller_config_for_pending_offer(seller_config, pending):
    """Reuse the configured return fallback already audited on an eBay Offer.

    Trading error 21920443 can replace the default buyer-paid return policy
    with the configured seller-paid fallback before the pending Offer is
    created.  A later resume must rebuild that exact payload.  Only the
    currently configured fallback is accepted; an unknown or obsolete policy
    remains a real payload change and is rejected by the normal comparison.
    """

    if pending is None:
        return seller_config
    policies = pending.offer_payload.get("listingPolicies", {})
    if not isinstance(policies, dict):
        return seller_config
    pending_return_policy = str(policies.get("returnPolicyId") or "").strip()
    default_return_policy = str(
        getattr(seller_config, "return_policy_id", "") or ""
    ).strip()
    fallback_return_policy = str(
        getattr(seller_config, "fallback_return_policy_id", "") or ""
    ).strip()
    if (
        fallback_return_policy
        and fallback_return_policy != default_return_policy
        and pending_return_policy == fallback_return_policy
    ):
        return replace(seller_config, return_policy_id=fallback_return_policy)
    return seller_config


def _is_identifier_fallback_upgrade(previous: dict, current: dict) -> bool:
    """Allow adding Brand/MPN or a listing videoId on an unpublished inventory item."""

    if previous == current:
        return False
    reduced = copy.deepcopy(current)
    current_product = reduced.get("product")
    previous_product = previous.get("product")
    if not isinstance(current_product, dict) or not isinstance(previous_product, dict):
        return False
    added_values: list[str] = []
    video_added = False
    if "videoIds" not in previous_product:
        video_ids = current_product.pop("videoIds", None)
        if video_ids is not None:
            if (
                not isinstance(video_ids, list)
                or not video_ids
                or any(not isinstance(item, str) or not item.strip() for item in video_ids)
            ):
                return False
            video_added = True
    elif current_product.get("videoIds") != previous_product.get("videoIds"):
        return False
    for field in ("brand", "mpn"):
        if field not in previous_product:
            value = current_product.pop(field, None)
            if value is None:
                continue
            if not isinstance(value, str) or not value.strip():
                return False
            added_values.append(value)
        elif current_product.get(field) != previous_product.get(field):
            return False
    if not added_values and not video_added:
        return False
    current_aspects = current_product.get("aspects")
    previous_aspects = previous_product.get("aspects")
    if not isinstance(current_aspects, dict) or not isinstance(previous_aspects, dict):
        return False
    if current_aspects == previous_aspects:
        return reduced == previous
    if not added_values:
        return False
    allowed = [[value] for value in added_values]
    additions = [name for name in current_aspects if name not in previous_aspects and current_aspects[name] in allowed]
    if len(additions) != 1:
        return False
    current_aspects.pop(additions[0])
    return reduced == previous


def _source_video_urls(context: dict) -> tuple[str, ...]:
    source = context.get("source")
    payload = getattr(source, "canonical_payload", None)
    return video_urls_from_canonical_payload(payload)


def _source_supplier_layout(context: dict) -> dict | None:
    source = context.get("source")
    payload = getattr(source, "canonical_payload", None)
    return supplier_layout_from_payload(payload)


def _video_ids_from_payload(payload: dict | None) -> tuple[str, ...]:
    product = payload.get("product") if isinstance(payload, dict) else None
    raw_ids = product.get("videoIds") if isinstance(product, dict) else None
    if not isinstance(raw_ids, list):
        return ()
    return tuple(str(item).strip() for item in raw_ids if str(item).strip())


def _best_effort_source_video_ids(context: dict, database: str | Path) -> tuple[tuple[str, ...], str]:
    videos = context["source"].canonical_payload.get("videos") or ()
    urls = tuple(str(item) for item in videos if isinstance(item, str) and item.strip())
    if not urls:
        return (), ""
    notes: list[str] = []
    page_url = str(context["source"].canonical_payload.get("source_url") or "").strip()
    try:
        video_ids = get_or_upload_source_videos(
            context["connection"].account_id,
            urls,
            EbayMediaClient(context["token_provider"]),
            EbayVideoRepository(database),
            title=context["draft"].proposal.title,
            rights_confirmed=True,
            page_url=page_url or None,
            warnings=notes,
        )
    except Exception as exc:
        return (), f"La vidéo n'a pas pu être transférée vers eBay : {exc}"
    if video_ids:
        return video_ids, ""
    if not any(is_uploadable_source_video_url(url) for url in urls):
        return (), ""
    detail = "; ".join(notes[:3]) if notes else "échec Media API"
    return (), f"La vidéo n'a pas pu être transférée vers eBay : {detail}"


def normalize_publication_mode(value: object) -> str:
    normalized = str(value or "").strip().lower()
    if normalized not in PUBLICATION_MODES:
        raise ListingContractError("publicationMode must be review or immediate")
    return normalized


def get_shop_default_quantity(shop_id: int, *, database: str | Path = DATABASE) -> int:
    with connect_database(database) as conn:
        row = conn.execute("SELECT defaultQuantity FROM shopParameters WHERE shopId = ?", (shop_id,)).fetchone()
    if row is None or isinstance(row[0], bool):
        raise ListingContractError(f"shop {shop_id} default quantity is missing")
    try:
        quantity = int(row[0])
    except (TypeError, ValueError) as exc:
        raise ListingContractError(f"shop {shop_id} default quantity is invalid") from exc
    if quantity <= 0:
        raise ListingContractError(f"shop {shop_id} default quantity must be greater than zero")
    return quantity
