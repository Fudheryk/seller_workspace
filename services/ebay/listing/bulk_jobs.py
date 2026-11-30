from __future__ import annotations
from projects.seller_workspace.core.database import connect_database

import json
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Mapping

from projects.seller_workspace.core.database import DATABASE, sqlite3
from projects.seller_workspace.services.ebay.listing.bulk_error_policy import ErrorAction, ErrorDecision, ErrorScope


BULK_JOB_SCHEMA = """
CREATE TABLE IF NOT EXISTS ebayBulkJobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    shopId INTEGER NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('create', 'regenerate')),
    requestKey TEXT,
    status TEXT NOT NULL DEFAULT 'queued'
        CHECK(status IN ('queued', 'running', 'completed', 'completed_with_errors',
                         'blocked', 'cancelled')),
    totalCount INTEGER NOT NULL,
    succeededCount INTEGER NOT NULL DEFAULT 0,
    failedCount INTEGER NOT NULL DEFAULT 0,
    skippedCount INTEGER NOT NULL DEFAULT 0,
    needsActionCount INTEGER NOT NULL DEFAULT 0,
    blockerCode TEXT,
    blockerMessage TEXT,
    created INTEGER NOT NULL,
    updated INTEGER NOT NULL,
    completedAt INTEGER
);
CREATE TABLE IF NOT EXISTS ebayListingTitleOptimizations (
    shopId INTEGER NOT NULL,
    ebayId TEXT NOT NULL,
    optimizedAt INTEGER NOT NULL,
    jobId INTEGER,
    itemId INTEGER,
    source TEXT NOT NULL DEFAULT 'bulk_title_powerup',
    PRIMARY KEY(shopId, ebayId)
);
CREATE TABLE IF NOT EXISTS ebayBulkJobItems (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    jobId INTEGER NOT NULL,
    ordinal INTEGER NOT NULL,
    itemKey TEXT NOT NULL,
    payloadJson TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued'
        CHECK(status IN ('queued', 'leased', 'retry_wait', 'succeeded', 'failed',
                         'needs_action', 'skipped')),
    stage TEXT NOT NULL DEFAULT 'queued',
    attemptCount INTEGER NOT NULL DEFAULT 0,
    nextAttemptAt INTEGER,
    leaseOwner TEXT,
    leaseExpiresAt INTEGER,
    correlationId TEXT,
    lastErrorCode TEXT,
    lastErrorScope TEXT,
    lastErrorMessage TEXT,
    lastDurationMs INTEGER,
    created INTEGER NOT NULL,
    updated INTEGER NOT NULL,
    completedAt INTEGER,
    FOREIGN KEY(jobId) REFERENCES ebayBulkJobs(id),
    UNIQUE(jobId, itemKey),
    UNIQUE(jobId, ordinal)
);
CREATE INDEX IF NOT EXISTS idx_ebayBulkJobItems_claim
    ON ebayBulkJobItems(jobId, status, nextAttemptAt, leaseExpiresAt, ordinal);

CREATE TABLE IF NOT EXISTS ebayBulkJobEvents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    jobId INTEGER NOT NULL,
    itemId INTEGER,
    correlationId TEXT,
    eventType TEXT NOT NULL,
    stage TEXT,
    durationMs INTEGER,
    errorCode TEXT,
    errorScope TEXT,
    message TEXT,
    created INTEGER NOT NULL,
    FOREIGN KEY(jobId) REFERENCES ebayBulkJobs(id),
    FOREIGN KEY(itemId) REFERENCES ebayBulkJobItems(id)
);
CREATE INDEX IF NOT EXISTS idx_ebayBulkJobEvents_job_created
    ON ebayBulkJobEvents(jobId, created, id);
"""


TERMINAL_ITEM_STATUSES = frozenset({"succeeded", "failed", "needs_action", "skipped"})


@dataclass(frozen=True)
class ClaimedBulkItem:
    id: int
    job_id: int
    item_key: str
    payload: dict
    stage: str
    attempt_count: int
    correlation_id: str
    lease_expires_at: int

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "jobId": self.job_id,
            "itemKey": self.item_key,
            "payload": self.payload,
            "stage": self.stage,
            "attemptCount": self.attempt_count,
            "correlationId": self.correlation_id,
            "leaseExpiresAt": self.lease_expires_at,
        }


