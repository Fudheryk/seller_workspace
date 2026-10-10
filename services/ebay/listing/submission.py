from __future__ import annotations

from dataclasses import dataclass

from projects.seller_workspace.services.ebay.client import EbayApiError
from projects.seller_workspace.services.ebay.listing.models import ListingContractError
from projects.seller_workspace.services.ebay.listing.publisher import PublicationDryRun
from projects.seller_workspace.services.ebay.listing.submission_repository import (
    EbayDraftSubmissionRepository,
    StoredEbayDraftSubmission,
)


@dataclass(frozen=True)
class EbayDraftSubmissionResult:
    submission: StoredEbayDraftSubmission
    inventory_item_written: bool
    offer_created: bool
    offer_reused: bool


def submit_unpublished_ebay_offer(
    listing_draft_id: int,
    ebay_account_id: int,
    marketplace_id: str,
    dry_run: PublicationDryRun,
    client,
    repository: EbayDraftSubmissionRepository,
) -> EbayDraftSubmissionResult:
    """Create/resume Inventory Item + unpublished Offer; never publish it."""

    submission = repository.prepare(
        listing_draft_id,
        ebay_account_id,
        marketplace_id,
        dry_run,
    )
    if submission.status == "OFFER_CREATED":
        return EbayDraftSubmissionResult(submission, False, False, True)

    inventory_written = False
    try:
        client.create_or_replace_inventory_item(
            dry_run.sku,
            dry_run.inventory_item_payload,
            marketplace_id,
        )
        inventory_written = True
        repository.mark_inventory_created(listing_draft_id)

        matching = tuple(
            offer
            for offer in client.get_offers(dry_run.sku, marketplace_id)
            if offer.sku == dry_run.sku and offer.marketplace_id == marketplace_id
        )
        if len(matching) > 1:
            raise ListingContractError(
                f"multiple eBay offers already exist for SKU {dry_run.sku}; manual resolution required"
            )
        if matching:
            submission = repository.mark_offer_created(listing_draft_id, matching[0].offer_id)
            return EbayDraftSubmissionResult(submission, inventory_written, False, True)

        offer_id = client.create_offer(dry_run.offer_payload, marketplace_id)
        submission = repository.mark_offer_created(listing_draft_id, offer_id)
        return EbayDraftSubmissionResult(submission, inventory_written, True, False)
    except (EbayApiError, ListingContractError) as exc:
        repository.record_error(listing_draft_id, str(exc))
        raise
