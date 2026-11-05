from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from projects.seller_workspace.core.database import DATABASE, connect_database
from projects.seller_workspace.services.marketplaces.schema import initialize_marketplace_schema

TERMINAL_STATES = frozenset({"succeeded", "failed", "cancelled"})
_TRANSITIONS = {
    "queued": {"running", "cancelled"},
    "running": {"waiting_remote", "retry_wait", "needs_review", "succeeded", "failed", "uncertain"},
    "waiting_remote": {"running", "retry_wait", "needs_review", "succeeded", "failed", "uncertain"},
    "retry_wait": {"running", "cancelled"},
    "needs_review": {"queued", "cancelled"},
    "uncertain": {"waiting_remote", "needs_review", "succeeded", "failed"},
    "succeeded": set(),
    "failed": set(),
    "cancelled": set(),
}


@dataclass(frozen=True)
class ClaimedOperation:
    operation_id: str
    shop_id: int
    product_id: int | None
    listing_id: int | None
    marketplace: str
    market_code: str
    environment: str
    seller_sku: str | None
    operation_type: str
    lane: str
    attempt_count: int
    worker_id: str
    correlation_id: str
    lease_expires_at: int


def claim_operation(
    marketplace: str,
    environment: str,
    worker_id: str,
    *,
    lease_seconds: int = 300,
    now: int | None = None,
    database: str | Path = DATABASE,
) -> ClaimedOperation | None:
    if not str(worker_id).strip():
        raise ValueError("worker_id is required")
    initialize_marketplace_schema(database)
    timestamp = int(time.time()) if now is None else int(now)
    lease_until = timestamp + max(30, int(lease_seconds))
    correlation_id = uuid.uuid4().hex
    with connect_database(database) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            """
            SELECT id, shopId, productId, listingId, marketplace, marketCode,
                   environment, sellerSku, operationType, lane, attemptCount
            FROM marketplaceOperations
            WHERE marketplace=? AND environment=? AND (
                status='queued'
                OR (status='retry_wait' AND COALESCE(nextAttemptAt, 0) <= ?)
                OR (status='running' AND COALESCE(leaseExpiresAt, 0) <= ?)
            )
            ORDER BY CASE lane WHEN 'NEW_PRODUCT' THEN 0 WHEN 'DISCOVERY' THEN 1
                               WHEN 'EXISTING_PRODUCT' THEN 2 ELSE 3 END,
                     created, id
            LIMIT 1
            """,
            (marketplace.upper(), environment.lower(), timestamp, timestamp),
        ).fetchone()
        if row is None:
            return None
        operation_id = str(row[0])
        conn.execute(
            """UPDATE marketplaceOperations
               SET status='running', attemptCount=attemptCount+1,
                   nextAttemptAt=NULL, leaseOwner=?, leaseExpiresAt=?,
                   correlationId=?, updated=? WHERE id=?""",
            (worker_id, lease_until, correlation_id, timestamp, operation_id),
        )
        _event(
            conn, operation_id, "claimed", timestamp, from_status=None,
            to_status="running", attempt=int(row[10]) + 1,
            details={"workerId": worker_id, "leaseExpiresAt": lease_until},
        )
    return ClaimedOperation(
        operation_id=operation_id,
        shop_id=int(row[1]),
        product_id=int(row[2]) if row[2] is not None else None,
        listing_id=int(row[3]) if row[3] is not None else None,
        marketplace=str(row[4]),
        market_code=str(row[5]),
        environment=str(row[6]),
        seller_sku=str(row[7]) if row[7] is not None else None,
        operation_type=str(row[8]),
        lane=str(row[9]),
        attempt_count=int(row[10]) + 1,
        worker_id=str(worker_id),
        correlation_id=correlation_id,
        lease_expires_at=lease_until,
    )