def initialize_bulk_job_schema(database: str | Path = DATABASE) -> None:
    with connect_database(database) as conn:
        conn.executescript(BULK_JOB_SCHEMA)
        columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(ebayBulkJobs)")}
        if "requestKey" not in columns:
            conn.execute("ALTER TABLE ebayBulkJobs ADD COLUMN requestKey TEXT")
        if "campaignType" not in columns:
            conn.execute("ALTER TABLE ebayBulkJobs ADD COLUMN campaignType TEXT")
        if "campaignStartedAt" not in columns:
            conn.execute("ALTER TABLE ebayBulkJobs ADD COLUMN campaignStartedAt INTEGER")
        if "campaignCriteriaJson" not in columns:
            conn.execute("ALTER TABLE ebayBulkJobs ADD COLUMN campaignCriteriaJson TEXT")
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_ebayBulkJobs_request "
            "ON ebayBulkJobs(shopId, requestKey) WHERE requestKey IS NOT NULL"
        )
        # Title-only regeneration was rolled out on 2026-11-29. Adopt its
        # already successful durable items once so the first global campaign
        # does not replay work completed before campaign support was added.
        conn.execute(
            """
            INSERT OR IGNORE INTO ebayListingTitleOptimizations
                (shopId, ebayId, optimizedAt, jobId, itemId, source)
            SELECT job.shopId, item.itemKey, item.completedAt, job.id, item.id,
                   'rollout_backfill'
            FROM ebayBulkJobItems item
            JOIN ebayBulkJobs job ON job.id=item.jobId
            WHERE job.kind='regenerate' AND item.status='succeeded'
              AND item.completedAt>=1795906800
            """
        )


def create_bulk_job(
    shop_id: int,
    kind: str,
    items: Iterable[Mapping],
    *,
    request_key: str | None = None,
    join_active: bool = False,
    campaign_type: str | None = None,
    campaign_started_at: int | None = None,
    campaign_criteria: Mapping | None = None,
    initial_succeeded_keys: Iterable[str] = (),
    now: int | None = None,
    database: str | Path = DATABASE,
) -> dict:
    values = list(items)
    if shop_id <= 0:
        raise ValueError("shop_id must be positive")
    if kind not in {"create", "regenerate"}:
        raise ValueError("kind must be create or regenerate")
    if not values:
        raise ValueError("at least one item is required")
    timestamp = int(time.time()) if now is None else int(now)
    normalized_campaign_type = str(campaign_type or "").strip() or None
    initial_succeeded = {str(value).strip() for value in initial_succeeded_keys if str(value).strip()}
    normalized: list[tuple[str, str]] = []
    seen: set[str] = set()
    for item in values:
        payload = dict(item)
        item_key = str(payload.get("itemKey") or payload.get("ebayId") or payload.get("url") or "").strip()
        if not item_key:
            raise ValueError("every item needs itemKey, ebayId or url")
        if item_key in seen:
            continue
        seen.add(item_key)
        payload.pop("itemKey", None)
        normalized.append((item_key, json.dumps(payload, ensure_ascii=False, separators=(",", ":"))))
    initialize_bulk_job_schema(database)
    normalized_request_key = str(request_key or "").strip() or None
    if normalized_request_key:
        with connect_database(database) as conn:
            existing = conn.execute(
                "SELECT id FROM ebayBulkJobs WHERE shopId=? AND requestKey=?",
                (shop_id, normalized_request_key),
            ).fetchone()
        if existing:
            return get_bulk_job(int(existing[0]), database=database)
    joined_job_id: int | None = None
    active = None
    with connect_database(database) as conn:
        conn.execute("BEGIN IMMEDIATE")
        if join_active:
            active = conn.execute(
                """
                SELECT id FROM ebayBulkJobs
                WHERE shopId=? AND kind=? AND status IN ('queued', 'running')
                  AND COALESCE(campaignType, '')=COALESCE(?, '')
                ORDER BY created, id LIMIT 1
                """,
                (shop_id, kind, normalized_campaign_type),
            ).fetchone()
            if active:
                joined_job_id = int(active[0])
                _event(
                    conn,
                    joined_job_id,
                    "worker_joined",
                    timestamp,
                    message="another extension joined the shared queue",
                )
        if joined_job_id is None:
            cursor = conn.execute(
                "INSERT INTO ebayBulkJobs (shopId, kind, requestKey, status, totalCount, created, updated, "
                "campaignType, campaignStartedAt, campaignCriteriaJson) "
                "VALUES (?, ?, ?, 'queued', ?, ?, ?, ?, ?, ?)",
                (shop_id, kind, normalized_request_key, len(normalized), timestamp, timestamp,
                 normalized_campaign_type, campaign_started_at,
                 json.dumps(dict(campaign_criteria or {}), ensure_ascii=False, separators=(",", ":"))),
            )
            joined_job_id = int(cursor.lastrowid)
            conn.executemany(
                "INSERT INTO ebayBulkJobItems "
                "(jobId, ordinal, itemKey, payloadJson, status, stage, completedAt, created, updated) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                ((joined_job_id, ordinal, key, payload,
                  "succeeded" if key in initial_succeeded else "queued",
                  "adopted" if key in initial_succeeded else "queued",
                  timestamp if key in initial_succeeded else None, timestamp, timestamp)
                 for ordinal, (key, payload) in enumerate(normalized)),
            )
            _refresh_job(conn, joined_job_id, timestamp)
            _event(conn, joined_job_id, "job_created", timestamp, message=f"{len(normalized)} items")
    job = get_bulk_job(joined_job_id, database=database)
    job["joinedExisting"] = bool(join_active and joined_job_id is not None and active)
    return job


