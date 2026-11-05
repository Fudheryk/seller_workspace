from __future__ import annotations

from dataclasses import dataclass

from projects.seller_workspace.services.ebay.client import EbayApiError
from projects.seller_workspace.services.ebay.inventory_client import EbayInventoryRequestError
from projects.seller_workspace.services.ebay.listing.models import ListingContractError
from projects.seller_workspace.services.ebay.listing.pending_offer_repository import PendingOfferRepository, StoredPendingOffer
from projects.seller_workspace.services.ebay.listing.publisher import PublicationDryRun


@dataclass(frozen=True)
class PendingOfferResult:
    offer: StoredPendingOffer
    inventory_item_written: bool = False
    offer_created: bool = False
    remote_offer_reused: bool = False


def create_pending_offer(
    listing_draft_id: int,
    ebay_account_id: int,
    marketplace_id: str,
    dry_run: PublicationDryRun,
    client,
    repository: PendingOfferRepository,
    *,
    source_media_fingerprint: str | None = None,
) -> PendingOfferResult:
    """Create the Inventory Item and unpublished Offer, both with quantity zero.

    Input: an already validated internal draft rendered as a complete PublicationDryRun.
    Output: persisted resumable state. This function never calls publishOffer.
    """

    _require_zero_quantity(dry_run)
    return create_unpublished_offer(
        listing_draft_id, ebay_account_id, marketplace_id, dry_run, client, repository,
        source_media_fingerprint=source_media_fingerprint,
    )


def create_unpublished_offer(
    listing_draft_id: int,
    ebay_account_id: int,
    marketplace_id: str,
    dry_run: PublicationDryRun,
    client,
    repository: PendingOfferRepository,
    *,
    source_media_fingerprint: str | None = None,
) -> PendingOfferResult:
    """Create a resumable unpublished Offer with its audited non-negative quantity."""

    _publication_quantity(dry_run)
    offer = repository.prepare(
        listing_draft_id,
        ebay_account_id,
        marketplace_id,
        dry_run,
        source_media_fingerprint=source_media_fingerprint,
    )
    if offer.status == "OFFER_CREATED":
        return PendingOfferResult(offer, remote_offer_reused=True)
    if offer.status in {"PUBLISHING", "PENDING_REVIEW", "PUBLISHED_LIVE"}:
        return PendingOfferResult(offer, remote_offer_reused=True)
    if offer.status != "PREPARED" and offer.status != "INVENTORY_ITEM_CREATED":
        raise ListingContractError(f"pending offer cannot be created from status {offer.status}")

    inventory_written = False
    try:
        if offer.status == "PREPARED":
            write_result = client.create_or_replace_inventory_item(
                dry_run.sku, dry_run.inventory_item_payload, marketplace_id
            )
            inventory_written = True
            reconciliation_state = getattr(write_result, "reconciliation_state", "not_needed")
            if reconciliation_state != "not_needed":
                repository.record_event(
                    listing_draft_id,
                    "INVENTORY_ITEM_RECONCILED",
                    {
                        "sku": dry_run.sku,
                        "state": reconciliation_state,
                        "retryPerformed": bool(getattr(write_result, "retry_performed", False)),
                    },
                )
            offer = repository.transition(
                offer, {"PREPARED"}, "INVENTORY_ITEM_CREATED",
                event_type="INVENTORY_ITEM_CREATED",
            )
        matches = tuple(
            candidate for candidate in client.get_offers(dry_run.sku, marketplace_id)
            if candidate.sku == dry_run.sku and candidate.marketplace_id == marketplace_id
        )
        if len(matches) > 1:
            raise ListingContractError(
                f"multiple eBay offers exist for SKU {dry_run.sku}; manual resolution required"
            )
        if matches:
            offer = repository.transition(
                offer, {"INVENTORY_ITEM_CREATED"}, "OFFER_CREATED",
                event_type="REMOTE_OFFER_REUSED", offer_id=matches[0].offer_id,
                details={"offerId": matches[0].offer_id},
            )
            return PendingOfferResult(offer, inventory_written, False, True)
        offer_payload = dry_run.offer_payload
        try:
            offer_id = client.create_offer(offer_payload, marketplace_id)
        except EbayInventoryRequestError as exc:
            fallback_id = str(dry_run.fallback_return_policy_id or "").strip()
            current_id = str(
                offer_payload.get("listingPolicies", {}).get("returnPolicyId") or ""
            )
            if "21920443" not in exc.error_ids or not fallback_id or fallback_id == current_id:
                raise
            offer_payload = {
                **offer_payload,
                "listingPolicies": {
                    **offer_payload.get("listingPolicies", {}),
                    "returnPolicyId": fallback_id,
                },
            }
            offer = repository.upgrade_offer_payload(
                offer,
                offer_payload,
                event_type="SELLER_PAID_RETURN_POLICY_FALLBACK_APPLIED",
                details={
                    "ebayErrorId": "21920443",
                    "defaultReturnPolicyId": current_id,
                    "fallbackReturnPolicyId": fallback_id,
                },
            )
            offer_id = client.create_offer(offer_payload, marketplace_id)
        offer = repository.transition(
            offer, {"INVENTORY_ITEM_CREATED"}, "OFFER_CREATED",
            event_type="OFFER_CREATED", offer_id=offer_id, details={"offerId": offer_id},
        )
        return PendingOfferResult(offer, inventory_written, True, False)
    except (EbayApiError, ListingContractError) as exc:
        reconciliation_state = getattr(exc, "reconciliation_state", None)
        if reconciliation_state:
            repository.record_event(
                listing_draft_id,
                "INVENTORY_ITEM_RECONCILIATION_FAILED",
                {"sku": dry_run.sku, "state": reconciliation_state},
            )
        repository.record_error(listing_draft_id, str(exc))
        raise


