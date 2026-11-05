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
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_ebayBulkJobs_request "
            "ON ebayBulkJobs(shopId, requestKey) WHERE requestKey IS NOT NULL"
        )


def create_bulk_job(
    shop_id: int,
    kind: str,
    items: Iterable[Mapping],
    *,
    request_key: str | None = None,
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
    with connect_database(database) as conn:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.execute(
            "INSERT INTO ebayBulkJobs (shopId, kind, requestKey, status, totalCount, created, updated) "
            "VALUES (?, ?, ?, 'queued', ?, ?, ?)",
            (shop_id, kind, normalized_request_key, len(normalized), timestamp, timestamp),
        )
        job_id = int(cursor.lastrowid)
        conn.executemany(
            "INSERT INTO ebayBulkJobItems "
            "(jobId, ordinal, itemKey, payloadJson, created, updated) VALUES (?, ?, ?, ?, ?, ?)",
            ((job_id, ordinal, key, payload, timestamp, timestamp)
             for ordinal, (key, payload) in enumerate(normalized)),
        )
        _event(conn, job_id, "job_created", timestamp, message=f"{len(normalized)} items")
    return get_bulk_job(job_id, database=database)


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
    now: int | None = None,
    database: str | Path = DATABASE,
) -> dict:
    if status not in {"succeeded", "skipped"}:
        raise ValueError("completion status must be succeeded or skipped")
    timestamp = int(time.time()) if now is None else int(now)
    with connect_database(database) as conn:
        conn.execute("BEGIN IMMEDIATE")
        job_id = _owned_job_id(conn, item_id, worker_id, correlation_id)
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
        _refresh_job(conn, job_id, timestamp)
    return get_bulk_job(job_id, database=database)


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
    result = get_bulk_job(job_id, database=database)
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


def get_bulk_job(job_id: int, *, database: str | Path = DATABASE) -> dict:
    initialize_bulk_job_schema(database)
    with connect_database(database) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM ebayBulkJobs WHERE id=?", (job_id,)).fetchone()
        if not row:
            raise LookupError("bulk job not found")
        items = conn.execute(
            "SELECT * FROM ebayBulkJobItems WHERE jobId=? ORDER BY ordinal", (job_id,)
        ).fetchall()
    success_rate = round(int(row["succeededCount"]) * 100 / int(row["totalCount"]), 2)
    terminal = row["status"] in {"completed", "completed_with_errors"}
    kpi_status = "pending"
    if terminal:
        kpi_status = "alert" if success_rate < 93 else ("below_target" if success_rate < 97 else "target")
    return {
        "id": int(row["id"]), "shopId": int(row["shopId"]), "kind": row["kind"],
        "status": row["status"], "totalCount": int(row["totalCount"]),
        "succeededCount": int(row["succeededCount"]), "failedCount": int(row["failedCount"]),
        "skippedCount": int(row["skippedCount"]), "needsActionCount": int(row["needsActionCount"]),
        "blockerCode": row["blockerCode"], "blockerMessage": row["blockerMessage"],
        "successRate": success_rate, "kpiStatus": kpi_status,
        "items": [_item_dict(item) for item in items],
    }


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
        UPDATE ebayBulkJobs SET status=?, succeededCount=?, failedCount=?, skippedCount=?,
            needsActionCount=?, completedAt=?, updated=? WHERE id=?
        """,
        (status, int(counts.get("succeeded", 0)), int(counts.get("failed", 0)),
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