def append_bulk_job_items(
    job_id: int,
    items: Iterable[Mapping],
    *,
    now: int | None = None,
    database: str | Path = DATABASE,
) -> int:
    """Append newly eligible campaign items without duplicating existing work."""

    values = list(items)
    if not values:
        return 0
    timestamp = int(time.time()) if now is None else int(now)
    normalized: list[tuple[str, str]] = []
    seen: set[str] = set()
    for item in values:
        payload = dict(item)
        item_key = str(payload.get("itemKey") or payload.get("ebayId") or payload.get("url") or "").strip()
        if not item_key or item_key in seen:
            continue
        seen.add(item_key)
        payload.pop("itemKey", None)
        normalized.append((item_key, json.dumps(payload, ensure_ascii=False, separators=(",", ":"))))
    if not normalized:
        return 0
    initialize_bulk_job_schema(database)
    with connect_database(database) as conn:
        conn.execute("BEGIN IMMEDIATE")
        job = conn.execute(
            "SELECT campaignType FROM ebayBulkJobs WHERE id=?",
            (job_id,),
        ).fetchone()
        if not job:
            raise LookupError("bulk job not found")
        if str(job[0] or "") != "title_powerup":
            raise ValueError("items can only be appended to a title powerup campaign")
        next_ordinal = int(conn.execute(
            "SELECT COALESCE(MAX(ordinal), -1) + 1 FROM ebayBulkJobItems WHERE jobId=?",
            (job_id,),
        ).fetchone()[0])
        inserted = 0
        for item_key, payload_json in normalized:
            cursor = conn.execute(
                """
                INSERT OR IGNORE INTO ebayBulkJobItems
                    (jobId, ordinal, itemKey, payloadJson, status, stage, created, updated)
                VALUES (?, ?, ?, ?, 'queued', 'queued', ?, ?)
                """,
                (job_id, next_ordinal + inserted, item_key, payload_json, timestamp, timestamp),
            )
            inserted += int(cursor.rowcount > 0)
        if inserted:
            _event(
                conn,
                job_id,
                "campaign_refilled",
                timestamp,
                message=f"{inserted} newly eligible items",
            )
            _refresh_job(conn, job_id, timestamp)
    return inserted


