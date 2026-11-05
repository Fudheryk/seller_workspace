from __future__ import annotations
from projects.seller_workspace.core.database import connect_database

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from projects.seller_workspace.core.database import DATABASE, sqlite3
from projects.seller_workspace.services.ebay.listing.models import ListingContractError
from projects.seller_workspace.services.ebay.listing.publisher import PublicationDryRun


@dataclass(frozen=True)
class StoredEbayDraftSubmission:
    listing_draft_id: int
    ebay_account_id: int
    marketplace_id: str
    sku: str
    offer_id: str | None
    status: str
    inventory_payload: dict[str, Any]
    offer_payload: dict[str, Any]
    last_error: str | None
    created: int
    updated: int


class EbayDraftSubmissionRepository:
    """Persist enough state to safely resume an unpublished Offer creation."""

    def __init__(self, database: str | Path = DATABASE):
        self.database = database

    def prepare(
        self,
        listing_draft_id: int,
        ebay_account_id: int,
        marketplace_id: str,
        dry_run: PublicationDryRun,
    ) -> StoredEbayDraftSubmission:
        inventory_json = _encode(dry_run.inventory_item_payload)
        offer_json = _encode(dry_run.offer_payload)
        inventory_hash = _hash(inventory_json)
        offer_hash = _hash(offer_json)
        try:
            with connect_database(self.database) as conn:
                conn.execute(
                    """
                    INSERT INTO ebayListingDraftSubmissions (
                        listingDraftId, ebayAccountId, marketplaceId, sku,
                        inventoryPayloadJson, offerPayloadJson,
                        inventoryPayloadHash, offerPayloadHash
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(listingDraftId) DO NOTHING
                    """,
                    (
                        listing_draft_id,
                        ebay_account_id,
                        marketplace_id,
                        dry_run.sku,
                        inventory_json,
                        offer_json,
                        inventory_hash,
                        offer_hash,
                    ),
                )
                row = conn.execute(
                    """
                    SELECT ebayAccountId, marketplaceId, sku,
                           inventoryPayloadHash, offerPayloadHash
                    FROM ebayListingDraftSubmissions WHERE listingDraftId = ?
                    """,
                    (listing_draft_id,),
                ).fetchone()
        except sqlite3.OperationalError as exc:
            if "no such table" in str(exc).lower():
                raise ListingContractError(
                    "eBay draft submission schema is missing; run "
                    "projects/seller_workspace/scripts/maintenance/init_ebay_listing_schema.py"
                ) from exc
            raise
        expected = (ebay_account_id, marketplace_id, dry_run.sku, inventory_hash, offer_hash)
        if row is None or tuple(row) != expected:
            raise ListingContractError(
                "this internal draft already has a different eBay submission payload; "
                "create a new reviewed draft instead of replacing its audit trail"
            )
        stored = self.get(listing_draft_id)
        if stored is None:
            raise ListingContractError("unable to reload eBay draft submission")
        return stored

    def mark_inventory_created(self, listing_draft_id: int) -> StoredEbayDraftSubmission:
        return self._update(listing_draft_id, "INVENTORY_ITEM_CREATED", offer_id=None)

    def mark_offer_created(self, listing_draft_id: int, offer_id: str) -> StoredEbayDraftSubmission:
        if not offer_id.strip():
            raise ListingContractError("eBay offer ID must not be empty")
        return self._update(listing_draft_id, "OFFER_CREATED", offer_id=offer_id.strip())

    def record_error(self, listing_draft_id: int, message: str) -> None:
        with connect_database(self.database) as conn:
            conn.execute(
                """
                UPDATE ebayListingDraftSubmissions
                SET lastError = ?, updated = strftime('%s', 'now')
                WHERE listingDraftId = ?
                """,
                (message[:1000], listing_draft_id),
            )

    def get(self, listing_draft_id: int) -> StoredEbayDraftSubmission | None:
        with connect_database(self.database) as conn:
            row = conn.execute(
                """
                SELECT listingDraftId, ebayAccountId, marketplaceId, sku,
                       offerId, status, inventoryPayloadJson, offerPayloadJson,
                       lastError, created, updated
                FROM ebayListingDraftSubmissions WHERE listingDraftId = ?
                """,
                (listing_draft_id,),
            ).fetchone()
        return _from_row(row) if row else None

    def _update(
        self,
        listing_draft_id: int,
        status: str,
        *,
        offer_id: str | None,
    ) -> StoredEbayDraftSubmission:
        with connect_database(self.database) as conn:
            cursor = conn.execute(
                """
                UPDATE ebayListingDraftSubmissions
                SET status = ?, offerId = COALESCE(?, offerId), lastError = NULL,
                    updated = strftime('%s', 'now')
                WHERE listingDraftId = ?
                """,
                (status, offer_id, listing_draft_id),
            )
            if cursor.rowcount != 1:
                raise ListingContractError(f"eBay draft submission does not exist: {listing_draft_id}")
        stored = self.get(listing_draft_id)
        if stored is None:
            raise ListingContractError("unable to reload eBay draft submission")
        return stored


def _encode(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def _hash(encoded: str) -> str:
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _from_row(row) -> StoredEbayDraftSubmission:
    return StoredEbayDraftSubmission(
        listing_draft_id=int(row[0]),
        ebay_account_id=int(row[1]),
        marketplace_id=str(row[2]),
        sku=str(row[3]),
        offer_id=str(row[4]) if row[4] is not None else None,
        status=str(row[5]),
        inventory_payload=json.loads(row[6]),
        offer_payload=json.loads(row[7]),
        last_error=str(row[8]) if row[8] is not None else None,
        created=int(row[9]),
        updated=int(row[10]),
    )
