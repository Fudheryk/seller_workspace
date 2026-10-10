from __future__ import annotations

from dataclasses import dataclass

from projects.seller_workspace.services.ebay.client import EbayApiError
from projects.seller_workspace.services.ebay.listing.item_draft import ItemDraftPreparation
from projects.seller_workspace.services.ebay.listing.item_draft_repository import ItemDraftSubmissionRepository, StoredItemDraftSubmission
from projects.seller_workspace.services.ebay.listing.models import ListingContractError


@dataclass(frozen=True)
class ItemDraftSubmissionResult:
    submission: StoredItemDraftSubmission
    created: bool
    reused: bool


def submit_item_draft(
    listing_draft_id: int,
    ebay_account_id: int,
    marketplace_id: str,
    preparation: ItemDraftPreparation,
    client,
    repository: ItemDraftSubmissionRepository,
) -> ItemDraftSubmissionResult:
    """Create exactly one eBay seller draft. This function cannot publish it."""

    submission = repository.prepare(
        listing_draft_id,
        ebay_account_id,
        marketplace_id,
        preparation,
    )
    if submission.status == "CREATED":
        return ItemDraftSubmissionResult(submission, False, True)
    if submission.last_error:
        raise ListingContractError(
            "a previous createItemDraft attempt has an uncertain outcome; inspect eBay Seller Hub "
            "before any manual retry to avoid creating a duplicate"
        )
    try:
        created = client.create_item_draft(preparation.payload, marketplace_id)
        submission = repository.mark_created(listing_draft_id, created)
        return ItemDraftSubmissionResult(submission, True, False)
    except EbayApiError as exc:
        repository.record_error(listing_draft_id, str(exc))
        raise