def adopt_completed_title_optimizations(
    job_id: int,
    *,
    now: int | None = None,
    database: str | Path = DATABASE,
) -> int:
    """Adopt durable title successes into a promoted/refilled campaign.

    A legacy batch can be promoted after part of the catalogue was already
    processed by earlier batches. Those successes live in
    ebayListingTitleOptimizations and must not be replayed. Active leases are
    deliberately preserved so a browser already working on an item can finish
    normally.
    """

    timestamp = int(time.time()) if now is None else int(now)
    initialize_bulk_job_schema(database)
    with connect_database(database) as conn:
        conn.execute("BEGIN IMMEDIATE")
        job = conn.execute(
            "SELECT shopId, campaignType, campaignStartedAt FROM ebayBulkJobs WHERE id=?",
            (job_id,),
        ).fetchone()
        if not job:
            raise LookupError("bulk job not found")
        if str(job[1] or "") != "title_powerup":
            raise ValueError("durable title successes require a title powerup campaign")
        optimized_since = int(job[2] or 0)
        cursor = conn.execute(
            """
            UPDATE ebayBulkJobItems AS item
            SET status='succeeded', stage='adopted',
                completedAt=COALESCE((
                    SELECT optimization.optimizedAt
                    FROM ebayListingTitleOptimizations AS optimization
                    WHERE optimization.shopId=?
                      AND optimization.ebayId=item.itemKey
                      AND optimization.optimizedAt>=?
                ), ?),
                nextAttemptAt=NULL, leaseOwner=NULL, leaseExpiresAt=NULL,
                correlationId=NULL, lastErrorCode=NULL, lastErrorScope=NULL,
                lastErrorMessage=NULL, updated=?
            WHERE item.jobId=?
              AND item.status NOT IN ('succeeded', 'leased')
              AND EXISTS (
                  SELECT 1
                  FROM ebayListingTitleOptimizations AS optimization
                  WHERE optimization.shopId=?
                    AND optimization.ebayId=item.itemKey
                    AND optimization.optimizedAt>=?
              )
            """,
            (
                int(job[0]), optimized_since, timestamp, timestamp, job_id,
                int(job[0]), optimized_since,
            ),
        )
        adopted = int(cursor.rowcount)
        if adopted:
            _event(
                conn,
                job_id,
                "campaign_history_adopted",
                timestamp,
                message=f"{adopted} previously optimized items adopted",
            )
            _refresh_job(conn, job_id, timestamp)
    return adopted


def claim_bulk_item(
    job_id: int,
    worker_id: str,
    *,
    lease_seconds: int = 900,
    now: int | None = None,
    database: str | Path = DATABASE,
) -> ClaimedBulkItem | None:
    if not str(worker_id).strip():
        raise ValueError("worker_id is required")
    timestamp = int(time.time()) if now is None else int(now)
    lease_until = timestamp + max(30, int(lease_seconds))
    initialize_bulk_job_schema(database)
    with connect_database(database) as conn:
        conn.execute("BEGIN IMMEDIATE")
        job = conn.execute("SELECT status FROM ebayBulkJobs WHERE id=?", (job_id,)).fetchone()
        if not job:
            raise LookupError("bulk job not found")
        if str(job[0]) in {"blocked", "cancelled", "completed", "completed_with_errors"}:
            return None
        row = conn.execute(
            """
            SELECT id, itemKey, payloadJson, stage, attemptCount
            FROM ebayBulkJobItems
            WHERE jobId=? AND (
                status='queued'
                OR (status='retry_wait' AND nextAttemptAt <= ?)
                OR (status='leased' AND leaseExpiresAt <= ?)
            )
            ORDER BY ordinal LIMIT 1
            """,
            (job_id, timestamp, timestamp),
        ).fetchone()
        if not row:
            _refresh_job(conn, job_id, timestamp)
            return None
        item_id, item_key, payload_json, stage, attempts = row
        correlation_id = uuid.uuid4().hex
        conn.execute(
            """
            UPDATE ebayBulkJobItems
            SET status='leased', attemptCount=attemptCount+1, nextAttemptAt=NULL,
                leaseOwner=?, leaseExpiresAt=?, correlationId=?, updated=?
            WHERE id=?
            """,
            (str(worker_id).strip(), lease_until, correlation_id, timestamp, item_id),
        )
        conn.execute(
            "UPDATE ebayBulkJobs SET status='running', blockerCode=NULL, blockerMessage=NULL, updated=? WHERE id=?",
            (timestamp, job_id),
        )
        _event(conn, job_id, "item_claimed", timestamp, item_id=item_id,
               correlation_id=correlation_id, stage=stage)
    return ClaimedBulkItem(
        id=int(item_id), job_id=job_id, item_key=str(item_key), payload=json.loads(payload_json),
        stage=str(stage), attempt_count=int(attempts) + 1, correlation_id=correlation_id,
        lease_expires_at=lease_until,
    )