def publish_pending_offer(offer_id: str, client, repository: PendingOfferRepository) -> StoredPendingOffer:
    """Publish a zero-stock Offer and return its PENDING_REVIEW state.

    A network/API failure leaves status PUBLISHING to prevent an unsafe automatic retry.
    """

    offer = _offer(repository, offer_id)
    if _stored_offer_quantity(offer) != 0:
        raise ListingContractError("pending-review publication requires quantity 0")
    return publish_unpublished_offer(offer_id, client, repository)


def publish_unpublished_offer(
    offer_id: str, client, repository: PendingOfferRepository
) -> StoredPendingOffer:
    """Publish the audited Offer as pending review or immediately live by quantity."""

    offer = _offer(repository, offer_id)
    quantity = _stored_offer_quantity(offer)
    if offer.status == "PENDING_REVIEW":
        return offer
    if offer.status == "PUBLISHED_LIVE":
        return offer
    if offer.status == "PUBLISHING":
        listing_id = offer.listing_id or _remote_listing_id(client, offer)
        if not listing_id:
            try:
                listing_id = client.publish_offer(offer_id, offer.marketplace_id)
            except (EbayApiError, ListingContractError) as exc:
                listing_id = _remote_listing_id(client, offer)
                if not listing_id:
                    repository.record_error(offer.listing_draft_id, str(exc))
                    raise
        return _complete_unpublished_publish(offer, listing_id, quantity, repository)
    offer = repository.transition(
        offer, {"OFFER_CREATED"}, "PUBLISHING", event_type="PUBLISH_STARTED",
        details={"offerId": offer_id, "availableQuantity": quantity},
    )
    try:
        listing_id = client.publish_offer(offer_id, offer.marketplace_id)
    except (EbayApiError, ListingContractError) as exc:
        listing_id = _remote_listing_id(client, offer)
        if not listing_id:
            repository.record_error(offer.listing_draft_id, str(exc))
            raise
    return _complete_unpublished_publish(offer, listing_id, quantity, repository)


def _complete_unpublished_publish(offer, listing_id: str, quantity: int, repository):
    target_status = "PENDING_REVIEW" if quantity == 0 else "PUBLISHED_LIVE"
    event_type = "PUBLISHED_OUT_OF_STOCK" if quantity == 0 else "PUBLISHED_LIVE"
    return repository.transition(
        offer, {"PUBLISHING"}, target_status, event_type=event_type,
        listing_id=listing_id, timestamp_field="publishedAt",
        live_quantity=quantity if quantity > 0 else None,
        details={"offerId": offer.offer_id, "listingId": listing_id, "availableQuantity": quantity},
    )


def _remote_listing_id(client, offer) -> str | None:
    offer_id = str(offer.offer_id or "").strip()
    if not offer_id:
        return None
    try:
        matches = client.get_offers(offer.sku, offer.marketplace_id)
    except Exception:
        return None
    for candidate in matches:
        if str(candidate.offer_id) != offer_id:
            continue
        listing_id = str(getattr(candidate, "listing_id", None) or "").strip()
        if listing_id:
            return listing_id
    return None


