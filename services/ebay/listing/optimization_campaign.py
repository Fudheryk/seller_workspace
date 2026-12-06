from __future__ import annotations

import hashlib
import json
import re
import time
import unicodedata
import uuid
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Mapping

from projects.seller_workspace.core.database import DATABASE, connect_database
from projects.seller_workspace.services.ebay.listing_audit_export import html_to_audit_text
from projects.seller_workspace.services.ebay.listing.optimization_validation import (
    ALLOWED_OPTIMIZATION_CHANGE_FIELDS,
    canonicalize_optimization_changes,
    validate_optimization_changes,
)
from projects.seller_workspace.services.ebay.taxonomy.repository import TaxonomyRepository


CAMPAIGN_SCHEMA = """
CREATE TABLE IF NOT EXISTS ebayListingOptimizationDocuments (
    contentHash TEXT PRIMARY KEY,
    payloadZlib BLOB NOT NULL,
    rawBytes INTEGER NOT NULL,
    compressedBytes INTEGER NOT NULL,
    created INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS ebayListingOptimizationSourceState (
    shopId INTEGER NOT NULL,
    ebayId TEXT NOT NULL,
    marketplaceId TEXT NOT NULL,
    categoryId TEXT NOT NULL,
    sku TEXT NOT NULL DEFAULT '',
    contentHash TEXT NOT NULL,
    syncedAt INTEGER NOT NULL,
    PRIMARY KEY (shopId, ebayId),
    FOREIGN KEY (contentHash) REFERENCES ebayListingOptimizationDocuments(contentHash)
);
CREATE INDEX IF NOT EXISTS idx_ebayListingOptimizationSource_category
    ON ebayListingOptimizationSourceState(shopId, marketplaceId, categoryId);

CREATE TABLE IF NOT EXISTS ebayListingOptimizationCampaigns (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    shopId INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued'
        CHECK(status IN ('queued','running','review','applying','completed','cancelled')),
    modelName TEXT NOT NULL,
    promptVersion TEXT NOT NULL,
    categoryBatchSize INTEGER NOT NULL DEFAULT 10,
    listingBatchSize INTEGER NOT NULL DEFAULT 10,
    sourceSyncedAt INTEGER NOT NULL,
    totalCategories INTEGER NOT NULL DEFAULT 0,
    totalListings INTEGER NOT NULL DEFAULT 0,
    created INTEGER NOT NULL,
    updated INTEGER NOT NULL,
    completedAt INTEGER
);

CREATE TABLE IF NOT EXISTS ebayListingOptimizationBatches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    campaignId INTEGER NOT NULL,
    macroOrdinal INTEGER NOT NULL,
    categoryOrdinal INTEGER NOT NULL,
    chunkOrdinal INTEGER NOT NULL,
    marketplaceId TEXT NOT NULL,
    categoryId TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued'
        CHECK(status IN ('queued','leased','reviewed','failed')),
    attemptCount INTEGER NOT NULL DEFAULT 0,
    leaseOwner TEXT,
    leaseExpiresAt INTEGER,
    lastError TEXT,
    reviewedAt INTEGER,
    created INTEGER NOT NULL,
    updated INTEGER NOT NULL,
    FOREIGN KEY (campaignId) REFERENCES ebayListingOptimizationCampaigns(id),
    UNIQUE(campaignId, marketplaceId, categoryId, chunkOrdinal)
);
CREATE INDEX IF NOT EXISTS idx_ebayListingOptimizationBatches_claim
    ON ebayListingOptimizationBatches(campaignId, status, leaseExpiresAt,
                                      macroOrdinal, categoryOrdinal, chunkOrdinal);

CREATE TABLE IF NOT EXISTS ebayListingOptimizationItems (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    campaignId INTEGER NOT NULL,
    batchId INTEGER NOT NULL,
    shopId INTEGER NOT NULL,
    ebayId TEXT NOT NULL,
    marketplaceId TEXT NOT NULL,
    sourceCategoryId TEXT NOT NULL,
    sourceHash TEXT NOT NULL,
    proposalJson TEXT,
    validationJson TEXT,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK(status IN ('pending','proposed','unchanged','approved','applying','rejected','applied','failed')),
    modelName TEXT,
    promptVersion TEXT,
    reviewedAt INTEGER,
    approvedAt INTEGER,
    appliedAt INTEGER,
    applyLeaseOwner TEXT,
    applyLeaseExpiresAt INTEGER,
    lastError TEXT,
    created INTEGER NOT NULL,
    updated INTEGER NOT NULL,
    FOREIGN KEY (campaignId) REFERENCES ebayListingOptimizationCampaigns(id),
    FOREIGN KEY (batchId) REFERENCES ebayListingOptimizationBatches(id),
    FOREIGN KEY (sourceHash) REFERENCES ebayListingOptimizationDocuments(contentHash),
    UNIQUE(campaignId, ebayId)
);
CREATE INDEX IF NOT EXISTS idx_ebayListingOptimizationItems_status
    ON ebayListingOptimizationItems(campaignId, status, id);

CREATE TABLE IF NOT EXISTS ebayListingOptimizationAuditDocuments (
    contentHash TEXT PRIMARY KEY,
    contentType TEXT NOT NULL,
    payloadZlib BLOB NOT NULL,
    rawBytes INTEGER NOT NULL,
    compressedBytes INTEGER NOT NULL,
    created INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS ebayListingOptimizationInteractions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    campaignId INTEGER NOT NULL,
    batchId INTEGER NOT NULL,
    shopId INTEGER NOT NULL,
    workerId TEXT NOT NULL,
    leaseOwner TEXT NOT NULL,
    phase TEXT NOT NULL CHECK(phase IN ('category_title','aspects')),
    status TEXT NOT NULL DEFAULT 'running'
        CHECK(status IN ('running','succeeded','error')),
    promptHash TEXT NOT NULL,
    responseHash TEXT,
    startedAtMs INTEGER NOT NULL,
    completedAtMs INTEGER,
    durationMs INTEGER,
    retryCount INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    created INTEGER NOT NULL,
    updated INTEGER NOT NULL,
    FOREIGN KEY (campaignId) REFERENCES ebayListingOptimizationCampaigns(id),
    FOREIGN KEY (batchId) REFERENCES ebayListingOptimizationBatches(id),
    FOREIGN KEY (promptHash) REFERENCES ebayListingOptimizationAuditDocuments(contentHash),
    FOREIGN KEY (responseHash) REFERENCES ebayListingOptimizationAuditDocuments(contentHash)
);
CREATE INDEX IF NOT EXISTS idx_ebayListingOptimizationInteractions_campaign
    ON ebayListingOptimizationInteractions(campaignId, batchId, phase, id);
"""


class OptimizationCampaignError(ValueError):
    pass


@dataclass(frozen=True)
class SourceListing:
    ebay_id: str
    marketplace_id: str
    category_id: str
    title: str
    description_html: str
    aspects: Mapping[str, object]
    sku: str = ""
    category_name: str = ""

    def payload(self) -> dict:
        return {
            "ebayId": self.ebay_id,
            "marketplaceId": self.marketplace_id,
            "sku": self.sku,
            "title": self.title,
            "categoryId": self.category_id,
            "categoryName": self.category_name,
            "descriptionHtml": self.description_html,
            "aspects": dict(self.aspects),
        }