def heartbeat_bulk_item(
    item_id: int,
    worker_id: str,
    correlation_id: str,
    *,
    stage: str | None = None,
    lease_seconds: int = 900,
    now: int | None = None,
    database: str | Path = DATABASE,
) -> bool:
    timestamp = int(time.time()) if now is None else int(now)
    with connect_database(database) as conn:
        cursor = conn.execute(
            """
            UPDATE ebayBulkJobItems SET leaseExpiresAt=?, stage=COALESCE(?, stage), updated=?
            WHERE id=? AND status='leased' AND leaseOwner=? AND correlationId=?
            """,
            (timestamp + max(30, int(lease_seconds)), stage, timestamp, item_id, worker_id, correlation_id),
        )
    return cursor.rowcount == 1


def record_bulk_item_event(
    item_id: int,
    worker_id: str,
    correlation_id: str,
    event_type: str,
    *,
    stage: str | None = None,
    message: str | None = None,
    duration_ms: int | None = None,
    now: int | None = None,
    database: str | Path = DATABASE,
) -> None:
    """Persist one intermediate worker event while its item lease is valid."""

    normalized_type = str(event_type or "").strip()
    if normalized_type not in {
        "capture_attempt_started",
        "capture_page_ready",
        "capture_attempt_failed",
        "capture_attempt_succeeded",
        "capture_run_coalesced",
    }:
        raise ValueError("unsupported bulk audit event type")
    timestamp = int(time.time()) if now is None else int(now)
    safe_message = str(message or "")[:1000] or None
    with connect_database(database) as conn:
        conn.execute("BEGIN IMMEDIATE")
        job_id = _owned_job_id(conn, item_id, worker_id, correlation_id)
        _event(
            conn,
            job_id,
            normalized_type,
            timestamp,
            item_id=item_id,
            correlation_id=correlation_id,
            stage=str(stage or "")[:100] or None,
            duration_ms=duration_ms,
            message=safe_message,
        )


def list_bulk_job_events(
    job_id: int,
    *,
    limit: int = 200,
    database: str | Path = DATABASE,
) -> list[dict]:
    count = min(1000, max(1, int(limit)))
    initialize_bulk_job_schema(database)
    with connect_database(database) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM ebayBulkJobEvents WHERE jobId=? ORDER BY id DESC LIMIT ?",
            (job_id, count),
        ).fetchall()
    return [
        {
            "id": int(row["id"]),
            "jobId": int(row["jobId"]),
            "itemId": row["itemId"],
            "correlationId": row["correlationId"],
            "eventType": row["eventType"],
            "stage": row["stage"],
            "durationMs": row["durationMs"],
            "errorCode": row["errorCode"],
            "errorScope": row["errorScope"],
            "message": row["message"],
            "created": int(row["created"]),
        }
        for row in reversed(rows)
    ]


