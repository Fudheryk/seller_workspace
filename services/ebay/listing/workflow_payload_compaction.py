from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from projects.seller_workspace.core.database import DATABASE, connect_database


COMPACT_PROOF_VERSION = 1
REJECTED_LLM_RETENTION_SECONDS = 31 * 24 * 60 * 60
MAX_COMPACT_JSON_BYTES = 2048
_COMPACT_KEY = "_compacted"
_SOURCE_OPERATIONAL_KEYS = (
    "source_price",
    "source_currency",
    "availability",
    "http_status",
    "html_sha256",
    "html_bytes",
    "cleaned_html_sha256",
    "cleaned_html_bytes",
    "removed_elements",
    "removed_attributes",
)


def workflow_payload_compaction_enabled() -> bool:
    """Keep production writes opt-in until the read-only dry-run is approved."""

    return os.getenv("EBAY_WORKFLOW_PAYLOAD_COMPACTION_ENABLED", "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


@dataclass(frozen=True)
class TableCompactionStats:
    table: str
    rows: int
    bytes_before: int
    bytes_after: int

    @property
    def bytes_saved(self) -> int:
        return max(0, self.bytes_before - self.bytes_after)


def is_compacted_payload(value: object) -> bool:
    """Return whether a decoded object or JSON text is a versioned compact proof."""

    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (TypeError, json.JSONDecodeError):
            return False
    if not isinstance(value, dict):
        return False
    marker = value.get(_COMPACT_KEY)
    return (
        isinstance(marker, dict)
        and marker.get("version") == COMPACT_PROOF_VERSION
        and isinstance(marker.get("sha256"), str)
        and len(marker["sha256"]) == 64
    )


def compact_proof_json(
    original_json: str,
    *,
    reason: str,
    compacted_at: int,
    operational: dict[str, Any] | None = None,
) -> str:
    """Build a deterministic proof from the exact original JSON text."""

    if is_compacted_payload(original_json):
        return original_json
    proof: dict[str, Any] = {
        _COMPACT_KEY: {
            "compactedAt": int(compacted_at),
            "reason": str(reason),
            "sha256": hashlib.sha256(original_json.encode("utf-8")).hexdigest(),
            "version": COMPACT_PROOF_VERSION,
        }
    }
    if operational:
        proof.update(operational)
    encoded = _encode(proof)
    if len(encoded.encode("utf-8")) > MAX_COMPACT_JSON_BYTES:
        raise ValueError("compact workflow proof exceeds the 2048-byte limit")
    return encoded


def source_capture_compact_json(original_json: str, *, compacted_at: int) -> str:
    """Keep only operational source fields plus a hash of the exact raw capture."""

    if is_compacted_payload(original_json):
        return original_json
    decoded = json.loads(original_json)
    if not isinstance(decoded, dict):
        raise ValueError("source capture payload must be a JSON object")
    operational = {
        key: decoded[key]
        for key in _SOURCE_OPERATIONAL_KEYS
        if key in decoded and decoded[key] is not None
    }
    try:
        return compact_proof_json(
            original_json,
            reason="workflow_completed",
            compacted_at=compacted_at,
            operational=operational,
        )
    except ValueError:
        availability = operational.get("availability")
        if availability is None:
            raise
        availability_json = _encode(availability)
        operational["availability"] = {
            "sha256": hashlib.sha256(availability_json.encode("utf-8")).hexdigest(),
            "valueOmitted": True,
        }
        return compact_proof_json(
            original_json,
            reason="workflow_completed",
            compacted_at=compacted_at,
            operational=operational,
        )


def safely_completed_listing_draft_ids(conn: sqlite3.Connection) -> tuple[int, ...]:
    """Return drafts whose publication, product link and Inventory route all agree."""

    required = {
        "ebayAssistedPublicationWorkflows",
        "ebayListingDrafts",
        "ebayPendingReviewOffers",
        "listings",
        "ebayConfirmedListingAssociations",
        "ebayListingRoutes",
    }
    if not required <= _table_names(conn):
        return ()
    rows = conn.execute(
        """
        SELECT DISTINCT workflow.listingDraftId
        FROM ebayAssistedPublicationWorkflows AS workflow
        JOIN ebayListingDrafts AS draft
          ON draft.id=workflow.listingDraftId
        JOIN ebayPendingReviewOffers AS pending
          ON pending.listingDraftId=workflow.listingDraftId
         AND pending.status='PUBLISHED_LIVE'
         AND CAST(pending.listingId AS TEXT)=CAST(workflow.listingId AS TEXT)
         AND pending.offerId=workflow.offerId
        JOIN listings AS listing
          ON listing.shopId=draft.shopId
         AND CAST(listing.ebayId AS TEXT)=CAST(workflow.listingId AS TEXT)
         AND listing.productId=workflow.productId
        JOIN ebayConfirmedListingAssociations AS association
          ON association.shopId=draft.shopId
         AND CAST(association.ebayId AS TEXT)=CAST(workflow.listingId AS TEXT)
         AND association.productId=workflow.productId
        JOIN ebayListingRoutes AS route
          ON route.shopId=draft.shopId
         AND CAST(route.ebayId AS TEXT)=CAST(workflow.listingId AS TEXT)
         AND route.apiModel='inventory'
         AND route.ebayAccountId=pending.ebayAccountId
         AND route.marketplaceId=pending.marketplaceId
         AND route.offerId=pending.offerId
         AND route.sku=pending.sku
        WHERE workflow.status='COMPLETED'
          AND workflow.listingId IS NOT NULL AND TRIM(CAST(workflow.listingId AS TEXT))<>''
          AND workflow.offerId IS NOT NULL AND TRIM(workflow.offerId)<>''
          AND workflow.productId IS NOT NULL
        ORDER BY workflow.listingDraftId
        """
    ).fetchall()
    return tuple(int(row[0]) for row in rows)


def compact_workflow_payloads(
    *,
    database: str | Path = DATABASE,
    now: int | None = None,
    listing_draft_ids: Iterable[int] | None = None,
) -> tuple[TableCompactionStats, ...]:
    """Compact eligible payloads atomically; never alters canonical/current snapshots."""

    compacted_at = int(time.time()) if now is None else int(now)
    with connect_database(database) as conn:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("BEGIN IMMEDIATE")
        safe_ids = safely_completed_listing_draft_ids(conn)
        if listing_draft_ids is not None:
            requested = {int(value) for value in listing_draft_ids}
            safe_ids = tuple(value for value in safe_ids if value in requested)
        stats = _compact_in_connection(conn, safe_ids, compacted_at, apply=True)
        if conn.execute("PRAGMA foreign_key_check").fetchall():
            raise sqlite3.IntegrityError("workflow compaction produced foreign-key violations")
    return stats


def dry_run_workflow_payload_compaction(
    database: str | Path,
    *,
    now: int | None = None,
) -> tuple[TableCompactionStats, ...]:
    """Estimate exact logical savings using a read-only SQLite connection."""

    compacted_at = int(time.time()) if now is None else int(now)
    path = Path(database).resolve()
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        conn.execute("PRAGMA query_only=ON")
        safe_ids = safely_completed_listing_draft_ids(conn)
        return _compact_in_connection(conn, safe_ids, compacted_at, apply=False)
    finally:
        conn.close()


def compact_completed_title_only_payloads(
    *,
    database: str | Path = DATABASE,
) -> tuple[TableCompactionStats, ...]:
    """Reduce completed title-only snapshots to their actual operational scope.

    Title-only regeneration changes no description, aspect or image on eBay.
    Keeping those live fields in both the draft and review event therefore only
    duplicates remote state.  The compact snapshot remains human-readable and
    retains its title, category, marketplace, source and primary image.
    """

    with connect_database(database) as conn:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("BEGIN IMMEDIATE")
        draft_rows = conn.execute(
            """
            SELECT draft.id, draft.proposedSnapshotJson, draft.currentSnapshotJson
            FROM ebayListingDrafts AS draft
            JOIN ebayAssistedPublicationWorkflows AS workflow
              ON workflow.listingDraftId=draft.id
            WHERE workflow.status='COMPLETED'
              AND json_valid(workflow.feeEstimateJson)
              AND json_extract(
                    workflow.feeEstimateJson,
                    '$.regenerationOptions.optimizeTitle'
                  )=1
              AND COALESCE(json_extract(
                    workflow.feeEstimateJson,
                    '$.regenerationOptions.reevaluateCategory'
                  ), 0)=0
              AND COALESCE(json_extract(
                    workflow.feeEstimateJson,
                    '$.regenerationOptions.refreshSupplier'
                  ), 0)=0
            ORDER BY draft.id
            """
        ).fetchall()
        draft_ids = tuple(int(row[0]) for row in draft_rows)
        draft_stats = _compact_title_snapshot_rows(
            conn,
            "ebayListingDrafts",
            draft_rows,
            ("proposedSnapshotJson", "currentSnapshotJson"),
        )
        placeholders = ",".join("?" for _ in draft_ids)
        review_rows = _rows_for_ids(
            conn,
            "SELECT id, proposedSnapshotJson, finalSnapshotJson "
            f"FROM ebayDraftReviewEvents WHERE listingDraftId IN ({placeholders})",
            draft_ids,
        )
        review_stats = _compact_title_snapshot_rows(
            conn,
            "ebayDraftReviewEvents",
            review_rows,
            ("proposedSnapshotJson", "finalSnapshotJson"),
        )
        if conn.execute("PRAGMA foreign_key_check").fetchall():
            raise sqlite3.IntegrityError(
                "title-only workflow compaction produced foreign-key violations"
            )
    return draft_stats, review_stats


def _compact_title_snapshot_rows(
    conn: sqlite3.Connection,
    table: str,
    rows: Iterable[sqlite3.Row | tuple],
    columns: tuple[str, ...],
) -> TableCompactionStats:
    changed = 0
    bytes_before = 0
    bytes_after = 0
    for row in rows:
        row_id = int(row[0])
        originals = list(row[1:])
        replacements: list[str | None] = []
        row_changed = False
        for original in originals:
            if original is None:
                replacements.append(None)
                continue
            original_text = str(original)
            replacement = _title_only_snapshot_json(original_text)
            replacements.append(replacement)
            bytes_before += len(original_text.encode("utf-8"))
            bytes_after += len(replacement.encode("utf-8"))
            row_changed = row_changed or replacement != original_text
        if not row_changed:
            continue
        assignments = ", ".join(f"{column}=?" for column in columns)
        conn.execute(
            f"UPDATE {table} SET {assignments} WHERE id=?",
            (*replacements, row_id),
        )
        changed += 1
    return TableCompactionStats(table, changed, bytes_before, bytes_after)


def _title_only_snapshot_json(original_json: str) -> str:
    try:
        decoded = json.loads(original_json)
    except (TypeError, json.JSONDecodeError):
        return original_json
    if not isinstance(decoded, dict):
        return original_json
    proposal = decoded.get("proposal")
    category = decoded.get("category")
    if not isinstance(proposal, dict) or not isinstance(category, dict):
        return original_json
    title = str(proposal.get("title") or "").strip()
    if not title:
        return original_json
    images = [
        str(value).strip()
        for value in proposal.get("images") or ()
        if str(value).strip().startswith("https://")
    ][:1]
    primary_image = str(proposal.get("primary_image") or "").strip()
    if not images and primary_image.startswith("https://"):
        images = [primary_image]
    compact = {
        "marketplace_id": decoded.get("marketplace_id"),
        "source_id": decoded.get("source_id"),
        "status": decoded.get("status", "NEEDS_REVIEW"),
        "description_template": decoded.get("description_template", "none"),
        "category": category,
        "proposal": {
            "title": title,
            "description": "",
            "aspects": [],
            "images": images,
            "primary_image": images[0] if images else "",
        },
    }
    return _encode(compact)


def _compact_in_connection(
    conn: sqlite3.Connection,
    safe_ids: tuple[int, ...],
    compacted_at: int,
    *,
    apply: bool,
) -> tuple[TableCompactionStats, ...]:
    results: list[TableCompactionStats] = []
    safe_placeholders = ",".join("?" for _ in safe_ids)

    pending_rows = _rows_for_ids(
        conn,
        "SELECT listingDraftId, inventoryPayloadJson, offerPayloadJson "
        f"FROM ebayPendingReviewOffers WHERE listingDraftId IN ({safe_placeholders})",
        safe_ids,
    )
    results.append(
        _compact_rows(
            conn,
            "ebayPendingReviewOffers",
            pending_rows,
            ("inventoryPayloadJson", "offerPayloadJson"),
            compacted_at,
            apply=apply,
        )
    )

    listing_rows = _rows_for_ids(
        conn,
        "SELECT id, proposedSnapshotJson "
        f"FROM ebayListingDrafts WHERE id IN ({safe_placeholders})",
        safe_ids,
    )
    results.append(
        _compact_rows(
            conn,
            "ebayListingDrafts",
            listing_rows,
            ("proposedSnapshotJson",),
            compacted_at,
            apply=apply,
        )
    )

    review_rows = _rows_for_ids(
        conn,
        "SELECT id, proposedSnapshotJson, finalSnapshotJson FROM ebayDraftReviewEvents "
        f"WHERE listingDraftId IN ({safe_placeholders})",
        safe_ids,
    )
    results.append(
        _compact_rows(
            conn,
            "ebayDraftReviewEvents",
            review_rows,
            ("proposedSnapshotJson", "finalSnapshotJson"),
            compacted_at,
            apply=apply,
        )
    )

    llm_rows = _rows_for_ids(
        conn,
        "SELECT id, responseJson FROM ebayLlmRuns "
        f"WHERE step='FIELDS' AND listingDraftId IN ({safe_placeholders})",
        safe_ids,
    )
    rejected_cutoff = compacted_at - REJECTED_LLM_RETENTION_SECONDS
    rejected_rows = conn.execute(
        "SELECT id, responseJson FROM ebayLlmRuns "
        "WHERE status='REJECTED' AND created < ?",
        (rejected_cutoff,),
    ).fetchall()
    llm_by_id = {int(row[0]): row for row in (*llm_rows, *rejected_rows)}
    results.append(
        _compact_rows(
            conn,
            "ebayLlmRuns",
            tuple(llm_by_id.values()),
            ("responseJson",),
            compacted_at,
            apply=apply,
            reason_by_id={int(row[0]): "llm_rejected_retention_31d" for row in rejected_rows},
        )
    )

    source_rows = _source_capture_rows(conn, safe_ids)
    results.append(_compact_source_rows(conn, source_rows, compacted_at, apply=apply))
    results.append(TableCompactionStats("ebayProductDrafts", 0, 0, 0))
    return tuple(results)


def _compact_rows(
    conn: sqlite3.Connection,
    table: str,
    rows: Iterable[sqlite3.Row | tuple],
    columns: tuple[str, ...],
    compacted_at: int,
    *,
    apply: bool,
    reason_by_id: dict[int, str] | None = None,
) -> TableCompactionStats:
    changed = 0
    before = 0
    after = 0
    for row in rows:
        row_id = int(row[0])
        originals = list(row[1:])
        replacements: list[str | None] = []
        row_changed = False
        reason = (reason_by_id or {}).get(row_id, "workflow_completed")
        for original in originals:
            if original is None or is_compacted_payload(original):
                replacements.append(original)
                continue
            original_text = str(original)
            replacement = compact_proof_json(
                original_text, reason=reason, compacted_at=compacted_at
            )
            before += len(original_text.encode("utf-8"))
            after += len(replacement.encode("utf-8"))
            replacements.append(replacement)
            row_changed = True
        if not row_changed:
            continue
        changed += 1
        if apply:
            assignments = ", ".join(f"{column}=?" for column in columns)
            conn.execute(
                f"UPDATE {table} SET {assignments} WHERE "
                f"{'listingDraftId' if table == 'ebayPendingReviewOffers' else 'id'}=?",
                (*replacements, row_id),
            )
    return TableCompactionStats(table, changed, before, after)


def _source_capture_rows(
    conn: sqlite3.Connection, safe_ids: tuple[int, ...]
) -> tuple[tuple, ...]:
    if not safe_ids:
        return ()
    placeholders = ",".join("?" for _ in safe_ids)
    params = (*safe_ids, *safe_ids)
    return tuple(
        conn.execute(
            """
            SELECT DISTINCT capture.id, capture.rawPayloadJson
            FROM ebaySourceCaptures AS capture
            JOIN ebayProductDrafts AS product ON product.sourceCaptureId=capture.id
            JOIN ebayListingDraftSources AS link ON link.productDraftId=product.id
            WHERE link.listingDraftId IN ("""
            + placeholders
            + """
            ) AND NOT EXISTS (
                SELECT 1
                FROM ebayProductDrafts AS otherProduct
                LEFT JOIN ebayListingDraftSources AS otherLink
                  ON otherLink.productDraftId=otherProduct.id
                WHERE otherProduct.sourceCaptureId=capture.id
                  AND (otherLink.listingDraftId IS NULL
                       OR otherLink.listingDraftId NOT IN ("""
            + placeholders
            + ")))",
            params,
        ).fetchall()
    )


def _compact_source_rows(
    conn: sqlite3.Connection,
    rows: Iterable[tuple],
    compacted_at: int,
    *,
    apply: bool,
) -> TableCompactionStats:
    changed = 0
    before = 0
    after = 0
    for capture_id, original in rows:
        if is_compacted_payload(original):
            continue
        original_text = str(original)
        replacement = source_capture_compact_json(original_text, compacted_at=compacted_at)
        changed += 1
        before += len(original_text.encode("utf-8"))
        after += len(replacement.encode("utf-8"))
        if apply:
            conn.execute(
                "UPDATE ebaySourceCaptures SET rawPayloadJson=? WHERE id=?",
                (replacement, int(capture_id)),
            )
    return TableCompactionStats("ebaySourceCaptures", changed, before, after)


def _rows_for_ids(
    conn: sqlite3.Connection, sql: str, ids: tuple[int, ...]
) -> tuple[tuple, ...]:
    if not ids:
        return ()
    return tuple(conn.execute(sql, ids).fetchall())


def _table_names(conn: sqlite3.Connection) -> set[str]:
    return {
        str(row[0])
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }


def _encode(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