def initialize_optimization_campaign_schema(database: str | Path = DATABASE) -> None:
    with connect_database(database) as conn:
        conn.executescript(CAMPAIGN_SCHEMA)
        _ensure_column(conn, "ebayListingOptimizationCampaigns", "mode", "TEXT NOT NULL DEFAULT 'full'")
        _ensure_column(
            conn, "ebayListingOptimizationCampaigns", "selectionStatsJson",
            "TEXT NOT NULL DEFAULT '{}'",
        )
        _ensure_column(
            conn, "ebayListingOptimizationCampaigns", "staleAfterDays",
            "INTEGER NOT NULL DEFAULT 183",
        )
        _ensure_column(
            conn, "ebayListingOptimizationCampaigns", "staleLimit",
            "INTEGER NOT NULL DEFAULT 100",
        )
        _ensure_column(
            conn, "ebayListingOptimizationItems", "selectionReason",
            "TEXT NOT NULL DEFAULT 'FULL'",
        )
        _ensure_column(
            conn, "ebayListingOptimizationItems", "changedScopesJson",
            "TEXT NOT NULL DEFAULT '[\"all\"]'",
        )
        _ensure_column(
            conn, "ebayListingOptimizationItems", "analysisKind",
            "TEXT NOT NULL DEFAULT 'FULL_ANALYSIS'",
        )
        _ensure_column(conn, "ebayListingOptimizationItems", "previousItemId", "INTEGER")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_ebayListingOptimizationItems_shop_ebay "
            "ON ebayListingOptimizationItems(shopId,ebayId,id DESC)"
        )


def _ensure_column(conn, table: str, column: str, definition: str) -> None:
    columns = {str(row[1]) for row in conn.execute(f"PRAGMA table_info({table})")}
    if column not in columns:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def _store_audit_document(conn, content_type: str, payload: str, created: int) -> str:
    raw = str(payload).encode("utf-8")
    content_hash = hashlib.sha256(
        f"{content_type}\0".encode("utf-8") + raw
    ).hexdigest()
    compressed = zlib.compress(raw, level=6)
    conn.execute(
        """
        INSERT OR IGNORE INTO ebayListingOptimizationAuditDocuments
            (contentHash,contentType,payloadZlib,rawBytes,compressedBytes,created)
        VALUES (?,?,?,?,?,?)
        """,
        (content_hash, content_type, compressed, len(raw), len(compressed), created),
    )
    return content_hash


def begin_analysis_interaction(
    campaign_id: int,
    batch_id: int,
    lease_owner: str,
    worker_id: str,
    phase: str,
    prompt: str,
    *,
    started_at_ms: int | None = None,
    database: str | Path = DATABASE,
) -> int:
    """Durably record the exact prompt before ChatGPT is opened."""

    normalized_phase = str(phase or "").strip()
    if normalized_phase not in {"category_title", "aspects"}:
        raise OptimizationCampaignError("invalid interaction phase")
    if not str(worker_id).strip() or not str(prompt).strip():
        raise OptimizationCampaignError("worker_id and prompt are required")
    timestamp_ms = int(time.time() * 1000) if started_at_ms is None else int(started_at_ms)
    timestamp = timestamp_ms // 1000
    initialize_optimization_campaign_schema(database)
    with connect_database(database) as conn:
        conn.execute("BEGIN IMMEDIATE")
        batch = conn.execute(
            """
            SELECT campaign.shopId
            FROM ebayListingOptimizationBatches batch
            JOIN ebayListingOptimizationCampaigns campaign ON campaign.id=batch.campaignId
            WHERE batch.id=? AND batch.campaignId=? AND batch.status='leased'
              AND batch.leaseOwner=?
            """,
            (batch_id, campaign_id, lease_owner),
        ).fetchone()
        if not batch:
            raise OptimizationCampaignError("batch lease is missing or no longer owned")
        prompt_hash = _store_audit_document(conn, "prompt", prompt, timestamp)
        cursor = conn.execute(
            """
            INSERT INTO ebayListingOptimizationInteractions
                (campaignId,batchId,shopId,workerId,leaseOwner,phase,status,promptHash,
                 startedAtMs,created,updated)
            VALUES (?,?,?,?,?,?,'running',?,?,?,?)
            """,
            (
                campaign_id, batch_id, int(batch[0]), str(worker_id).strip(), lease_owner,
                normalized_phase, prompt_hash, timestamp_ms, timestamp, timestamp,
            ),
        )
        return int(cursor.lastrowid)