def complete_bulk_item(
    item_id: int,
    worker_id: str,
    correlation_id: str,
    *,
    status: str = "succeeded",
    stage: str = "completed",
    duration_ms: int | None = None,
    title_optimized: bool = False,
    include_items: bool = True,
    now: int | None = None,
    database: str | Path = DATABASE,
) -> dict:
    if status not in {"succeeded", "skipped"}:
        raise ValueError("completion status must be succeeded or skipped")
    timestamp = int(time.time()) if now is None else int(now)
    with connect_database(database) as conn:
        conn.execute("BEGIN IMMEDIATE")
        job_id = _owned_job_id(conn, item_id, worker_id, correlation_id)
        item_key, shop_id, campaign_type = conn.execute(
            """
            SELECT item.itemKey, job.shopId, job.campaignType
            FROM ebayBulkJobItems item JOIN ebayBulkJobs job ON job.id=item.jobId
            WHERE item.id=?
            """,
            (item_id,),
        ).fetchone()
        conn.execute(
            """
            UPDATE ebayBulkJobItems SET status=?, stage=?, leaseOwner=NULL,
                leaseExpiresAt=NULL, completedAt=?, lastDurationMs=?, lastErrorCode=NULL,
                lastErrorScope=NULL, lastErrorMessage=NULL, updated=? WHERE id=?
            """,
            (status, stage, timestamp, duration_ms, timestamp, item_id),
        )
        _event(conn, job_id, f"item_{status}", timestamp, item_id=item_id,
               correlation_id=correlation_id, stage=stage, duration_ms=duration_ms)
        if status == "succeeded" and (title_optimized or campaign_type == "title_powerup"):
            conn.execute(
                """
                INSERT INTO ebayListingTitleOptimizations
                    (shopId, ebayId, optimizedAt, jobId, itemId, source)
                VALUES (?, ?, ?, ?, ?, 'bulk_title_powerup')
                ON CONFLICT(shopId, ebayId) DO UPDATE SET
                    optimizedAt=excluded.optimizedAt, jobId=excluded.jobId,
                    itemId=excluded.itemId, source=excluded.source
                """,
                (int(shop_id), str(item_key), timestamp, job_id, item_id),
            )
        _refresh_job(conn, job_id, timestamp)
    return get_bulk_job(job_id, include_items=include_items, database=database)


def fail_bulk_item(
    item_id: int,
    worker_id: str,
    correlation_id: str,
    decision: ErrorDecision,
    *,
    message: str,
    stage: str,
    duration_ms: int | None = None,
    retry_after_seconds: int | None = None,
    include_items: bool = True,
    now: int | None = None,
    database: str | Path = DATABASE,
) -> dict:
    timestamp = int(time.time()) if now is None else int(now)
    safe_message = str(message)[:1000]
    with connect_database(database) as conn:
        conn.execute("BEGIN IMMEDIATE")
        job_id = _owned_job_id(conn, item_id, worker_id, correlation_id)
        attempt_count = int(conn.execute(
            "SELECT attemptCount FROM ebayBulkJobItems WHERE id=?", (item_id,)
        ).fetchone()[0])
        delay = decision.delay_for_attempt(attempt_count)
        if delay is not None and retry_after_seconds is not None:
            delay = max(delay, max(0, int(retry_after_seconds)))
        if decision.scope is ErrorScope.GLOBAL or decision.action is ErrorAction.BLOCK_JOB:
            item_status, next_attempt = "retry_wait", None
            job_status = "blocked"
        elif delay is not None:
            item_status, next_attempt = "retry_wait", timestamp + delay
            job_status = "running"
        elif decision.action is ErrorAction.NEEDS_ACTION:
            item_status, next_attempt = "needs_action", None
            job_status = "running"
        else:
            item_status, next_attempt = "failed", None
            job_status = "running"
        conn.execute(
            """
            UPDATE ebayBulkJobItems SET status=?, stage=?, nextAttemptAt=?, leaseOwner=NULL,
                leaseExpiresAt=NULL, lastErrorCode=?, lastErrorScope=?, lastErrorMessage=?,
                lastDurationMs=?, completedAt=CASE WHEN ? IN ('failed','needs_action') THEN ? ELSE NULL END,
                updated=? WHERE id=?
            """,
            (item_status, stage, next_attempt, decision.code, decision.scope.value, safe_message,
             duration_ms, item_status, timestamp, timestamp, item_id),
        )
        if job_status == "blocked":
            conn.execute(
                "UPDATE ebayBulkJobs SET status='blocked', blockerCode=?, blockerMessage=?, updated=? WHERE id=?",
                (decision.code, safe_message, timestamp, job_id),
            )
        _event(conn, job_id, "item_failed", timestamp, item_id=item_id,
               correlation_id=correlation_id, stage=stage, duration_ms=duration_ms,
               error_code=decision.code, error_scope=decision.scope.value, message=safe_message)
        if job_status != "blocked":
            _refresh_job(conn, job_id, timestamp)
    result = get_bulk_job(job_id, include_items=include_items, database=database)
    result["itemDisposition"] = item_status
    result["nextAttemptAt"] = next_attempt
    return result