def heartbeat(
    claimed: ClaimedOperation,
    *,
    lease_seconds: int = 300,
    now: int | None = None,
    database: str | Path = DATABASE,
) -> bool:
    timestamp = int(time.time()) if now is None else int(now)
    with connect_database(database) as conn:
        cursor = conn.execute(
            """UPDATE marketplaceOperations SET leaseExpiresAt=?, updated=?
               WHERE id=? AND status='running' AND leaseOwner=? AND correlationId=?""",
            (
                timestamp + max(30, int(lease_seconds)), timestamp, claimed.operation_id,
                claimed.worker_id, claimed.correlation_id,
            ),
        )
    return cursor.rowcount == 1


def transition_operation(
    operation_id: str,
    to_status: str,
    *,
    event_type: str,
    error_code: str | None = None,
    error_message: str | None = None,
    remote_id: str | None = None,
    remote_queue_id: str | None = None,
    next_attempt_at: int | None = None,
    details: dict | None = None,
    claimed: ClaimedOperation | None = None,
    now: int | None = None,
    database: str | Path = DATABASE,
) -> None:
    if to_status not in _TRANSITIONS:
        raise ValueError("unsupported marketplace operation status")
    initialize_marketplace_schema(database)
    timestamp = int(time.time()) if now is None else int(now)
    with connect_database(database) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT status, attemptCount, leaseOwner, correlationId FROM marketplaceOperations WHERE id=?",
            (operation_id,),
        ).fetchone()
        if row is None:
            raise LookupError("marketplace operation not found")
        from_status = str(row[0])
        if to_status not in _TRANSITIONS[from_status]:
            raise ValueError(f"invalid marketplace operation transition {from_status} -> {to_status}")
        if claimed is not None and (
            str(row[2] or "") != claimed.worker_id
            or str(row[3] or "") != claimed.correlation_id
        ):
            raise RuntimeError("marketplace operation lease is no longer owned")
        completed = timestamp if to_status in TERMINAL_STATES else None
        conn.execute(
            """UPDATE marketplaceOperations
               SET status=?, nextAttemptAt=?, leaseOwner=NULL, leaseExpiresAt=NULL,
                   correlationId=NULL, remoteId=COALESCE(?, remoteId),
                   remoteQueueId=COALESCE(?, remoteQueueId),
                   lastErrorCode=?, lastErrorMessage=?, updated=?, completedAt=?
               WHERE id=?""",
            (
                to_status, next_attempt_at, remote_id, remote_queue_id,
                error_code, error_message, timestamp, completed, operation_id,
            ),
        )
        _event(
            conn, operation_id, event_type, timestamp, from_status=from_status,
            to_status=to_status, attempt=int(row[1]), remote_queue_id=remote_queue_id,
            error_code=error_code, message=error_message, details=details,
        )


def schedule_retry(
    claimed: ClaimedOperation,
    *,
    error_code: str,
    error_message: str,
    now: int | None = None,
    database: str | Path = DATABASE,
) -> int:
    timestamp = int(time.time()) if now is None else int(now)
    delay = min(3600, 15 * (2 ** max(0, claimed.attempt_count - 1)))
    retry_at = timestamp + delay
    transition_operation(
        claimed.operation_id,
        "retry_wait",
        event_type="retry_scheduled",
        error_code=error_code,
        error_message=error_message,
        next_attempt_at=retry_at,
        details={"delaySeconds": delay},
        claimed=claimed,
        now=timestamp,
        database=database,
    )
    return retry_at


def _event(
    conn,
    operation_id: str,
    event_type: str,
    created: int,
    *,
    from_status: str | None,
    to_status: str | None,
    attempt: int | None = None,
    remote_request_id: str | None = None,
    remote_queue_id: str | None = None,
    error_code: str | None = None,
    message: str | None = None,
    details: dict | None = None,
) -> None:
    conn.execute(
        """INSERT INTO marketplaceOperationEvents (
               operationId, eventType, fromStatus, toStatus, attempt,
               remoteRequestId, remoteQueueId, errorCode, message, detailsJson, created
           ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            operation_id, event_type, from_status, to_status, attempt,
            remote_request_id, remote_queue_id, error_code, message,
            json.dumps(details or {}, separators=(",", ":")), int(created),
        ),
    )

