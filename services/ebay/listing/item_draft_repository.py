from __future__ import annotations
from projects.seller_workspace.core.database import connect_database

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from projects.seller_workspace.core.database import DATABASE, sqlite3
from projects.seller_workspace.services.ebay.listing.item_draft import ItemDraftPreparation
from projects.seller_workspace.services.ebay.listing.item_draft_client import CreatedItemDraft
from projects.seller_workspace.services.ebay.listing.models import ListingContractError


@dataclass(frozen=True)
class StoredItemDraftSubmission:
    listing_draft_id: int
    ebay_account_id: int
    marketplace_id: str
    item_draft_id: str | None
    sell_flow_url: str | None
    sell_flow_native_uri: str | None
    status: str
    payload: dict[str, Any]
    source_price: str
    source_currency: str
    default_margin: str
    selling_price: str
    selling_currency: str
    last_error: str | None
    created: int
    updated: int


class ItemDraftSubmissionRepository:
    def __init__(self, database: str | Path = DATABASE):
        self.database = database

    def prepare(
        self,
        listing_draft_id: int,
        ebay_account_id: int,
        marketplace_id: str,
        preparation: ItemDraftPreparation,
    ) -> StoredItemDraftSubmission:
        encoded = json.dumps(preparation.payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        payload_hash = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
        values = (
            listing_draft_id,
            ebay_account_id,
            marketplace_id,
            encoded,
            payload_hash,
            format(preparation.source_price, "f"),
            preparation.source_currency,
            format(preparation.default_margin, "f"),
            format(preparation.selling_price, "f"),
            preparation.selling_currency,
        )
        try:
            with connect_database(self.database) as conn:
                conn.execute(
                    """
                    INSERT INTO ebaySellerItemDrafts (
                        listingDraftId, ebayAccountId, marketplaceId, payloadJson, payloadHash,
                        sourcePrice, sourceCurrency, defaultMargin, sellingPrice, sellingCurrency
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(listingDraftId) DO NOTHING
                    """,
                    values,
                )
                row = conn.execute(
                    """
                    SELECT ebayAccountId, marketplaceId, payloadHash, sourcePrice, sourceCurrency,
                           defaultMargin, sellingPrice, sellingCurrency
                    FROM ebaySellerItemDrafts WHERE listingDraftId = ?
                    """,
                    (listing_draft_id,),
                ).fetchone()
        except sqlite3.OperationalError as exc:
            if "no such table" in str(exc).lower():
                raise ListingContractError(
                    "eBay item draft schema is missing; run projects/seller_workspace/scripts/maintenance/init_ebay_listing_schema.py"
                ) from exc
            raise
        expected = values[1:3] + (payload_hash,) + values[5:]
        if row is None or tuple(row) != expected:
            raise ListingContractError(
                "this internal draft already has a different createItemDraft payload; "
                "create and validate a new internal draft to preserve the audit trail"
            )
        stored = self.get(listing_draft_id)
        if stored is None:
            raise ListingContractError("unable to reload createItemDraft submission")
        return stored

    def mark_created(self, listing_draft_id: int, created: CreatedItemDraft) -> StoredItemDraftSubmission:
        with connect_database(self.database) as conn:
            cursor = conn.execute(
                """
                UPDATE ebaySellerItemDrafts
                SET itemDraftId = ?, sellFlowUrl = ?, sellFlowNativeUri = ?,
                    status = 'CREATED', lastError = NULL, updated = strftime('%s', 'now')
                WHERE listingDraftId = ? AND status = 'PREPARED'
                """,
                (
                    created.item_draft_id,
                    created.sell_flow_url,
                    created.sell_flow_native_uri,
                    listing_draft_id,
                ),
            )
            if cursor.rowcount != 1:
                raise ListingContractError("createItemDraft submission is not in PREPARED state")
        stored = self.get(listing_draft_id)
        if stored is None:
            raise ListingContractError("unable to reload created eBay item draft")
        return stored

    def record_error(self, listing_draft_id: int, message: str) -> None:
        with connect_database(self.database) as conn:
            conn.execute(
                """
                UPDATE ebaySellerItemDrafts
                SET lastError = ?, updated = strftime('%s', 'now')
                WHERE listingDraftId = ?
                """,
                (message[:1000], listing_draft_id),
            )

    def get(self, listing_draft_id: int) -> StoredItemDraftSubmission | None:
        try:
            with connect_database(self.database) as conn:
                row = conn.execute(
                    """
                    SELECT listingDraftId, ebayAccountId, marketplaceId, itemDraftId,
                           sellFlowUrl, sellFlowNativeUri, status, payloadJson,
                           sourcePrice, sourceCurrency, defaultMargin, sellingPrice,
                           sellingCurrency, lastError, created, updated
                    FROM ebaySellerItemDrafts WHERE listingDraftId = ?
                    """,
                    (listing_draft_id,),
                ).fetchone()
        except sqlite3.OperationalError as exc:
            if "no such table" in str(exc).lower():
                raise ListingContractError(
                    "eBay item draft schema is missing; run projects/seller_workspace/scripts/maintenance/init_ebay_listing_schema.py"
                ) from exc
            raise
        if not row:
            return None
        return StoredItemDraftSubmission(
            listing_draft_id=int(row[0]),
            ebay_account_id=int(row[1]),
            marketplace_id=str(row[2]),
            item_draft_id=str(row[3]) if row[3] is not None else None,
            sell_flow_url=str(row[4]) if row[4] is not None else None,
            sell_flow_native_uri=str(row[5]) if row[5] is not None else None,
            status=str(row[6]),
            payload=json.loads(row[7]),
            source_price=str(row[8]),
            source_currency=str(row[9]),
            default_margin=str(row[10]),
            selling_price=str(row[11]),
            selling_currency=str(row[12]),
            last_error=str(row[13]) if row[13] is not None else None,
            created=int(row[14]),
            updated=int(row[15]),
        )