def retry_failed_items(job_id: int, *, now: int | None = None, database: str | Path = DATABASE) -> dict:
    timestamp = int(time.time()) if now is None else int(now)
    initialize_bulk_job_schema(database)
    with connect_database(database) as conn:
        conn.execute("BEGIN IMMEDIATE")
        if not conn.execute("SELECT 1 FROM ebayBulkJobs WHERE id=?", (job_id,)).fetchone():
            raise LookupError("bulk job not found")
        conn.execute(
            """
            UPDATE ebayBulkJobItems SET status='queued', nextAttemptAt=NULL, completedAt=NULL,
                leaseOwner=NULL, leaseExpiresAt=NULL, updated=?
            WHERE jobId=? AND (
                status IN ('failed', 'needs_action')
                OR (status='retry_wait' AND nextAttemptAt IS NULL)
            )
            """,
            (timestamp, job_id),
        )
        conn.execute(
            "UPDATE ebayBulkJobs SET status='queued', blockerCode=NULL, blockerMessage=NULL, completedAt=NULL, updated=? WHERE id=?",
            (timestamp, job_id),
        )
        _event(conn, job_id, "failed_items_requeued", timestamp)
        _refresh_job(conn, job_id, timestamp)
    return get_bulk_job(job_id, database=database)


def retry_bulk_item(
    item_id: int,
    *,
    now: int | None = None,
    database: str | Path = DATABASE,
) -> dict:
    """Requeue one operator-failed item without replaying the rest of its job."""

    timestamp = int(time.time()) if now is None else int(now)
    initialize_bulk_job_schema(database)
    with connect_database(database) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            """
            SELECT item.jobId, item.status, job.status
            FROM ebayBulkJobItems item
            JOIN ebayBulkJobs job ON job.id = item.jobId
            WHERE item.id = ?
            """,
            (item_id,),
        ).fetchone()
        if not row:
            raise LookupError("bulk item not found")
        job_id, item_status, job_status = int(row[0]), str(row[1]), str(row[2])
        if job_status == "blocked":
            raise ValueError("a globally blocked bulk job cannot retry one item")
        if item_status not in {"failed", "needs_action", "retry_wait"}:
            raise ValueError("bulk item is not waiting for a retry")
        conn.execute(
            """
            UPDATE ebayBulkJobItems SET status='queued', stage='queued',
                nextAttemptAt=NULL, completedAt=NULL, leaseOwner=NULL,
                leaseExpiresAt=NULL, correlationId=NULL, lastErrorCode=NULL,
                lastErrorScope=NULL, lastErrorMessage=NULL, lastDurationMs=NULL,
                updated=? WHERE id=?
            """,
            (timestamp, item_id),
        )
        conn.execute(
            """
            UPDATE ebayBulkJobs SET status='queued', completedAt=NULL, updated=?
            WHERE id=?
            """,
            (timestamp, job_id),
        )
        _event(
            conn,
            job_id,
            "item_requeued",
            timestamp,
            item_id=item_id,
            stage="queued",
            message="operator retried this item",
        )
        _refresh_job(conn, job_id, timestamp)
    return get_bulk_job(job_id, database=database)


def get_bulk_job(job_id: int, *, include_items: bool = True, database: str | Path = DATABASE) -> dict:
    initialize_bulk_job_schema(database)
    with connect_database(database) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM ebayBulkJobs WHERE id=?", (job_id,)).fetchone()
        if not row:
            raise LookupError("bulk job not found")
        items = conn.execute(
            "SELECT * FROM ebayBulkJobItems WHERE jobId=? ORDER BY ordinal", (job_id,)
        ).fetchall() if include_items else []
        status_counts = dict(conn.execute(
            "SELECT status, COUNT(*) FROM ebayBulkJobItems WHERE jobId=? GROUP BY status", (job_id,)
        ).fetchall())
        next_retry = conn.execute(
            "SELECT MIN(nextAttemptAt) FROM ebayBulkJobItems WHERE jobId=? AND status='retry_wait'",
            (job_id,),
        ).fetchone()[0]
    success_rate = round(int(row["succeededCount"]) * 100 / int(row["totalCount"]), 2)
    terminal = row["status"] in {"completed", "completed_with_errors"}
    kpi_status = "pending"
    if terminal:
        kpi_status = "alert" if success_rate < 93 else ("below_target" if success_rate < 97 else "target")
    result = {
        "id": int(row["id"]), "shopId": int(row["shopId"]), "kind": row["kind"],
        "status": row["status"], "totalCount": int(row["totalCount"]),
        "succeededCount": int(row["succeededCount"]), "failedCount": int(row["failedCount"]),
        "skippedCount": int(row["skippedCount"]), "needsActionCount": int(row["needsActionCount"]),
        "blockerCode": row["blockerCode"], "blockerMessage": row["blockerMessage"],
        "campaignType": row["campaignType"],
        "campaignStartedAt": row["campaignStartedAt"],
        "campaignCriteria": json.loads(row["campaignCriteriaJson"] or "{}"),
        "queuedCount": int(status_counts.get("queued", 0)),
        "leasedCount": int(status_counts.get("leased", 0)),
        "retryWaitCount": int(status_counts.get("retry_wait", 0)),
        "remainingCount": sum(int(status_counts.get(value, 0)) for value in ("queued", "leased", "retry_wait")),
        "nextRetryAt": next_retry,
        "successRate": success_rate, "kpiStatus": kpi_status,
    }
    if include_items:
        result["items"] = [_item_dict(item) for item in items]
    return result


