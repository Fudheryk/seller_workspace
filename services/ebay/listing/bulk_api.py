from __future__ import annotations
from projects.seller_workspace.core.database import connect_database

import hmac
from pathlib import Path

from flask import Blueprint, current_app, jsonify, request

from projects.seller_workspace.core.database import DATABASE, sqlite3
from projects.seller_workspace.services.ebay.listing.bulk_error_policy import classify_bulk_error
from projects.seller_workspace.services.ebay.listing.bulk_jobs import (
    claim_bulk_item,
    complete_bulk_item,
    create_bulk_job,
    fail_bulk_item,
    get_bulk_job,
    heartbeat_bulk_item,
    list_bulk_job_events,
    record_bulk_item_event,
    retry_bulk_item,
    retry_failed_items,
)


bulk_api = Blueprint("ebay_listing_bulk", __name__)
MAX_BULK_ITEMS = 100


def _database() -> str | Path:
    return current_app.config.get("EBAY_LISTING_DATABASE", DATABASE)


def _cors(response):
    response.headers["Access-Control-Allow-Origin"] = "*"
    response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    response.headers["Access-Control-Allow-Headers"] = "Authorization, Content-Type"
    response.headers["Access-Control-Max-Age"] = "600"
    return response


def _error(message: str, status: int):
    return _cors(jsonify({"ok": False, "error": message})), status


def _authorized_shop_id(value) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        shop_id = int(value)
    except (TypeError, ValueError):
        return None
    if shop_id <= 0:
        return None
    scheme, separator, supplied = request.headers.get("Authorization", "").partition(" ")
    if not separator or scheme.casefold() != "bearer" or not supplied.strip():
        return None
    try:
        with connect_database(_database()) as conn:
            row = conn.execute(
                "SELECT token FROM shopParameters WHERE shopId=? LIMIT 1", (shop_id,)
            ).fetchone()
    except sqlite3.OperationalError:
        return None
    expected = str(row[0]) if row and row[0] is not None else ""
    return shop_id if expected and hmac.compare_digest(expected, supplied.strip()) else None


def _payload():
    value = request.get_json(silent=True)
    return value if isinstance(value, dict) else None


def _job_for_shop(job_id: int, shop_id: int):
    try:
        job = get_bulk_job(job_id, database=_database())
    except LookupError:
        return None
    return job if job["shopId"] == shop_id else None


@bulk_api.route("/api/ebay/bulk-jobs", methods=["OPTIONS"])
@bulk_api.route("/api/ebay/bulk-jobs/<int:job_id>", methods=["OPTIONS"])
@bulk_api.route("/api/ebay/bulk-jobs/<int:job_id>/claim", methods=["OPTIONS"])
@bulk_api.route("/api/ebay/bulk-jobs/<int:job_id>/retry-failed", methods=["OPTIONS"])
@bulk_api.route("/api/ebay/bulk-jobs/<int:job_id>/events", methods=["OPTIONS"])
@bulk_api.route("/api/ebay/bulk-job-items/<int:item_id>/<action>", methods=["OPTIONS"])
def bulk_preflight(job_id=None, item_id=None, action=None):
    return _cors(current_app.response_class(status=204))


@bulk_api.route("/api/ebay/bulk-jobs", methods=["POST"])
def create_job():
    payload = _payload()
    if payload is None:
        return _error("a JSON object is required", 400)
    shop_id = _authorized_shop_id(payload.get("shopId"))
    if shop_id is None:
        return _error("invalid shop credentials", 401)
    items = payload.get("items")
    if not isinstance(items, list) or not items or len(items) > MAX_BULK_ITEMS:
        return _error(f"items must contain between 1 and {MAX_BULK_ITEMS} entries", 400)
    if not all(isinstance(item, dict) for item in items):
        return _error("every item must be a JSON object", 400)
    try:
        job = create_bulk_job(
            shop_id, str(payload.get("kind") or ""), items,
            request_key=payload.get("requestId"), database=_database(),
        )
    except ValueError as exc:
        return _error(str(exc), 400)
    return _cors(jsonify({"ok": True, "job": job})), 201


@bulk_api.route("/api/ebay/bulk-jobs/<int:job_id>", methods=["GET"])
def read_job(job_id: int):
    shop_id = _authorized_shop_id(request.args.get("shopId"))
    if shop_id is None:
        return _error("invalid shop credentials", 401)
    job = _job_for_shop(job_id, shop_id)
    if job is None:
        return _error("bulk job not found", 404)
    return _cors(jsonify({"ok": True, "job": job}))


@bulk_api.route("/api/ebay/bulk-jobs/<int:job_id>/claim", methods=["POST"])
def claim_item(job_id: int):
    payload = _payload()
    if payload is None:
        return _error("a JSON object is required", 400)
    shop_id = _authorized_shop_id(payload.get("shopId"))
    if shop_id is None:
        return _error("invalid shop credentials", 401)
    job = _job_for_shop(job_id, shop_id)
    if job is None:
        return _error("bulk job not found", 404)
    worker_id = str(payload.get("workerId") or "").strip()
    if not worker_id:
        return _error("workerId is required", 400)
    try:
        item = claim_bulk_item(job_id, worker_id, database=_database())
    except ValueError as exc:
        return _error(str(exc), 400)
    return _cors(jsonify({"ok": True, "item": item.to_dict() if item else None,
                          "job": get_bulk_job(job_id, database=_database())}))


