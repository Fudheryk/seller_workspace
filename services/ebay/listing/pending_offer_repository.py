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
class StoredPendingOffer:
    listing_draft_id: int
    ebay_account_id: int
    marketplace_id: str
    sku: str
    offer_id: str | None
    listing_id: str | None
    status: str
    inventory_payload: dict[str, Any]
    offer_payload: dict[str, Any]
    live_quantity: int | None
    last_error: str | None
    created: int
    updated: int


class PendingOfferRepository:
    def __init__(self, database: str | Path = DATABASE):
        self.database = database

    def prepare(self, listing_draft_id: int, ebay_account_id: int, marketplace_id: str,
                dry_run: PublicationDryRun, *, source_media_fingerprint: str | None = None
                ) -> StoredPendingOffer:
        inventory_json = _encode(dry_run.inventory_item_payload)
        offer_json = _encode(dry_run.offer_payload)
        expected = (ebay_account_id, marketplace_id, dry_run.sku,
                    _hash(inventory_json), _hash(offer_json))
        try:
            with connect_database(self.database) as conn:
                conn.execute(
                    """
                    INSERT INTO ebayPendingReviewOffers (
                        listingDraftId, ebayAccountId, marketplaceId, sku,
                        inventoryPayloadJson, offerPayloadJson,
                        inventoryPayloadHash, offerPayloadHash
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(listingDraftId) DO NOTHING
                    """,
                    (listing_draft_id, *expected[:3], inventory_json, offer_json, *expected[3:]),
                )
                row = conn.execute(
                    """SELECT ebayAccountId, marketplaceId, sku,
                              inventoryPayloadHash, offerPayloadHash
                       FROM ebayPendingReviewOffers WHERE listingDraftId = ?""",
                    (listing_draft_id,),
                ).fetchone()
                if row is not None and tuple(row) == expected:
                    details = (
                        {"sourceMediaFingerprint": source_media_fingerprint}
                        if source_media_fingerprint else {}
                    )
                    self._event(
                        conn, listing_draft_id, "PREPARED", None, "PREPARED", details, once=True
                    )
        except sqlite3.OperationalError as exc:
            if "no such table" in str(exc).lower():
                raise ListingContractError(
                    "pending-offer schema is missing; run projects/seller_workspace/scripts/maintenance/init_ebay_listing_schema.py"
                ) from exc
            raise
        if row is None or tuple(row) != expected:
            raise ListingContractError(
                "this internal draft already has a different pending-offer payload; "
                "create and validate a new internal draft"
            )
        return self._required_by_draft(listing_draft_id)

    def get_by_draft(self, listing_draft_id: int) -> StoredPendingOffer | None:
        return self._get("listingDraftId", listing_draft_id)

    def get_by_offer(self, offer_id: str) -> StoredPendingOffer | None:
        return self._get("offerId", offer_id)

    def transition(self, offer: StoredPendingOffer, expected_statuses: set[str], new_status: str,
                   *, event_type: str, offer_id: str | None = None,
                   listing_id: str | None = None, live_quantity: int | None = None,
                   timestamp_field: str | None = None, details: dict | None = None) -> StoredPendingOffer:
        if offer.status not in expected_statuses:
            raise ListingContractError(
                f"offer {offer.offer_id or offer.sku} is {offer.status}; expected "
                f"{', '.join(sorted(expected_statuses))}"
            )
        timestamp_sql = f", {timestamp_field} = strftime('%s', 'now')" if timestamp_field else ""
        with connect_database(self.database) as conn:
            cursor = conn.execute(
                f"""UPDATE ebayPendingReviewOffers
                    SET status = ?, offerId = COALESCE(?, offerId),
                        listingId = COALESCE(?, listingId),
                        liveQuantity = COALESCE(?, liveQuantity), lastError = NULL,
                        updated = strftime('%s', 'now') {timestamp_sql}
                    WHERE listingDraftId = ? AND status = ?""",
                (new_status, offer_id, listing_id, live_quantity,
                 offer.listing_draft_id, offer.status),
            )
            if cursor.rowcount != 1:
                raise ListingContractError("pending offer changed concurrently; reload its status")
            self._event(conn, offer.listing_draft_id, event_type, offer.status,
                        new_status, details or {})
        return self._required_by_draft(offer.listing_draft_id)

    def record_error(self, listing_draft_id: int, message: str) -> None:
        with connect_database(self.database) as conn:
            row = conn.execute(
                "SELECT status FROM ebayPendingReviewOffers WHERE listingDraftId = ?",
                (listing_draft_id,),
            ).fetchone()
            if row is None:
                return
            conn.execute(
                """UPDATE ebayPendingReviewOffers SET lastError = ?,
                          updated = strftime('%s', 'now') WHERE listingDraftId = ?""",
                (message[:2000], listing_draft_id),
            )
            self._event(conn, listing_draft_id, "ERROR", str(row[0]), str(row[0]),
                        {"message": message[:2000]})

    def record_event(self, listing_draft_id: int, event_type: str, details: dict) -> None:
        """Append a diagnostic event without changing the workflow state."""

        with connect_database(self.database) as conn:
            row = conn.execute(
                "SELECT status FROM ebayPendingReviewOffers WHERE listingDraftId = ?",
                (listing_draft_id,),
            ).fetchone()
            if row is None:
                return
            self._event(
                conn, listing_draft_id, event_type, str(row[0]), str(row[0]), details
            )

    def upgrade_inventory_payload(
        self, offer: StoredPendingOffer, inventory_payload: dict[str, Any], *, details: dict
    ) -> StoredPendingOffer:
        """Persist an audited deterministic payload normalization without changing state."""

        encoded = _encode(inventory_payload)
        with connect_database(self.database) as conn:
            cursor = conn.execute(
                """UPDATE ebayPendingReviewOffers
                   SET inventoryPayloadJson = ?, inventoryPayloadHash = ?,
                       lastError = NULL, updated = strftime('%s', 'now')
                   WHERE listingDraftId = ? AND status = ?
                     AND inventoryPayloadHash = ?""",
                (
                    encoded,
                    _hash(encoded),
                    offer.listing_draft_id,
                    offer.status,
                    _hash(_encode(offer.inventory_payload)),
                ),
            )
            if cursor.rowcount != 1:
                raise ListingContractError(
                    "pending offer changed concurrently; reload its status"
                )
            self._event(
                conn,
                offer.listing_draft_id,
                "PRODUCT_IDENTIFIER_FALLBACK_APPLIED",
                offer.status,
                offer.status,
                details,
            )
        return self._required_by_draft(offer.listing_draft_id)

    def upgrade_offer_payload(
        self, offer: StoredPendingOffer, offer_payload: dict[str, Any], *,
        event_type: str, details: dict,
    ) -> StoredPendingOffer:
        """Persist an audited offer-only fallback before an Offer exists remotely."""

        if offer.status != "INVENTORY_ITEM_CREATED":
            raise ListingContractError(
                "offer payload can only change before the remote Offer is created"
            )
        encoded = _encode(offer_payload)
        with connect_database(self.database) as conn:
            cursor = conn.execute(
                """UPDATE ebayPendingReviewOffers
                   SET offerPayloadJson = ?, offerPayloadHash = ?, lastError = NULL,
                       updated = strftime('%s', 'now')
                   WHERE listingDraftId = ? AND status = ?""",
                (encoded, _hash(encoded), offer.listing_draft_id, offer.status),
            )
            if cursor.rowcount != 1:
                raise ListingContractError(
                    "pending offer changed concurrently; reload its status"
                )
            self._event(
                conn, offer.listing_draft_id, event_type, offer.status, offer.status, details
            )
        return self._required_by_draft(offer.listing_draft_id)

    def upgrade_payloads(
        self,
        offer: StoredPendingOffer,
        inventory_payload: dict[str, Any],
        offer_payload: dict[str, Any],
        *,
        event_type: str,
        details: dict,
    ) -> StoredPendingOffer:
        """Replace audited payloads before any durable eBay write has succeeded."""

        if offer.status != "PREPARED":
            raise ListingContractError(
                "publication payloads can only be rebuilt before the Inventory Item exists"
            )
        inventory_json = _encode(inventory_payload)
        offer_json = _encode(offer_payload)
        with connect_database(self.database) as conn:
            cursor = conn.execute(
                """UPDATE ebayPendingReviewOffers
                   SET inventoryPayloadJson = ?, inventoryPayloadHash = ?,
                       offerPayloadJson = ?, offerPayloadHash = ?,
                       lastError = NULL, updated = strftime('%s', 'now')
                   WHERE listingDraftId = ? AND status = ?""",
                (
                    inventory_json,
                    _hash(inventory_json),
                    offer_json,
                    _hash(offer_json),
                    offer.listing_draft_id,
                    offer.status,
                ),
            )
            if cursor.rowcount != 1:
                raise ListingContractError(
                    "pending offer changed concurrently; reload its status"
                )
            self._event(
                conn,
                offer.listing_draft_id,
                event_type,
                offer.status,
                offer.status,
                details,
            )
        return self._required_by_draft(offer.listing_draft_id)

    def events(self, listing_draft_id: int) -> list[dict[str, Any]]:
        with connect_database(self.database) as conn:
            rows = conn.execute(
                """SELECT eventType, fromStatus, toStatus, detailsJson, created
                   FROM ebayPendingOfferEvents WHERE listingDraftId = ? ORDER BY id""",
                (listing_draft_id,),
            ).fetchall()
        return [{"event_type": row[0], "from_status": row[1], "to_status": row[2],
                 "details": json.loads(row[3]), "created": int(row[4])} for row in rows]

    def source_media_fingerprint(self, listing_draft_id: int) -> str | None:
        for event in reversed(self.events(listing_draft_id)):
            value = str(event["details"].get("sourceMediaFingerprint") or "").strip()
            if value:
                return value
        return None

    def record_source_media_fingerprint(
        self, listing_draft_id: int, fingerprint: str, *, event_type: str
    ) -> None:
        existing = self.source_media_fingerprint(listing_draft_id)
        if existing:
            if existing != fingerprint:
                raise ListingContractError("pending offer source media fingerprint changed")
            return
        self.record_event(
            listing_draft_id,
            event_type,
            {"sourceMediaFingerprint": fingerprint},
        )

    def draft_unchanged_since_preparation(self, listing_draft_id: int) -> bool:
        """Prove legacy source media predates the durable pending offer."""

        with connect_database(self.database) as conn:
            row = conn.execute(
                """SELECT draft.updated, pending.created
                   FROM ebayListingDrafts draft
                   JOIN ebayPendingReviewOffers pending
                     ON pending.listingDraftId=draft.id
                   WHERE draft.id=?""",
                (int(listing_draft_id),),
            ).fetchone()
        # Second-resolution timestamps cannot establish ordering when equal.
        return bool(row and int(row[0]) < int(row[1]))

    def _required_by_draft(self, listing_draft_id: int) -> StoredPendingOffer:
        stored = self.get_by_draft(listing_draft_id)
        if stored is None:
            raise ListingContractError(f"pending offer does not exist: {listing_draft_id}")
        return stored

    def _get(self, field: str, value: object) -> StoredPendingOffer | None:
        with connect_database(self.database) as conn:
            row = conn.execute(
                f"""SELECT listingDraftId, ebayAccountId, marketplaceId, sku,
                           offerId, listingId, status, inventoryPayloadJson,
                           offerPayloadJson, liveQuantity, lastError, created, updated
                    FROM ebayPendingReviewOffers WHERE {field} = ?""", (value,)
            ).fetchone()
        return _from_row(row) if row else None

    @staticmethod
    def _event(conn, draft_id: int, event_type: str, from_status: str | None,
               to_status: str, details: dict, *, once: bool = False) -> None:
        if once and conn.execute(
            "SELECT 1 FROM ebayPendingOfferEvents WHERE listingDraftId = ? AND eventType = ?",
            (draft_id, event_type),
        ).fetchone():
            return
        conn.execute(
            """INSERT INTO ebayPendingOfferEvents
               (listingDraftId, eventType, fromStatus, toStatus, detailsJson)
               VALUES (?, ?, ?, ?, ?)""",
            (draft_id, event_type, from_status, to_status, _encode(details)),
        )


def _encode(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def _hash(encoded: str) -> str:
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _from_row(row) -> StoredPendingOffer:
    return StoredPendingOffer(int(row[0]), int(row[1]), str(row[2]), str(row[3]),
                              str(row[4]) if row[4] is not None else None,
                              str(row[5]) if row[5] is not None else None, str(row[6]),
                              json.loads(row[7]), json.loads(row[8]),
                              int(row[9]) if row[9] is not None else None,
                              str(row[10]) if row[10] is not None else None,
                              int(row[11]), int(row[12]))
