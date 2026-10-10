from __future__ import annotations

from pathlib import Path

from flask import Blueprint, current_app, jsonify, request

from projects.seller_workspace.core.database import DATABASE
from projects.seller_workspace.services.supplier_monitor.repository import (
    MAX_BROWSER_QUEUE,
    audit_rejected_submission,
    claim_browser_jobs,
    heartbeat_job,
    queue_summary,
    record_client_event,
    release_job,
    submit_observation,
)


supplier_monitor_api = Blueprint("supplier_monitor_api", __name__)


def _database() -> str | Path:
    return current_app.config.get("SUPPLIER_MONITOR_DATABASE", DATABASE)


def _cors(response):
    response.headers["Access-Control-Allow-Origin"] = "*"
    response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    response.headers["Access-Control-Allow-Headers"] = "Content-Type"
    response.headers["Access-Control-Max-Age"] = "600"
    return response


def _error(message: str, status: int):
    return _cors(jsonify({"ok": False, "error": message})), status


def _payload():
    value = request.get_json(silent=True)
    return value if isinstance(value, dict) else None


@supplier_monitor_api.route("/api/supplier-monitor/queue", methods=["OPTIONS"])
@supplier_monitor_api.route("/api/supplier-monitor/jobs/claim", methods=["OPTIONS"])
@supplier_monitor_api.route("/api/supplier-monitor/jobs/<int:job_id>/<action>", methods=["OPTIONS"])
def preflight(job_id=None, action=None):
    return _cors(current_app.response_class(status=204))


@supplier_monitor_api.route("/api/supplier-monitor/queue", methods=["GET"])
def read_queue():
    return _cors(jsonify({"ok": True, "queue": queue_summary(database=_database())}))


@supplier_monitor_api.route("/api/supplier-monitor/jobs/claim", methods=["POST"])
def claim_jobs():
    payload = _payload()
    if payload is None:
        return _error("a JSON object is required", 400)
    worker_id = str(payload.get("workerId") or "").strip()
    limit = payload.get("limit", MAX_BROWSER_QUEUE)
    provider = payload.get("provider")
    amazon_country = payload.get("amazonCountry", "GB")
    try:
        jobs = claim_browser_jobs(
            worker_id,
            limit=limit,
            provider=provider,
            amazon_country=amazon_country,
            database=_database(),
        )
    except (TypeError, ValueError) as exc:
        return _error(str(exc), 400)
    return _cors(jsonify({"ok": True, "jobs": [job.to_dict() for job in jobs]}))


@supplier_monitor_api.route("/api/supplier-monitor/jobs/<int:job_id>/heartbeat", methods=["POST"])
def heartbeat(job_id: int):
    payload = _payload()
    if payload is None:
        return _error("a JSON object is required", 400)
    try:
        expires = heartbeat_job(job_id, str(payload.get("ticket") or ""), database=_database())
    except PermissionError as exc:
        return _error(str(exc), 409)
    return _cors(jsonify({"ok": True, "leaseExpiresAt": expires}))


@supplier_monitor_api.route("/api/supplier-monitor/jobs/<int:job_id>/release", methods=["POST"])
def release(job_id: int):
    payload = _payload()
    if payload is None:
        return _error("a JSON object is required", 400)
    try:
        release_job(job_id, str(payload.get("ticket") or ""), database=_database())
    except PermissionError as exc:
        return _error(str(exc), 409)
    return _cors(jsonify({"ok": True}))


@supplier_monitor_api.route("/api/supplier-monitor/jobs/<int:job_id>/events", methods=["POST"])
def receive_client_event(job_id: int):
    payload = _payload()
    if payload is None:
        return _error("a JSON object is required", 400)
    ticket = str(payload.pop("ticket", "") or "")
    try:
        event, created = record_client_event(
            job_id,
            ticket,
            payload,
            database=_database(),
        )
    except PermissionError as exc:
        return _error(str(exc), 409)
    except ValueError as exc:
        return _error(str(exc), 422)
    return _cors(jsonify({"ok": True, "created": created, "event": event})), 201 if created else 200


@supplier_monitor_api.route("/api/supplier-monitor/jobs/<int:job_id>/observations", methods=["POST"])
def receive_observation(job_id: int):
    payload = _payload()
    if payload is None:
        return _error("a JSON object is required", 400)
    ticket = str(payload.pop("ticket", "") or "")
    try:
        observation, created = submit_observation(
            job_id,
            ticket,
            payload,
            database=_database(),
        )
    except PermissionError as exc:
        return _error(str(exc), 409)
    except ValueError as exc:
        try:
            audit_rejected_submission(job_id, ticket, str(exc), database=_database())
        except Exception:
            current_app.logger.exception("Unable to audit rejected supplier observation")
        return _error(str(exc), 422)
    return _cors(jsonify({"ok": True, "created": created, "observation": observation})), 201 if created else 200


def init_app(app) -> None:
    app.register_blueprint(supplier_monitor_api)