def _owned_item_payload(item_id: int):
    payload = _payload()
    if payload is None:
        return None, None, _error("a JSON object is required", 400)
    shop_id = _authorized_shop_id(payload.get("shopId"))
    if shop_id is None:
        return None, None, _error("invalid shop credentials", 401)
    with connect_database(_database()) as conn:
        row = conn.execute(
            "SELECT jobId FROM ebayBulkJobItems WHERE id=?", (item_id,)
        ).fetchone()
    if not row or _job_for_shop(int(row[0]), shop_id) is None:
        return None, None, _error("bulk item not found", 404)
    return payload, shop_id, None


@bulk_api.route("/api/ebay/bulk-job-items/<int:item_id>/heartbeat", methods=["POST"])
def heartbeat_item(item_id: int):
    payload, _, error = _owned_item_payload(item_id)
    if error:
        return error
    ok = heartbeat_bulk_item(
        item_id, str(payload.get("workerId") or ""), str(payload.get("correlationId") or ""),
        stage=str(payload.get("stage") or "") or None, database=_database(),
    )
    if not ok:
        return _error("bulk item lease is no longer owned by this worker", 409)
    return _cors(jsonify({"ok": True}))


@bulk_api.route("/api/ebay/bulk-job-items/<int:item_id>/event", methods=["POST"])
def record_item_event(item_id: int):
    payload, _, error = _owned_item_payload(item_id)
    if error:
        return error
    try:
        record_bulk_item_event(
            item_id,
            str(payload.get("workerId") or ""),
            str(payload.get("correlationId") or ""),
            str(payload.get("eventType") or ""),
            stage=str(payload.get("stage") or "") or None,
            message=str(payload.get("message") or "") or None,
            duration_ms=payload.get("durationMs"),
            database=_database(),
        )
    except (ValueError, PermissionError) as exc:
        return _error(str(exc), 409)
    return _cors(jsonify({"ok": True}))


@bulk_api.route("/api/ebay/bulk-job-items/<int:item_id>/complete", methods=["POST"])
def complete_item(item_id: int):
    payload, _, error = _owned_item_payload(item_id)
    if error:
        return error
    try:
        job = complete_bulk_item(
            item_id, str(payload.get("workerId") or ""), str(payload.get("correlationId") or ""),
            status=str(payload.get("status") or "succeeded"),
            stage=str(payload.get("stage") or "completed"),
            duration_ms=payload.get("durationMs"), database=_database(),
        )
    except (ValueError, PermissionError) as exc:
        return _error(str(exc), 409)
    return _cors(jsonify({"ok": True, "job": job}))


@bulk_api.route("/api/ebay/bulk-job-items/<int:item_id>/fail", methods=["POST"])
def fail_item(item_id: int):
    payload, _, error = _owned_item_payload(item_id)
    if error:
        return error
    message = str(payload.get("message") or "processing failed")
    decision = classify_bulk_error(code=payload.get("code"), message=message)
    try:
        job = fail_bulk_item(
            item_id, str(payload.get("workerId") or ""), str(payload.get("correlationId") or ""),
            decision, message=message, stage=str(payload.get("stage") or "unknown"),
            duration_ms=payload.get("durationMs"), retry_after_seconds=payload.get("retryAfterSeconds"),
            database=_database(),
        )
    except (ValueError, PermissionError) as exc:
        return _error(str(exc), 409)
    return _cors(jsonify({"ok": True, "decision": {
        "code": decision.code, "scope": decision.scope.value, "action": decision.action.value,
    }, "job": job}))


@bulk_api.route("/api/ebay/bulk-jobs/<int:job_id>/retry-failed", methods=["POST"])
def retry_job_failures(job_id: int):
    payload = _payload()
    if payload is None:
        return _error("a JSON object is required", 400)
    shop_id = _authorized_shop_id(payload.get("shopId"))
    if shop_id is None:
        return _error("invalid shop credentials", 401)
    if _job_for_shop(job_id, shop_id) is None:
        return _error("bulk job not found", 404)
    return _cors(jsonify({"ok": True, "job": retry_failed_items(job_id, database=_database())}))


@bulk_api.route("/api/ebay/bulk-job-items/<int:item_id>/retry", methods=["POST"])
def retry_one_item(item_id: int):
    payload, _, error = _owned_item_payload(item_id)
    if error:
        return error
    try:
        job = retry_bulk_item(item_id, database=_database())
    except LookupError as exc:
        return _error(str(exc), 404)
    except ValueError as exc:
        return _error(str(exc), 409)
    return _cors(jsonify({"ok": True, "job": job}))


@bulk_api.route("/api/ebay/bulk-jobs/<int:job_id>/events", methods=["GET"])
def read_job_events(job_id: int):
    shop_id = _authorized_shop_id(request.args.get("shopId"))
    if shop_id is None:
        return _error("invalid shop credentials", 401)
    if _job_for_shop(job_id, shop_id) is None:
        return _error("bulk job not found", 404)
    try:
        limit = int(request.args.get("limit") or 200)
    except (TypeError, ValueError):
        return _error("limit must be an integer", 400)
    return _cors(jsonify({
        "ok": True,
        "events": list_bulk_job_events(job_id, limit=limit, database=_database()),
    }))


def init_app(app) -> None:
    app.register_blueprint(bulk_api)
