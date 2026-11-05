from __future__ import annotations

import json
import time
from pathlib import Path

from projects.seller_workspace.core.database import DATABASE, connect_database
from projects.seller_workspace.services.marketplaces.operations import transition_operation
from projects.seller_workspace.services.onbuy.schema import initialize_onbuy_schema


def register_remote_queue(
    operation_id: str,
    queue_id: str,
    *,
    shop_id: int,
    environment: str,
    now: int | None = None,
    database: str | Path = DATABASE,
) -> None:
    """Persist a confirmed queue ID before any later polling attempt."""

    if not str(queue_id).strip():
        raise ValueError("OnBuy queue ID is required")
    initialize_onbuy_schema(database)
    timestamp = int(time.time()) if now is None else int(now)
    with connect_database(database) as conn:
        conn.execute(
            """INSERT INTO onbuyQueueStates (
                   queueId, operationId, shopId, environment, remoteStatus,
                   lastCheckedAt, created, updated
               ) VALUES (?, ?, ?, ?, 'pending', NULL, ?, ?)
               ON CONFLICT(queueId) DO UPDATE SET
                   operationId=excluded.operationId, shopId=excluded.shopId,
                   environment=excluded.environment, updated=excluded.updated""",
            (str(queue_id), operation_id, int(shop_id), environment.lower(), timestamp, timestamp),
        )
    transition_operation(
        operation_id,
        "waiting_remote",
        event_type="onbuy_queue_registered",
        remote_queue_id=str(queue_id),
        details={"queueId": str(queue_id)},
        now=timestamp,
        database=database,
    )


def reconcile_queue_payload(
    payload: object,
    *,
    now: int | None = None,
    database: str | Path = DATABASE,
) -> dict:
    """Apply a queue read without treating an unknown response as success."""

    initialize_onbuy_schema(database)
    timestamp = int(time.time()) if now is None else int(now)
    items = _queue_items(payload)
    counts = {"pending": 0, "succeeded": 0, "partial": 0, "failed": 0, "uncertain": 0}
    for item in items:
        queue_id = str(item.get("queue_id") or item.get("queueId") or item.get("id") or "").strip()
        if not queue_id:
            counts["uncertain"] += 1
            continue
        classification, error_count = _classification(item)
        with connect_database(database) as conn:
            row = conn.execute(
                """SELECT queue.operationId, operation.status
                   FROM onbuyQueueStates queue
                   JOIN marketplaceOperations operation ON operation.id=queue.operationId
                   WHERE queue.queueId=?""",
                (queue_id,),
            ).fetchone()
            if row is None:
                counts["uncertain"] += 1
                continue
            operation_id, operation_status = str(row[0]), str(row[1])
            safe_result = {
                "classification": classification,
                "errorCount": error_count,
                "resultCount": _result_count(item),
            }
            conn.execute(
                """UPDATE onbuyQueueStates
                   SET remoteStatus=?, resultJson=?, lastCheckedAt=?,
                       terminalAt=?, updated=? WHERE queueId=?""",
                (
                    str(item.get("status") or classification).lower(),
                    json.dumps(safe_result, separators=(",", ":")),
                    timestamp,
                    timestamp if classification != "pending" else None,
                    timestamp,
                    queue_id,
                ),
            )
        if operation_status in {"succeeded", "failed", "cancelled"}:
            counts[classification if classification in counts else "uncertain"] += 1
            continue
        if classification == "pending":
            counts["pending"] += 1
            continue
        if classification == "succeeded":
            target, event, code = "succeeded", "onbuy_queue_succeeded", None
        elif classification == "partial":
            target, event, code = "needs_review", "onbuy_queue_partially_succeeded", "PARTIAL_SUCCESS"
        elif classification == "failed":
            target, event, code = "failed", "onbuy_queue_failed", "REMOTE_QUEUE_FAILED"
        else:
            target, event, code = "uncertain", "onbuy_queue_uncertain", "UNKNOWN_QUEUE_STATUS"
        transition_operation(
            operation_id,
            target,
            event_type=event,
            error_code=code,
            error_message=(f"OnBuy queue returned {error_count} error(s)" if error_count else None),
            remote_queue_id=queue_id,
            details={"queueId": queue_id, "resultCount": _result_count(item), "errorCount": error_count},
            now=timestamp,
            database=database,
        )
        counts[classification] += 1
    return {"received": len(items), **counts}


def _queue_items(payload: object) -> tuple[dict, ...]:
    if not isinstance(payload, dict):
        return ()
    values = payload.get("results")
    if not isinstance(values, list):
        values = payload.get("queues")
    if not isinstance(values, list):
        return ()
    return tuple(item for item in values if isinstance(item, dict))


def _classification(item: dict) -> tuple[str, int]:
    status = str(item.get("status") or "").strip().lower()
    errors = item.get("errors")
    error_count = len(errors) if isinstance(errors, list) else (1 if errors else 0)
    if status in {"pending", "queued", "processing", "in_progress"}:
        return "pending", error_count
    if status in {"success", "succeeded", "completed", "complete"}:
        return ("partial" if error_count else "succeeded"), error_count
    if status in {"failed", "failure", "error"}:
        return "failed", max(1, error_count)
    return "uncertain", error_count


def _result_count(item: dict) -> int:
    results = item.get("results")
    return len(results) if isinstance(results, list) else 0