def _item_dict(row) -> dict:
    return {
        "id": int(row["id"]), "itemKey": row["itemKey"], "payload": json.loads(row["payloadJson"]),
        "status": row["status"], "stage": row["stage"], "attemptCount": int(row["attemptCount"]),
        "nextAttemptAt": row["nextAttemptAt"], "correlationId": row["correlationId"],
        "lastErrorCode": row["lastErrorCode"], "lastErrorScope": row["lastErrorScope"],
        "lastErrorMessage": row["lastErrorMessage"], "lastDurationMs": row["lastDurationMs"],
    }


def _owned_job_id(conn, item_id: int, worker_id: str, correlation_id: str) -> int:
    row = conn.execute(
        "SELECT jobId FROM ebayBulkJobItems WHERE id=? AND status='leased' AND leaseOwner=? AND correlationId=?",
        (item_id, worker_id, correlation_id),
    ).fetchone()
    if not row:
        raise PermissionError("bulk item lease is no longer owned by this worker")
    return int(row[0])


def _refresh_job(conn, job_id: int, timestamp: int) -> None:
    counts = dict(conn.execute(
        "SELECT status, COUNT(*) FROM ebayBulkJobItems WHERE jobId=? GROUP BY status", (job_id,)
    ).fetchall())
    total = sum(int(value) for value in counts.values())
    terminal = sum(int(counts.get(status, 0)) for status in TERMINAL_ITEM_STATUSES)
    current = conn.execute("SELECT status FROM ebayBulkJobs WHERE id=?", (job_id,)).fetchone()
    if current and current[0] == "blocked":
        status, completed_at = "blocked", None
    elif terminal == total:
        errors = int(counts.get("failed", 0)) + int(counts.get("needs_action", 0))
        status = "completed_with_errors" if errors else "completed"
        completed_at = timestamp
    elif int(counts.get("leased", 0)):
        status, completed_at = "running", None
    else:
        status, completed_at = "queued", None
    conn.execute(
        """
        UPDATE ebayBulkJobs SET status=?, totalCount=?, succeededCount=?, failedCount=?, skippedCount=?,
            needsActionCount=?, completedAt=?, updated=? WHERE id=?
        """,
        (status, total, int(counts.get("succeeded", 0)), int(counts.get("failed", 0)),
         int(counts.get("skipped", 0)), int(counts.get("needs_action", 0)),
         completed_at, timestamp, job_id),
    )


def _event(
    conn, job_id: int, event_type: str, timestamp: int, *, item_id: int | None = None,
    correlation_id: str | None = None, stage: str | None = None,
    duration_ms: int | None = None, error_code: str | None = None,
    error_scope: str | None = None, message: str | None = None,
) -> None:
    conn.execute(
        """
        INSERT INTO ebayBulkJobEvents
        (jobId, itemId, correlationId, eventType, stage, durationMs, errorCode, errorScope, message, created)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (job_id, item_id, correlation_id, event_type, stage, duration_ms,
         error_code, error_scope, message, timestamp),
    )