def activate_offer(offer_id: str, quantity: int, client,
                   repository: PendingOfferRepository) -> StoredPendingOffer:
    """Replace the complete Offer with availableQuantity > 0 and mark it live."""

    if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity <= 0:
        raise ListingContractError("activation quantity must be a positive integer")
    offer = _offer(repository, offer_id)
    if offer.status == "PUBLISHED_LIVE" and offer.live_quantity == quantity:
        return offer
    offer = repository.transition(
        offer, {"PENDING_REVIEW"}, "ACTIVATING", event_type="ACTIVATION_STARTED",
        details={"offerId": offer_id, "quantity": quantity},
    )
    payload = dict(offer.offer_payload)
    payload["availableQuantity"] = quantity
    try:
        # updateOffer is replace-style: reuse the complete audited Offer payload.
        client.update_offer(offer_id, payload, offer.marketplace_id)
    except (EbayApiError, ListingContractError) as exc:
        repository.record_error(offer.listing_draft_id, str(exc))
        raise
    return repository.transition(
        offer, {"ACTIVATING"}, "PUBLISHED_LIVE", event_type="ACTIVATED",
        live_quantity=quantity, timestamp_field="activatedAt",
        details={"offerId": offer_id, "listingId": offer.listing_id, "quantity": quantity},
    )


def reject_offer(offer_id: str, client, repository: PendingOfferRepository) -> StoredPendingOffer:
    """Delete an unpublished Offer or withdraw a published one, preserving audit state."""

    offer = _offer(repository, offer_id)
    if offer.status == "REJECTED":
        return offer
    action = "delete" if offer.status == "OFFER_CREATED" else "withdraw"
    offer = repository.transition(
        offer, {"OFFER_CREATED", "PENDING_REVIEW", "PUBLISHED_LIVE"}, "REJECTING",
        event_type="REJECTION_STARTED", details={"offerId": offer_id, "action": action},
    )
    try:
        if action == "delete":
            client.delete_offer(offer_id, offer.marketplace_id)
        else:
            client.withdraw_offer(offer_id, offer.marketplace_id)
    except (EbayApiError, ListingContractError) as exc:
        repository.record_error(offer.listing_draft_id, str(exc))
        raise
    return repository.transition(
        offer, {"REJECTING"}, "REJECTED", event_type="REJECTED",
        timestamp_field="rejectedAt", details={"offerId": offer_id, "action": action},
    )


def seller_hub_url(marketplace_id: str) -> str:
    domain = {"EBAY_FR": "www.ebay.fr", "EBAY_GB": "www.ebay.co.uk", "EBAY_DE": "www.ebay.de"}.get(
        marketplace_id, "www.ebay.com"
    )
    return f"https://{domain}/sh/lst/active"


def public_listing_url(marketplace_id: str, listing_id: str) -> str:
    domain = {"EBAY_FR": "www.ebay.fr", "EBAY_GB": "www.ebay.co.uk", "EBAY_DE": "www.ebay.de"}.get(
        marketplace_id, "www.ebay.com"
    )
    return f"https://{domain}/itm/{listing_id}"


def revise_listing_url(marketplace_id: str, listing_id: str) -> str:
    domain = {"EBAY_FR": "www.ebay.fr", "EBAY_GB": "www.ebay.co.uk", "EBAY_DE": "www.ebay.de"}.get(
        marketplace_id, "www.ebay.com"
    )
    return f"https://{domain}/sl/list?itemId={listing_id}&mode=ReviseItem"


def _offer(repository: PendingOfferRepository, offer_id: str) -> StoredPendingOffer:
    normalized = offer_id.strip()
    if not normalized:
        raise ListingContractError("offer_id must not be empty")
    offer = repository.get_by_offer(normalized)
    if offer is None:
        raise ListingContractError(f"pending offer does not exist: {normalized}")
    return offer


def _require_zero_quantity(dry_run: PublicationDryRun) -> None:
    if _publication_quantity(dry_run) != 0:
        raise ListingContractError(
            "pending review requires quantity 0 in both Inventory Item and Offer payloads"
        )


def _publication_quantity(dry_run: PublicationDryRun) -> int:
    inventory_quantity = (
        dry_run.inventory_item_payload.get("availability", {})
        .get("shipToLocationAvailability", {})
        .get("quantity")
    )
    offer_quantity = dry_run.offer_payload.get("availableQuantity")
    if (
        isinstance(inventory_quantity, bool)
        or not isinstance(inventory_quantity, int)
        or inventory_quantity < 0
        or inventory_quantity != offer_quantity
    ):
        raise ListingContractError(
            "Inventory Item and Offer quantities must be the same non-negative integer"
        )
    return inventory_quantity


def _stored_offer_quantity(offer: StoredPendingOffer) -> int:
    quantity = offer.offer_payload.get("availableQuantity")
    if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity < 0:
        raise ListingContractError("stored Offer quantity is invalid")
    return quantity
