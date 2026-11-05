from __future__ import annotations
from projects.seller_workspace.core.database import connect_database

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from projects.seller_workspace.core.database import DATABASE, sqlite3
from projects.seller_workspace.services.ebay.listing.models import ListingContractError


@dataclass(frozen=True)
class AssistedPublicationWorkflow:
    listing_draft_id: int
    status: str
    fee_estimate: dict[str, Any] | None
    offer_id: str | None
    listing_id: str | None
    product_id: int | None
    last_error: str | None
    created: int
    updated: int


class AssistedPublicationRepository:
    """Persist progress so the extension can poll a long eBay operation safely."""

    def __init__(self, database: str | Path = DATABASE):
        self.database = database

    def set_status(
        self,
        listing_draft_id: int,
        status: str,
        *,
        fee_estimate: dict[str, Any] | None = None,
        offer_id: str | None = None,
        listing_id: str | None = None,
        product_id: int | None = None,
        last_error: str | None = None,
    ) -> AssistedPublicationWorkflow:
        try:
            with connect_database(self.database) as conn:
                conn.execute(
                    """
                    INSERT INTO ebayAssistedPublicationWorkflows (
                        listingDraftId, status, feeEstimateJson, offerId,
                        listingId, productId, lastError
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(listingDraftId) DO UPDATE SET
                        status = excluded.status,
                        feeEstimateJson = COALESCE(excluded.feeEstimateJson, feeEstimateJson),
                        offerId = COALESCE(excluded.offerId, offerId),
                        listingId = COALESCE(excluded.listingId, listingId),
                        productId = COALESCE(excluded.productId, productId),
                        lastError = excluded.lastError,
                        updated = strftime('%s', 'now')
                    """,
                    (
                        listing_draft_id,
                        status,
                        _encode(fee_estimate) if fee_estimate is not None else None,
                        offer_id,
                        listing_id,
                        product_id,
                        last_error[:2000] if last_error else None,
                    ),
                )
        except sqlite3.OperationalError as exc:
            if "no such table" in str(exc).lower():
                raise ListingContractError(
                    "assisted publication schema is missing; run "
                    "projects/seller_workspace/scripts/maintenance/init_ebay_listing_schema.py"
                ) from exc
            raise
        workflow = self.get(listing_draft_id)
        if workflow is None:
            raise ListingContractError("unable to reload assisted publication workflow")
        return workflow

    def get(self, listing_draft_id: int) -> AssistedPublicationWorkflow | None:
        try:
            with connect_database(self.database) as conn:
                row = conn.execute(
                    """
                    SELECT listingDraftId, status, feeEstimateJson, offerId,
                           listingId, productId, lastError, created, updated
                    FROM ebayAssistedPublicationWorkflows
                    WHERE listingDraftId = ?
                    """,
                    (listing_draft_id,),
                ).fetchone()
        except sqlite3.OperationalError as exc:
            if "no such table" in str(exc).lower():
                raise ListingContractError(
                    "assisted publication schema is missing; run "
                    "projects/seller_workspace/scripts/maintenance/init_ebay_listing_schema.py"
                ) from exc
            raise
        if row is None:
            return None
        return AssistedPublicationWorkflow(
            listing_draft_id=int(row[0]),
            status=str(row[1]),
            fee_estimate=json.loads(row[2]) if row[2] else None,
            offer_id=str(row[3]) if row[3] else None,
            listing_id=str(row[4]) if row[4] else None,
            product_id=int(row[5]) if row[5] is not None else None,
            last_error=str(row[6]) if row[6] else None,
            created=int(row[7]),
            updated=int(row[8]),
        )


def workflow_to_dict(workflow: AssistedPublicationWorkflow) -> dict[str, Any]:
    return {
        "draftId": workflow.listing_draft_id,
        "status": workflow.status,
        "feeEstimate": workflow.fee_estimate,
        "offerId": workflow.offer_id,
        "listingId": workflow.listing_id,
        "productId": workflow.product_id,
        "lastError": workflow.last_error,
        "updated": workflow.updated,
    }


def _encode(value: dict[str, Any]) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