def complete_analysis_interaction(
    campaign_id: int,
    interaction_id: int,
    *,
    effective_prompt: str | None = None,
    response_raw: str = "",
    response_json: Mapping | None = None,
    invalid_attempts: Iterable[Mapping] = (),
    error: str | None = None,
    completed_at_ms: int | None = None,
    database: str | Path = DATABASE,
) -> None:
    """Complete one audit row, including malformed intermediate responses."""

    timestamp_ms = int(time.time() * 1000) if completed_at_ms is None else int(completed_at_ms)
    timestamp = timestamp_ms // 1000
    attempts = [dict(value) for value in invalid_attempts if isinstance(value, Mapping)]
    response_document = json.dumps(
        {
            "raw": str(response_raw or ""),
            "parsed": dict(response_json) if isinstance(response_json, Mapping) else None,
            "invalidAttempts": attempts,
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    initialize_optimization_campaign_schema(database)
    with connect_database(database) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT startedAtMs,status,promptHash FROM ebayListingOptimizationInteractions "
            "WHERE id=? AND campaignId=?",
            (interaction_id, campaign_id),
        ).fetchone()
        if not row or str(row[1]) != "running":
            raise OptimizationCampaignError("interaction is missing or already completed")
        prompt_hash = (
            _store_audit_document(conn, "prompt", effective_prompt, timestamp)
            if effective_prompt is not None and str(effective_prompt).strip()
            else None
        )
        response_hash = _store_audit_document(conn, "response", response_document, timestamp)
        conn.execute(
            """
            UPDATE ebayListingOptimizationInteractions
            SET status=?,promptHash=COALESCE(?,promptHash),responseHash=?,completedAtMs=?,
                durationMs=?,retryCount=?,error=?,updated=?
            WHERE id=? AND campaignId=?
            """,
            (
                "error" if error else "succeeded", prompt_hash, response_hash, timestamp_ms,
                max(0, timestamp_ms - int(row[0])), len(attempts),
                str(error)[:2000] if error else None, timestamp, interaction_id, campaign_id,
            ),
        )
        if prompt_hash and prompt_hash != str(row[2]):
            conn.execute(
                """
                DELETE FROM ebayListingOptimizationAuditDocuments
                WHERE contentHash=? AND NOT EXISTS (
                    SELECT 1 FROM ebayListingOptimizationInteractions
                    WHERE promptHash=? OR responseHash=?
                )
                """,
                (str(row[2]), str(row[2]), str(row[2])),
            )


def list_analysis_interactions(
    campaign_id: int,
    *,
    limit: int = 100,
    offset: int = 0,
    database: str | Path = DATABASE,
) -> dict:
    """Return exact prompts and responses for qualitative model review."""

    if not 1 <= int(limit) <= 500 or int(offset) < 0:
        raise OptimizationCampaignError("invalid interaction pagination")
    initialize_optimization_campaign_schema(database)
    with connect_database(database) as conn:
        total = int(conn.execute(
            "SELECT COUNT(*) FROM ebayListingOptimizationInteractions WHERE campaignId=?",
            (campaign_id,),
        ).fetchone()[0])
        rows = conn.execute(
            """
            SELECT interaction.id,interaction.batchId,interaction.workerId,interaction.phase,
                   interaction.status,interaction.startedAtMs,interaction.completedAtMs,
                   interaction.durationMs,interaction.retryCount,interaction.error,
                   prompt.payloadZlib,response.payloadZlib
            FROM ebayListingOptimizationInteractions interaction
            JOIN ebayListingOptimizationAuditDocuments prompt
              ON prompt.contentHash=interaction.promptHash
            LEFT JOIN ebayListingOptimizationAuditDocuments response
              ON response.contentHash=interaction.responseHash
            WHERE interaction.campaignId=?
            ORDER BY interaction.id LIMIT ? OFFSET ?
            """,
            (campaign_id, int(limit), int(offset)),
        ).fetchall()
    items = []
    for row in rows:
        response = (
            json.loads(zlib.decompress(row[11]).decode("utf-8"))
            if row[11] is not None else None
        )
        items.append({
            "id": int(row[0]), "batchId": int(row[1]), "workerId": str(row[2]),
            "phase": str(row[3]), "status": str(row[4]), "startedAtMs": int(row[5]),
            "completedAtMs": int(row[6]) if row[6] is not None else None,
            "durationMs": int(row[7]) if row[7] is not None else None,
            "retryCount": int(row[8]), "error": str(row[9] or ""),
            "prompt": zlib.decompress(row[10]).decode("utf-8"),
            "response": response,
        })
    return {"total": total, "limit": int(limit), "offset": int(offset), "items": items}


def prune_analysis_interactions(
    *,
    retention_days: int = 183,
    now: int | None = None,
    database: str | Path = DATABASE,
) -> dict:
    """Keep raw LLM audit data for roughly six months, then remove orphan documents."""

    if retention_days < 30:
        raise OptimizationCampaignError("audit retention must be at least 30 days")
    timestamp = int(time.time()) if now is None else int(now)
    cutoff_ms = (timestamp - retention_days * 86400) * 1000
    initialize_optimization_campaign_schema(database)
    with connect_database(database) as conn:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.execute(
            "DELETE FROM ebayListingOptimizationInteractions WHERE startedAtMs<?",
            (cutoff_ms,),
        )
        deleted_interactions = int(cursor.rowcount)
        cursor = conn.execute(
            """
            DELETE FROM ebayListingOptimizationAuditDocuments
            WHERE contentHash NOT IN (
                SELECT promptHash FROM ebayListingOptimizationInteractions
                UNION SELECT responseHash FROM ebayListingOptimizationInteractions
                WHERE responseHash IS NOT NULL
            )
            """
        )
        deleted_documents = int(cursor.rowcount)
    return {
        "retentionDays": retention_days,
        "deletedInteractions": deleted_interactions,
        "deletedDocuments": deleted_documents,
    }


def synchronize_source_listings(
    shop_id: int,
    listings: Iterable[SourceListing],
    *,
    synced_at: int | None = None,
    database: str | Path = DATABASE,
) -> dict:
    """Store the current live eBay source with compressed content deduplication."""

    if shop_id <= 0:
        raise OptimizationCampaignError("shop_id must be positive")
    values = list(listings)
    timestamp = int(time.time()) if synced_at is None else int(synced_at)
    normalized: list[tuple[SourceListing, str, bytes, int]] = []
    seen: set[str] = set()
    for listing in values:
        ebay_id = str(listing.ebay_id).strip()
        marketplace_id = str(listing.marketplace_id).strip()
        category_id = str(listing.category_id).strip()
        if not ebay_id or not marketplace_id or not category_id:
            raise OptimizationCampaignError("ebay_id, marketplace_id and category_id are required")
        if ebay_id in seen:
            raise OptimizationCampaignError(f"duplicate ebay_id: {ebay_id}")
        seen.add(ebay_id)
        raw = json.dumps(
            listing.payload(), ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
        content_hash = hashlib.sha256(raw).hexdigest()
        normalized.append((listing, content_hash, zlib.compress(raw, level=6), len(raw)))
    initialize_optimization_campaign_schema(database)
    inserted_documents = 0
    with connect_database(database) as conn:
        conn.execute("BEGIN IMMEDIATE")
        # The supplied set is authoritative for the shop. Removing the small
        # index rows first prevents ended/deleted listings from leaking into a
        # later campaign; compressed documents remain deduplicated for audit.
        conn.execute(
            "DELETE FROM ebayListingOptimizationSourceState WHERE shopId=?",
            (shop_id,),
        )
        for listing, content_hash, compressed, raw_size in normalized:
            cursor = conn.execute(
                """
                INSERT OR IGNORE INTO ebayListingOptimizationDocuments
                    (contentHash,payloadZlib,rawBytes,compressedBytes,created)
                VALUES (?,?,?,?,?)
                """,
                (content_hash, compressed, raw_size, len(compressed), timestamp),
            )
            inserted_documents += int(cursor.rowcount > 0)
            conn.execute(
                """
                INSERT INTO ebayListingOptimizationSourceState
                    (shopId,ebayId,marketplaceId,categoryId,sku,contentHash,syncedAt)
                VALUES (?,?,?,?,?,?,?)
                ON CONFLICT(shopId,ebayId) DO UPDATE SET
                    marketplaceId=excluded.marketplaceId,
                    categoryId=excluded.categoryId,
                    sku=excluded.sku,
                    contentHash=excluded.contentHash,
                    syncedAt=excluded.syncedAt
                """,
                (shop_id, listing.ebay_id, listing.marketplace_id, listing.category_id,
                 listing.sku, content_hash, timestamp),
            )
    return {
        "shopId": shop_id,
        "syncedAt": timestamp,
        "listingCount": len(normalized),
        "newDocuments": inserted_documents,
        "reusedDocuments": len(normalized) - inserted_documents,
    }


_SELECTION_PRIORITY = {
    "NEW": 0, "CHANGED": 1, "RETRYABLE": 2,
    "STALE": 3, "BASELINE": 4, "FULL": 4,
}


def _normalized_fingerprint_text(value: object, *, folded: bool = False) -> str:
    text = unicodedata.normalize("NFKC", str(value or "")).replace("\xa0", " ")
    text = re.sub(r"\s+", " ", text).strip()
    return text.casefold() if folded else text


def _fingerprint(value: object) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def analysis_fingerprints(source: Mapping) -> dict[str, str]:
    """Return scope hashes; visual-only HTML and aspect ordering do not create drift."""

    raw_aspects = source.get("aspects") if isinstance(source.get("aspects"), Mapping) else {}
    normalized_aspects = {
        _normalized_fingerprint_text(name, folded=True): sorted(
            _normalized_fingerprint_text(item)
            for item in (values if isinstance(values, (list, tuple)) else [values])
            if _normalized_fingerprint_text(item)
        )
        for name, values in raw_aspects.items()
        if _normalized_fingerprint_text(name)
    }
    evidence = html_to_audit_text(source.get("descriptionHtml"))
    return {
        "title": _fingerprint(_normalized_fingerprint_text(source.get("title"))),
        "category": _fingerprint(str(source.get("categoryId") or "").strip()),
        "aspects": _fingerprint(normalized_aspects),
        "evidence": _fingerprint(_normalized_fingerprint_text(evidence, folded=True)),
    }


def _expected_terminal_source(source: Mapping, status: str, proposal_json: object) -> dict:
    expected = dict(source)
    if str(status) != "applied":
        return expected
    try:
        changes = json.loads(str(proposal_json or "{}"))
    except (TypeError, ValueError, json.JSONDecodeError):
        return expected
    if not isinstance(changes, Mapping):
        return expected
    if "title" in changes:
        expected["title"] = changes["title"]
    if "categoryId" in changes:
        expected["categoryId"] = changes["categoryId"]
    if isinstance(changes.get("aspects"), Mapping):
        aspects = dict(expected.get("aspects") or {})
        aspects.update(changes["aspects"])
        expected["aspects"] = aspects
    return expected


def plan_optimization_campaign(
    shop_id: int,
    *,
    mode: str = "incremental",
    prompt_version: str = "listing-optimization-v10-incremental-scope",
    stale_after_days: int = 183,
    stale_limit: int = 100,
    now: int | None = None,
    database: str | Path = DATABASE,
) -> dict:
    """Select a reproducible campaign scope without creating a campaign or calling eBay."""

    normalized_mode = str(mode or "").strip().casefold()
    if normalized_mode not in {"incremental", "full"}:
        raise OptimizationCampaignError("mode must be incremental or full")
    if not 1 <= int(stale_after_days) <= 3650:
        raise OptimizationCampaignError("stale_after_days must be between 1 and 3650")
    if not 1 <= int(stale_limit) <= 10000:
        raise OptimizationCampaignError("stale_limit must be between 1 and 10000")
    timestamp = int(time.time()) if now is None else int(now)
    stale_before = timestamp - int(stale_after_days) * 86400
    initialize_optimization_campaign_schema(database)
    with connect_database(database) as conn:
        source_rows = conn.execute(
            """
            SELECT source.ebayId,source.marketplaceId,source.categoryId,source.contentHash,
                   source.syncedAt,doc.payloadZlib
            FROM ebayListingOptimizationSourceState source
            JOIN ebayListingOptimizationDocuments doc ON doc.contentHash=source.contentHash
            WHERE source.shopId=? ORDER BY source.marketplaceId,source.categoryId,source.ebayId
            """,
            (shop_id,),
        ).fetchall()
        history_rows = conn.execute(
            """
            SELECT item.id,item.ebayId,item.sourceHash,item.status,item.reviewedAt,item.appliedAt,
                   item.updated,item.promptVersion,item.validationJson,item.proposalJson,doc.payloadZlib
            FROM ebayListingOptimizationItems item
            JOIN ebayListingOptimizationDocuments doc ON doc.contentHash=item.sourceHash
            WHERE item.shopId=? AND item.status IN ('unchanged','rejected','applied','failed')
            ORDER BY item.id DESC
            """,
            (shop_id,),
        ).fetchall()
    if not source_rows:
        raise OptimizationCampaignError("synchronize the shop from eBay before analysis")
    latest_by_ebay = {}
    for row in history_rows:
        latest_by_ebay.setdefault(str(row[1]), row)
    has_review_history = bool(latest_by_ebay)
    candidates = []
    stats = {key: 0 for key in (
        "NEW", "CHANGED", "RETRYABLE", "STALE", "STALE_DEFERRED",
        "BASELINE", "FULL", "BLOCKED", "UP_TO_DATE",
    )}
    for row in source_rows:
        ebay_id = str(row[0])
        source = json.loads(zlib.decompress(row[5]).decode("utf-8"))
        previous = latest_by_ebay.get(ebay_id)
        scopes: list[str] = []
        if normalized_mode == "full":
            reason, kind, scopes = "FULL", "FULL_ANALYSIS", ["all"]
        elif previous is None:
            if has_review_history:
                reason, kind, scopes = "NEW", "COMPACT_REVIEW", ["title", "category", "aspects"]
            else:
                reason, kind, scopes = "BASELINE", "FULL_ANALYSIS", ["all"]
        else:
            previous_source = json.loads(zlib.decompress(previous[10]).decode("utf-8"))
            previous_source = _expected_terminal_source(
                previous_source, str(previous[3]), previous[9],
            )
            current_fingerprints = analysis_fingerprints(source)
            previous_fingerprints = analysis_fingerprints(previous_source)
            scopes = [
                scope for scope in ("title", "category", "aspects", "evidence")
                if current_fingerprints[scope] != previous_fingerprints[scope]
            ]
            validation = json.loads(previous[8] or "{}")
            previous_invalid = validation.get("valid") is False
            if scopes:
                reason, kind = "CHANGED", "TARGETED_ANALYSIS"
            elif (
                str(previous[3]) == "failed" or previous_invalid
            ) and str(previous[7] or "") != str(prompt_version):
                reason, kind, scopes = "RETRYABLE", "TARGETED_ANALYSIS", ["validation"]
            elif str(previous[3]) == "failed" or previous_invalid:
                reason, kind = "BLOCKED", "NONE"
            else:
                reviewed_at = max(int(previous[4] or 0), int(previous[5] or 0), int(previous[6] or 0))
                if reviewed_at <= stale_before:
                    reason, kind, scopes = "STALE", "FULL_ANALYSIS", ["age"]
                else:
                    reason, kind = "UP_TO_DATE", "NONE"
        stats[reason] += 1
        if reason in {"UP_TO_DATE", "BLOCKED"}:
            continue
        candidates.append({
            "ebayId": ebay_id,
            "marketplaceId": str(row[1]),
            "categoryId": str(row[2]),
            "sourceHash": str(row[3]),
            "syncedAt": int(row[4]),
            "selectionReason": reason,
            "changedScopes": scopes,
            "analysisKind": kind,
            "previousItemId": int(previous[0]) if previous is not None else None,
        })
    candidates.sort(key=lambda item: (
        _SELECTION_PRIORITY[item["selectionReason"]], item["marketplaceId"],
        item["categoryId"], item["ebayId"],
    ))
    stale_seen = 0
    selected = []
    for candidate in candidates:
        if candidate["selectionReason"] == "STALE":
            stale_seen += 1
            if stale_seen > int(stale_limit):
                stats["STALE"] -= 1
                stats["STALE_DEFERRED"] += 1
                continue
        selected.append(candidate)
    candidates = selected
    return {
        "shopId": int(shop_id),
        "mode": normalized_mode,
        "staleAfterDays": int(stale_after_days),
        "staleLimit": int(stale_limit),
        "sourceListingCount": len(source_rows),
        "candidateCount": len(candidates),
        "upToDateCount": stats["UP_TO_DATE"],
        "blockedCount": stats["BLOCKED"],
        "selectionStats": stats,
        "candidates": candidates,
    }


def create_optimization_campaign(
    shop_id: int,
    model_name: str,
    *,
    prompt_version: str = "listing-optimization-v10-incremental-scope",
    category_batch_size: int = 10,
    listing_batch_size: int = 10,
    mode: str = "incremental",
    stale_after_days: int = 183,
    stale_limit: int = 100,
    now: int | None = None,
    database: str | Path = DATABASE,
) -> dict:
    """Create resumable prompt chunks grouped into macro-lots of categories."""

    if shop_id <= 0:
        raise OptimizationCampaignError("shop_id must be positive")
    if not str(model_name).strip():
        raise OptimizationCampaignError("model_name is required")
    if not 1 <= category_batch_size <= 25:
        raise OptimizationCampaignError("category_batch_size must be between 1 and 25")
    if not 1 <= listing_batch_size <= 50:
        raise OptimizationCampaignError("listing_batch_size must be between 1 and 50")
    initialize_optimization_campaign_schema(database)
    timestamp = int(time.time()) if now is None else int(now)
    with connect_database(database) as conn:
        active = conn.execute(
            """
            SELECT id FROM ebayListingOptimizationCampaigns
            WHERE shopId=? AND status IN ('queued','running','review','applying')
            ORDER BY id DESC LIMIT 1
            """,
            (shop_id,),
        ).fetchone()
        if active:
            raise OptimizationCampaignError(f"campaign {int(active[0])} is still active")
    plan = plan_optimization_campaign(
        shop_id, mode=mode, prompt_version=prompt_version,
        stale_after_days=stale_after_days, stale_limit=stale_limit,
        now=timestamp, database=database,
    )
    candidates = plan["candidates"]
    if not candidates:
        raise OptimizationCampaignError("catalog is up to date; no optimization campaign created")
    groups: dict[tuple[int, str, str, str], list[dict]] = {}
    for candidate in candidates:
        key = (
            _SELECTION_PRIORITY[candidate["selectionReason"]],
            candidate["selectionReason"], candidate["marketplaceId"], candidate["categoryId"],
        )
        groups.setdefault(key, []).append(candidate)
    source_synced_at = min(int(row["syncedAt"]) for row in candidates)
    unique_categories = {
        (row["marketplaceId"], row["categoryId"]) for row in candidates
    }
    with connect_database(database) as conn:
        conn.execute("BEGIN IMMEDIATE")
        active = conn.execute(
            """
            SELECT id FROM ebayListingOptimizationCampaigns
            WHERE shopId=? AND status IN ('queued','running','review','applying')
            ORDER BY id DESC LIMIT 1
            """,
            (shop_id,),
        ).fetchone()
        if active:
            raise OptimizationCampaignError(f"campaign {int(active[0])} is still active")
        cursor = conn.execute(
            """
            INSERT INTO ebayListingOptimizationCampaigns
                (shopId,status,modelName,promptVersion,categoryBatchSize,listingBatchSize,
                 sourceSyncedAt,totalCategories,totalListings,created,updated,mode,
                 selectionStatsJson,staleAfterDays,staleLimit)
            VALUES (?,'queued',?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (shop_id, str(model_name).strip(), prompt_version, category_batch_size,
             listing_batch_size, source_synced_at, len(unique_categories), len(candidates),
             timestamp, timestamp, plan["mode"],
             json.dumps(plan["selectionStats"], sort_keys=True), int(stale_after_days),
             int(stale_limit)),
        )
        campaign_id = int(cursor.lastrowid)
        chunk_by_category: dict[tuple[str, str], int] = {}
        for category_ordinal, ((_priority, _reason, marketplace_id, category_id), rows) in enumerate(groups.items()):
            macro_ordinal = category_ordinal // category_batch_size
            for chunk_ordinal, offset in enumerate(range(0, len(rows), listing_batch_size)):
                category_key = (marketplace_id, category_id)
                stored_chunk_ordinal = chunk_by_category.get(category_key, 0)
                chunk_by_category[category_key] = stored_chunk_ordinal + 1
                batch_cursor = conn.execute(
                    """
                    INSERT INTO ebayListingOptimizationBatches
                        (campaignId,macroOrdinal,categoryOrdinal,chunkOrdinal,marketplaceId,
                         categoryId,status,created,updated)
                    VALUES (?,?,?,?,?,?,'queued',?,?)
                    """,
                    (campaign_id, macro_ordinal, category_ordinal, stored_chunk_ordinal,
                     marketplace_id, category_id, timestamp, timestamp),
                )
                batch_id = int(batch_cursor.lastrowid)
                for row in rows[offset:offset + listing_batch_size]:
                    conn.execute(
                        """
                        INSERT INTO ebayListingOptimizationItems
                            (campaignId,batchId,shopId,ebayId,marketplaceId,sourceCategoryId,
                             sourceHash,status,created,updated,selectionReason,changedScopesJson,
                             analysisKind,previousItemId)
                        VALUES (?,?,?,?,?,?,?,'pending',?,?,?,?,?,?)
                        """,
                        (campaign_id, batch_id, shop_id, row["ebayId"], marketplace_id,
                         category_id, row["sourceHash"], timestamp, timestamp,
                         row["selectionReason"], json.dumps(row["changedScopes"]),
                         row["analysisKind"], row["previousItemId"]),
                    )
    return get_campaign(campaign_id, database=database)


def claim_analysis_batch(
    campaign_id: int,
    worker_id: str,
    *,
    lease_seconds: int = 900,
    now: int | None = None,
    database: str | Path = DATABASE,
) -> dict | None:
    if not str(worker_id).strip():
        raise OptimizationCampaignError("worker_id is required")
    if not 60 <= lease_seconds <= 3600:
        raise OptimizationCampaignError("lease_seconds must be between 60 and 3600")
    initialize_optimization_campaign_schema(database)
    timestamp = int(time.time()) if now is None else int(now)
    with connect_database(database) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            """
            SELECT id FROM ebayListingOptimizationBatches
            WHERE campaignId=? AND (status='queued' OR (status='leased' AND leaseExpiresAt<=?))
            ORDER BY macroOrdinal,categoryOrdinal,chunkOrdinal,id LIMIT 1
            """,
            (campaign_id, timestamp),
        ).fetchone()
        if not row:
            return None
        batch_id = int(row[0])
        owner = f"{worker_id.strip()}:{uuid.uuid4().hex}"
        expires = timestamp + lease_seconds
        conn.execute(
            """
            UPDATE ebayListingOptimizationBatches
            SET status='leased',attemptCount=attemptCount+1,leaseOwner=?,leaseExpiresAt=?,updated=?
            WHERE id=?
            """,
            (owner, expires, timestamp, batch_id),
        )
        conn.execute(
            "UPDATE ebayListingOptimizationCampaigns SET status='running',updated=? WHERE id=?",
            (timestamp, campaign_id),
        )
        batch = conn.execute(
            """
            SELECT macroOrdinal,categoryOrdinal,chunkOrdinal,marketplaceId,categoryId,attemptCount
            FROM ebayListingOptimizationBatches WHERE id=?
            """,
            (batch_id,),
        ).fetchone()
        items = conn.execute(
            """
            SELECT item.id,item.ebayId,item.sourceHash,doc.payloadZlib,
                   item.selectionReason,item.changedScopesJson,item.analysisKind,item.previousItemId
            FROM ebayListingOptimizationItems item
            JOIN ebayListingOptimizationDocuments doc ON doc.contentHash=item.sourceHash
            WHERE item.batchId=? ORDER BY item.id
            """,
            (batch_id,),
        ).fetchall()
    result = {
        "campaignId": campaign_id,
        "batchId": batch_id,
        "leaseOwner": owner,
        "leaseExpiresAt": expires,
        "macroLot": int(batch[0]) + 1,
        "categoryOrdinal": int(batch[1]) + 1,
        "chunkOrdinal": int(batch[2]) + 1,
        "marketplaceId": str(batch[3]),
        "categoryId": str(batch[4]),
        "attemptCount": int(batch[5]),
        "items": [
            {
                "itemId": int(row[0]),
                "ebayId": str(row[1]),
                "sourceHash": str(row[2]),
                "source": json.loads(zlib.decompress(row[3]).decode("utf-8")),
                "selectionReason": str(row[4]),
                "changedScopes": json.loads(row[5] or "[]"),
                "analysisKind": str(row[6]),
                "previousItemId": int(row[7]) if row[7] is not None else None,
            }
            for row in items
        ],
    }
    try:
        taxonomy = TaxonomyRepository(database)
        metadata = taxonomy.get_tree_metadata(str(batch[3]))
        current_category = (
            taxonomy.get_category(str(batch[3]), metadata.category_tree_version, str(batch[4]))
            if metadata else None
        )
        cached_aspects = (
            taxonomy.get_category_aspects(
                str(batch[3]), metadata.category_tree_version, str(batch[4])
            )
            if metadata else None
        )
        result["taxonomyReference"] = {
            "marketplaceId": str(batch[3]),
            "treeVersion": metadata.category_tree_version if metadata else None,
            "categoriesFile": (
                f"projects/seller_workspace/exports/ebay-taxonomy-reference/"
                f"{batch[3]}/categories.csv"
            ),
            "currentCategory": (
                {
                    "categoryId": current_category.category_id,
                    "name": current_category.name,
                    "path": list(current_category.path),
                    "leaf": current_category.leaf,
                }
                if current_category else None
            ),
            "currentCategoryAspects": [
                {
                    "name": definition.name,
                    "required": definition.required,
                    "mode": definition.mode,
                    "cardinality": definition.cardinality,
                    "allowedValues": list(definition.allowed_values),
                    "maxLength": definition.max_length,
                    "dataType": definition.data_type,
                }
                for definition in (cached_aspects.definitions if cached_aspects else ())
            ],
        }
    except Exception as exc:
        with connect_database(database) as conn:
            conn.execute(
                """
                UPDATE ebayListingOptimizationBatches
                SET status='queued',leaseOwner=NULL,leaseExpiresAt=NULL,
                    lastError='taxonomy reference unavailable',updated=?
                WHERE id=? AND leaseOwner=?
                """,
                (timestamp, batch_id, owner),
            )
        raise OptimizationCampaignError(
            "taxonomy reference unavailable; refresh it before AI analysis"
        ) from exc
    return result


def submit_analysis_batch(
    campaign_id: int,
    batch_id: int,
    lease_owner: str,
    proposals: Iterable[Mapping],
    *,
    model_name: str | None = None,
    prompt_version: str | None = None,
    reviewed_at: int | None = None,
    database: str | Path = DATABASE,
) -> dict:
    """Persist LLM proposals only; this function never writes to eBay."""

    timestamp = int(time.time()) if reviewed_at is None else int(reviewed_at)
    proposal_by_ebay = {str(value.get("ebayId") or "").strip(): dict(value) for value in proposals}
    if "" in proposal_by_ebay:
        raise OptimizationCampaignError("every proposal needs ebayId")
    initialize_optimization_campaign_schema(database)
    with connect_database(database) as conn:
        conn.execute("BEGIN IMMEDIATE")
        batch = conn.execute(
            """
            SELECT status,leaseOwner FROM ebayListingOptimizationBatches
            WHERE id=? AND campaignId=?
            """,
            (batch_id, campaign_id),
        ).fetchone()
        if not batch or str(batch[0]) != "leased" or str(batch[1]) != lease_owner:
            raise OptimizationCampaignError("batch lease is missing or no longer owned")
        campaign = conn.execute(
            "SELECT modelName,promptVersion FROM ebayListingOptimizationCampaigns WHERE id=?",
            (campaign_id,),
        ).fetchone()
        item_rows = conn.execute(
            """
            SELECT item.id,item.ebayId,doc.payloadZlib
            FROM ebayListingOptimizationItems item
            JOIN ebayListingOptimizationDocuments doc ON doc.contentHash=item.sourceHash
            WHERE item.batchId=? ORDER BY item.id
            """,
            (batch_id,),
        ).fetchall()
        expected = {str(row[1]) for row in item_rows}
        if set(proposal_by_ebay) != expected:
            raise OptimizationCampaignError("proposals must cover every listing in the claimed batch")
        effective_model = str(model_name or campaign[0]).strip()
        effective_prompt = str(prompt_version or campaign[1]).strip()
        taxonomy = TaxonomyRepository(database)
        for item_id, ebay_id, source_zlib in item_rows:
            proposal = proposal_by_ebay[str(ebay_id)]
            changes = proposal.get("changes")
            if changes is None:
                changes = {}
            if not isinstance(changes, dict):
                raise OptimizationCampaignError("proposal changes must be an object")
            # ChatGPT can occasionally echo the response envelope as an empty
            # ``changes`` member inside the real changes object.  This carries
            # no requested mutation, so tolerate only that exact harmless
            # shape.  A non-empty nested object remains forbidden: silently
            # flattening it could broaden the scope of an AI proposal.
            if changes.get("changes") == {}:
                changes = dict(changes)
                del changes["changes"]
                proposal["changes"] = changes
            forbidden_fields = sorted(set(changes) - ALLOWED_OPTIMIZATION_CHANGE_FIELDS)
            if forbidden_fields:
                raise OptimizationCampaignError(
                    "proposal contains forbidden fields: " + ", ".join(forbidden_fields)
                )
            source = json.loads(zlib.decompress(source_zlib).decode("utf-8"))
            changes = canonicalize_optimization_changes(source, changes)
            proposal["changes"] = changes
            status = "unchanged" if not changes else "proposed"
            marketplace_id = str(source.get("marketplaceId") or "")
            category_id = str(changes.get("categoryId", source.get("categoryId", "")) or "")
            tree = taxonomy.get_tree_metadata(marketplace_id)
            category = (
                taxonomy.get_category(marketplace_id, tree.category_tree_version, category_id)
                if tree else None
            )
            aspect_cache = (
                taxonomy.get_category_aspects(marketplace_id, tree.category_tree_version, category_id)
                if tree else None
            )
            validation = validate_optimization_changes(
                source, changes, category,
                aspect_cache.definitions if aspect_cache is not None else None,
            )
            llm_validation = proposal.get("validation")
            if isinstance(llm_validation, dict):
                validation["llmReason"] = str(llm_validation.get("reason") or "")
                evidence = llm_validation.get("evidence")
                validation["llmEvidence"] = evidence if isinstance(evidence, list) else []
            conn.execute(
                """
                UPDATE ebayListingOptimizationItems
                SET proposalJson=?,validationJson=?,status=?,modelName=?,promptVersion=?,
                    reviewedAt=?,updated=?,lastError=NULL
                WHERE id=?
                """,
                (json.dumps(changes, ensure_ascii=False, sort_keys=True),
                 json.dumps(validation, ensure_ascii=False, sort_keys=True), status,
                 effective_model, effective_prompt, timestamp, timestamp, int(item_id)),
            )
        conn.execute(
            """
            UPDATE ebayListingOptimizationBatches
            SET status='reviewed',reviewedAt=?,leaseOwner=NULL,leaseExpiresAt=NULL,
                lastError=NULL,updated=? WHERE id=?
            """,
            (timestamp, timestamp, batch_id),
        )
        remaining = int(conn.execute(
            "SELECT COUNT(*) FROM ebayListingOptimizationBatches WHERE campaignId=? AND status!='reviewed'",
            (campaign_id,),
        ).fetchone()[0])
        conn.execute(
            "UPDATE ebayListingOptimizationCampaigns SET status=?,updated=? WHERE id=?",
            ("review" if remaining == 0 else "running", timestamp, campaign_id),
        )
    return get_campaign(campaign_id, database=database)


def get_leased_analysis_batch(
    campaign_id: int,
    batch_id: int,
    lease_owner: str,
    *,
    database: str | Path = DATABASE,
) -> dict:
    initialize_optimization_campaign_schema(database)
    with connect_database(database) as conn:
        batch = conn.execute(
            """
            SELECT macroOrdinal,categoryOrdinal,chunkOrdinal,marketplaceId,categoryId,
                   attemptCount,leaseExpiresAt
            FROM ebayListingOptimizationBatches
            WHERE id=? AND campaignId=? AND status='leased' AND leaseOwner=?
            """,
            (batch_id, campaign_id, lease_owner),
        ).fetchone()
        if not batch:
            raise OptimizationCampaignError("batch lease is missing or no longer owned")
        rows = conn.execute(
            """
            SELECT item.id,item.ebayId,item.sourceHash,doc.payloadZlib
            FROM ebayListingOptimizationItems item
            JOIN ebayListingOptimizationDocuments doc ON doc.contentHash=item.sourceHash
            WHERE item.batchId=? ORDER BY item.id
            """,
            (batch_id,),
        ).fetchall()
    return {
        "campaignId": campaign_id,
        "batchId": batch_id,
        "leaseOwner": lease_owner,
        "leaseExpiresAt": int(batch[6]),
        "macroLot": int(batch[0]) + 1,
        "categoryOrdinal": int(batch[1]) + 1,
        "chunkOrdinal": int(batch[2]) + 1,
        "marketplaceId": str(batch[3]),
        "categoryId": str(batch[4]),
        "attemptCount": int(batch[5]),
        "items": [
            {
                "itemId": int(row[0]), "ebayId": str(row[1]),
                "sourceHash": str(row[2]),
                "source": json.loads(zlib.decompress(row[3]).decode("utf-8")),
            }
            for row in rows
        ],
    }


def release_analysis_batch(
    campaign_id: int,
    batch_id: int,
    lease_owner: str,
    error: str,
    *,
    database: str | Path = DATABASE,
) -> None:
    timestamp = int(time.time())
    initialize_optimization_campaign_schema(database)
    with connect_database(database) as conn:
        cursor = conn.execute(
            """
            UPDATE ebayListingOptimizationBatches
            SET status='queued',leaseOwner=NULL,leaseExpiresAt=NULL,lastError=?,updated=?
            WHERE id=? AND campaignId=? AND status='leased' AND leaseOwner=?
            """,
            (str(error)[:1000], timestamp, batch_id, campaign_id, lease_owner),
        )
        if cursor.rowcount != 1:
            raise OptimizationCampaignError("batch lease is missing or no longer owned")


def list_campaign_proposals(
    campaign_id: int,
    *,
    status: str | None = None,
    limit: int = 100,
    offset: int = 0,
    database: str | Path = DATABASE,
) -> dict:
    """Return compact review rows without duplicating source documents in SQLite."""

    if not 1 <= int(limit) <= 500 or int(offset) < 0:
        raise OptimizationCampaignError("invalid proposal pagination")
    allowed_statuses = {
        "pending", "proposed", "unchanged", "approved", "applying",
        "rejected", "applied", "failed",
    }
    normalized_status = str(status or "").strip()
    if normalized_status and normalized_status not in allowed_statuses:
        raise OptimizationCampaignError("invalid proposal status")
    initialize_optimization_campaign_schema(database)
    where = "item.campaignId=?"
    params: list[object] = [campaign_id]
    if normalized_status:
        where += " AND item.status=?"
        params.append(normalized_status)
    with connect_database(database) as conn:
        total = int(conn.execute(
            f"SELECT COUNT(*) FROM ebayListingOptimizationItems item WHERE {where}",
            params,
        ).fetchone()[0])
        rows = conn.execute(
            f"""
            SELECT item.ebayId,item.marketplaceId,item.sourceCategoryId,item.status,
                   item.proposalJson,item.validationJson,item.modelName,item.promptVersion,
                   item.reviewedAt,item.approvedAt,item.appliedAt,item.lastError,
                   doc.payloadZlib
            FROM ebayListingOptimizationItems item
            JOIN ebayListingOptimizationDocuments doc ON doc.contentHash=item.sourceHash
            WHERE {where}
            ORDER BY item.id LIMIT ? OFFSET ?
            """,
            (*params, int(limit), int(offset)),
        ).fetchall()
    values = []
    for row in rows:
        source = json.loads(zlib.decompress(row[12]).decode("utf-8"))
        values.append({
            "ebayId": str(row[0]),
            "marketplaceId": str(row[1]),
            "sourceCategoryId": str(row[2]),
            "status": str(row[3]),
            "source": {
                "title": str(source.get("title") or ""),
                "categoryId": str(source.get("categoryId") or ""),
                "aspects": source.get("aspects") or {},
            },
            "changes": json.loads(row[4] or "{}"),
            "validation": json.loads(row[5] or "{}"),
            "modelName": str(row[6] or ""),
            "promptVersion": str(row[7] or ""),
            "reviewedAt": int(row[8]) if row[8] is not None else None,
            "approvedAt": int(row[9]) if row[9] is not None else None,
            "appliedAt": int(row[10]) if row[10] is not None else None,
            "lastError": str(row[11] or ""),
        })
    return {"total": total, "limit": int(limit), "offset": int(offset), "items": values}


def reject_proposals(
    campaign_id: int,
    ebay_ids: Iterable[str],
    *,
    rejected_at: int | None = None,
    database: str | Path = DATABASE,
) -> dict:
    """Record an explicit human rejection; rejected rows can never be applied."""

    identifiers = {str(value).strip() for value in ebay_ids if str(value).strip()}
    if not identifiers:
        raise OptimizationCampaignError("at least one ebay_id is required")
    timestamp = int(time.time()) if rejected_at is None else int(rejected_at)
    initialize_optimization_campaign_schema(database)
    placeholders = ",".join("?" for _ in identifiers)
    with connect_database(database) as conn:
        conn.execute("BEGIN IMMEDIATE")
        rows = conn.execute(
            f"SELECT ebayId,status FROM ebayListingOptimizationItems "
            f"WHERE campaignId=? AND ebayId IN ({placeholders})",
            (campaign_id, *sorted(identifiers)),
        ).fetchall()
        if {str(row[0]) for row in rows} != identifiers:
            raise OptimizationCampaignError("one or more listings do not belong to this campaign")
        invalid = [str(row[0]) for row in rows if str(row[1]) != "proposed"]
        if invalid:
            raise OptimizationCampaignError(
                "only proposed listings can be rejected: " + ", ".join(invalid)
            )
        conn.execute(
            f"UPDATE ebayListingOptimizationItems SET status='rejected',reviewedAt=?,updated=? "
            f"WHERE campaignId=? AND ebayId IN ({placeholders})",
            (timestamp, timestamp, campaign_id, *sorted(identifiers)),
        )
    return get_campaign(campaign_id, database=database)


def approve_proposals(
    campaign_id: int,
    ebay_ids: Iterable[str],
    *,
    approved_at: int | None = None,
    database: str | Path = DATABASE,
) -> dict:
    """Human approval gate between analysis and any eBay write."""

    identifiers = {str(value).strip() for value in ebay_ids if str(value).strip()}
    if not identifiers:
        raise OptimizationCampaignError("at least one ebay_id is required")
    timestamp = int(time.time()) if approved_at is None else int(approved_at)
    initialize_optimization_campaign_schema(database)
    with connect_database(database) as conn:
        conn.execute("BEGIN IMMEDIATE")
        placeholders = ",".join("?" for _ in identifiers)
        rows = conn.execute(
            f"SELECT ebayId,status,validationJson FROM ebayListingOptimizationItems "
            f"WHERE campaignId=? AND ebayId IN ({placeholders})",
            (campaign_id, *sorted(identifiers)),
        ).fetchall()
        if {str(row[0]) for row in rows} != identifiers:
            raise OptimizationCampaignError("one or more listings do not belong to this campaign")
        for ebay_id, status, validation_json in rows:
            if str(status) != "proposed":
                raise OptimizationCampaignError(f"listing {ebay_id} has no proposal to approve")
            validation = json.loads(validation_json or "{}")
            if validation.get("blockingErrors"):
                raise OptimizationCampaignError(f"listing {ebay_id} has blocking validation errors")
        conn.execute(
            f"UPDATE ebayListingOptimizationItems SET status='approved',approvedAt=?,updated=? "
            f"WHERE campaignId=? AND ebayId IN ({placeholders})",
            (timestamp, timestamp, campaign_id, *sorted(identifiers)),
        )
        conn.execute(
            "UPDATE ebayListingOptimizationCampaigns SET status='review',updated=? WHERE id=?",
            (timestamp, campaign_id),
        )
    return get_campaign(campaign_id, database=database)


def claim_application_item(
    campaign_id: int,
    worker_id: str,
    *,
    lease_seconds: int = 300,
    now: int | None = None,
    database: str | Path = DATABASE,
) -> dict | None:
    """Claim one approved change and reject stale source before an eBay API call."""

    if not str(worker_id).strip():
        raise OptimizationCampaignError("worker_id is required")
    timestamp = int(time.time()) if now is None else int(now)
    initialize_optimization_campaign_schema(database)
    with connect_database(database) as conn:
        conn.execute("BEGIN IMMEDIATE")
        while True:
            row = conn.execute(
                """
                SELECT item.id,item.ebayId,item.marketplaceId,item.sourceHash,item.proposalJson,
                       state.contentHash,doc.payloadZlib
                FROM ebayListingOptimizationItems item
                JOIN ebayListingOptimizationDocuments doc ON doc.contentHash=item.sourceHash
                LEFT JOIN ebayListingOptimizationSourceState state
                  ON state.shopId=item.shopId AND state.ebayId=item.ebayId
                WHERE item.campaignId=?
                  AND (item.status='approved' OR
                       (item.status='applying' AND item.applyLeaseExpiresAt<=?))
                ORDER BY item.id LIMIT 1
                """,
                (campaign_id, timestamp),
            ).fetchone()
            if not row:
                return None
            if str(row[3]) != str(row[5] or ""):
                conn.execute(
                    """
                    UPDATE ebayListingOptimizationItems
                    SET status='failed',lastError='source_drift: synchronize and re-analyse',updated=?
                    WHERE id=?
                    """,
                    (timestamp, int(row[0])),
                )
                continue
            changes = json.loads(row[4] or "{}")
            forbidden_fields = sorted(set(changes) - ALLOWED_OPTIMIZATION_CHANGE_FIELDS)
            if forbidden_fields:
                conn.execute(
                    """
                    UPDATE ebayListingOptimizationItems
                    SET status='failed',lastError=?,updated=? WHERE id=?
                    """,
                    (
                        "forbidden fields in approved proposal: " + ", ".join(forbidden_fields),
                        timestamp,
                        int(row[0]),
                    ),
                )
                continue
            owner = f"{worker_id.strip()}:{uuid.uuid4().hex}"
            expires = timestamp + lease_seconds
            conn.execute(
                """
                UPDATE ebayListingOptimizationItems
                SET status='applying',applyLeaseOwner=?,applyLeaseExpiresAt=?,updated=?
                WHERE id=?
                """,
                (owner, expires, timestamp, int(row[0])),
            )
            conn.execute(
                "UPDATE ebayListingOptimizationCampaigns SET status='applying',updated=? WHERE id=?",
                (timestamp, campaign_id),
            )
            return {
                "campaignId": campaign_id,
                "itemId": int(row[0]),
                "ebayId": str(row[1]),
                "marketplaceId": str(row[2]),
                "sourceHash": str(row[3]),
                "source": json.loads(zlib.decompress(row[6]).decode("utf-8")),
                "changes": changes,
                "leaseOwner": owner,
                "leaseExpiresAt": expires,
            }


def complete_application_item(
    item_id: int,
    lease_owner: str,
    *,
    error: str | None = None,
    now: int | None = None,
    database: str | Path = DATABASE,
) -> dict:
    timestamp = int(time.time()) if now is None else int(now)
    initialize_optimization_campaign_schema(database)
    with connect_database(database) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT campaignId,status,applyLeaseOwner FROM ebayListingOptimizationItems WHERE id=?",
            (item_id,),
        ).fetchone()
        if not row or str(row[1]) != "applying" or str(row[2]) != lease_owner:
            raise OptimizationCampaignError("application lease is missing or no longer owned")
        campaign_id = int(row[0])
        conn.execute(
            """
            UPDATE ebayListingOptimizationItems
            SET status=?,appliedAt=?,lastError=?,applyLeaseOwner=NULL,
                applyLeaseExpiresAt=NULL,updated=? WHERE id=?
            """,
            ("failed" if error else "applied", None if error else timestamp,
             str(error) if error else None, timestamp, item_id),
        )
        open_count = int(conn.execute(
            """
            SELECT COUNT(*) FROM ebayListingOptimizationItems
            WHERE campaignId=? AND status IN ('pending','proposed','approved','applying')
            """,
            (campaign_id,),
        ).fetchone()[0])
        if open_count == 0:
            conn.execute(
                """
                UPDATE ebayListingOptimizationCampaigns
                SET status='completed',completedAt=?,updated=? WHERE id=?
                """,
                (timestamp, timestamp, campaign_id),
            )
    return get_campaign(campaign_id, database=database)


def get_campaign(campaign_id: int, *, database: str | Path = DATABASE) -> dict:
    initialize_optimization_campaign_schema(database)
    with connect_database(database) as conn:
        row = conn.execute(
            """
            SELECT id,shopId,status,modelName,promptVersion,categoryBatchSize,listingBatchSize,
                   sourceSyncedAt,totalCategories,totalListings,created,updated,completedAt,
                   mode,selectionStatsJson,staleAfterDays,staleLimit
            FROM ebayListingOptimizationCampaigns WHERE id=?
            """,
            (campaign_id,),
        ).fetchone()
        if not row:
            raise LookupError(f"optimization campaign {campaign_id} not found")
        batch_counts = {str(status): int(count) for status, count in conn.execute(
            "SELECT status,COUNT(*) FROM ebayListingOptimizationBatches WHERE campaignId=? GROUP BY status",
            (campaign_id,),
        ).fetchall()}
        item_counts = {str(status): int(count) for status, count in conn.execute(
            "SELECT status,COUNT(*) FROM ebayListingOptimizationItems WHERE campaignId=? GROUP BY status",
            (campaign_id,),
        ).fetchall()}
        interaction_counts = {str(status): int(count) for status, count in conn.execute(
            "SELECT status,COUNT(*) FROM ebayListingOptimizationInteractions "
            "WHERE campaignId=? GROUP BY status",
            (campaign_id,),
        ).fetchall()}
        lots = int(conn.execute(
            "SELECT COUNT(DISTINCT macroOrdinal) FROM ebayListingOptimizationBatches WHERE campaignId=?",
            (campaign_id,),
        ).fetchone()[0])
    reviewed_batches = batch_counts.get("reviewed", 0)
    total_batches = sum(batch_counts.values())
    return {
        "id": int(row[0]), "shopId": int(row[1]), "status": str(row[2]),
        "modelName": str(row[3]), "promptVersion": str(row[4]),
        "categoryBatchSize": int(row[5]), "listingBatchSize": int(row[6]),
        "sourceSyncedAt": int(row[7]), "totalCategories": int(row[8]),
        "totalListings": int(row[9]), "created": int(row[10]), "updated": int(row[11]),
        "completedAt": int(row[12]) if row[12] is not None else None,
        "mode": str(row[13]),
        "selectionStats": json.loads(row[14] or "{}"),
        "staleAfterDays": int(row[15]),
        "staleLimit": int(row[16]),
        "totalMacroLots": lots, "totalPromptBatches": total_batches,
        "reviewedPromptBatches": reviewed_batches,
        "remainingPromptBatches": total_batches - reviewed_batches,
        "progressPercent": round((reviewed_batches * 100 / total_batches), 1) if total_batches else 100.0,
        "batchCounts": batch_counts, "itemCounts": item_counts,
        "auditInteractionCounts": interaction_counts,
    }


def get_latest_campaign(shop_id: int, *, database: str | Path = DATABASE) -> dict | None:
    initialize_optimization_campaign_schema(database)
    with connect_database(database) as conn:
        row = conn.execute(
            "SELECT id FROM ebayListingOptimizationCampaigns WHERE shopId=? ORDER BY id DESC LIMIT 1",
            (shop_id,),
        ).fetchone()
    return get_campaign(int(row[0]), database=database) if row else None
