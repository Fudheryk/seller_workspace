from __future__ import annotations
from projects.seller_workspace.core.database import connect_database

import hmac
import json
import time
from pathlib import Path

from flask import Blueprint, current_app, jsonify, request

from projects.seller_workspace.core.database import DATABASE, sqlite3
from projects.seller_workspace.services.ebay.listing.bulk_error_policy import classify_bulk_error
from projects.seller_workspace.services.ebay.listing.bulk_jobs import (
    adopt_completed_title_optimizations,
    append_bulk_job_items,
    claim_bulk_item,
    complete_bulk_item,
    create_bulk_job,
    fail_bulk_item,
    get_bulk_job,
    heartbeat_bulk_item,
    initialize_bulk_job_schema,
    list_bulk_job_events,
    record_bulk_item_event,
    retry_bulk_item,
    retry_failed_items,
)
from projects.seller_workspace.services.ebay.listing.listing_regeneration import list_oldest_regenerable_listings


bulk_api = Blueprint("ebay_listing_bulk", __name__)
MAX_BULK_ITEMS = 500
TITLE_POWERUP_ROLLOUT_AT = 1795906800
DESCRIPTION_RESTORE_CAMPAIGN = "supplier_description_restore_20261130"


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


def _job_for_shop(job_id: int, shop_id: int, *, include_items: bool = False):
    try:
        job = get_bulk_job(job_id, include_items=include_items, database=_database())
    except LookupError:
        return None
    return job if job["shopId"] == shop_id else None


def _compact_job(job: dict) -> dict:
    return {key: value for key, value in job.items() if key != "items"}


def _campaign_job(shop_id: int, *, active_only: bool):
    initialize_bulk_job_schema(_database())
    status_clause = "AND status IN ('queued','running','blocked')" if active_only else ""
    with connect_database(_database()) as conn:
        row = conn.execute(
            f"""
            SELECT id FROM ebayBulkJobs
            WHERE shopId=? AND campaignType='title_powerup' {status_clause}
            ORDER BY id DESC LIMIT 1
            """,
            (shop_id,),
        ).fetchone()
    if not row:
        return None
    job_id = int(row[0])
    adopt_completed_title_optimizations(job_id, database=_database())
    return get_bulk_job(job_id, include_items=False, database=_database())


def _title_campaign_candidates(shop_id: int) -> list[dict]:
    listings = list_oldest_regenerable_listings(
        shop_id,
        limit=None,
        database=_database(),
    )
    return [
        {
            "itemKey": listing["ebayId"],
            "ebayId": listing["ebayId"],
            "url": listing["sourceUrl"],
            "listingUrl": listing["listingUrl"],
            "marketplaceId": listing["marketplaceId"],
            "listingTitle": listing["listingTitle"],
            "regenerationOptions": {
                "optimizeTitle": True,
                "reevaluateCategory": False,
                "refreshSupplier": False,
            },
        }
        for listing in listings
    ]


def _description_campaign_candidates(shop_id: int) -> list[dict]:
    listings = list_oldest_regenerable_listings(
        shop_id,
        limit=None,
        database=_database(),
    )
    return [
        {
            "itemKey": listing["ebayId"],
            "ebayId": listing["ebayId"],
            "url": listing["sourceUrl"],
            "listingUrl": listing["listingUrl"],
            "marketplaceId": listing["marketplaceId"],
            "listingTitle": listing["listingTitle"],
            "regenerationOptions": {
                "optimizeTitle": False,
                "reevaluateCategory": False,
                "regenerateDescription": True,
                "refreshSupplier": True,
                "humanReview": False,
            },
        }
        for listing in listings
    ]


def _description_campaign_job(shop_id: int):
    initialize_bulk_job_schema(_database())
    with connect_database(_database()) as conn:
        row = conn.execute(
            """
            SELECT id FROM ebayBulkJobs
            WHERE shopId=? AND campaignType=?
            ORDER BY id DESC LIMIT 1
            """,
            (shop_id, DESCRIPTION_RESTORE_CAMPAIGN),
        ).fetchone()
    return (
        get_bulk_job(int(row[0]), include_items=False, database=_database())
        if row
        else None
    )


def _title_campaign_criteria(shop_id: int) -> dict:
    return {
        "shopId": shop_id,
        "remoteStates": ["active", "unknown"],
        "marketplaces": ["EBAY_FR", "EBAY_DE", "EBAY_GB", "EBAY_US"],
        "requiresInternalProduct": True,
        "requiresSupplierUrl": True,
        "excludesIgnoredLinks": True,
        "continuousRescan": True,
        "initialScanAt": int(time.time()),
    }


def _promote_legacy_job_to_title_campaign(job_id: int, shop_id: int) -> dict:
    """Upgrade an active bounded batch in place, preserving leases and progress."""

    criteria = _title_campaign_criteria(shop_id)
    with connect_database(_database()) as conn:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.execute(
            """
            UPDATE ebayBulkJobs
            SET campaignType='title_powerup', campaignStartedAt=?,
                campaignCriteriaJson=?, updated=?
            WHERE id=? AND shopId=? AND kind='regenerate' AND campaignType IS NULL
              AND status IN ('queued','running')
            """,
            (
                TITLE_POWERUP_ROLLOUT_AT,
                json.dumps(criteria, ensure_ascii=False, separators=(",", ":")),
                int(time.time()),
                job_id,
                shop_id,
            ),
        )
        if cursor.rowcount != 1:
            raise LookupError("active regeneration batch is no longer promotable")
    append_bulk_job_items(
        job_id,
        _title_campaign_candidates(shop_id),
        database=_database(),
    )
    adopt_completed_title_optimizations(job_id, database=_database())
    promoted = get_bulk_job(job_id, include_items=False, database=_database())
    promoted["joinedExisting"] = True
    promoted["promotedLegacyJob"] = True
    return promoted


def _refill_title_campaign(job: dict, shop_id: int) -> dict:
    """Rescan global eligibility before declaring a title campaign drained."""

    if job.get("campaignType") != "title_powerup" or job.get("queuedCount"):
        return job
    append_bulk_job_items(
        int(job["id"]),
        _title_campaign_candidates(shop_id),
        database=_database(),
    )
    adopt_completed_title_optimizations(int(job["id"]), database=_database())
    return get_bulk_job(int(job["id"]), include_items=False, database=_database())


@bulk_api.route("/api/ebay/bulk-jobs", methods=["OPTIONS"])
@bulk_api.route("/api/ebay/bulk-jobs/<int:job_id>", methods=["OPTIONS"])
@bulk_api.route("/api/ebay/bulk-jobs/<int:job_id>/claim", methods=["OPTIONS"])
@bulk_api.route("/api/ebay/bulk-jobs/<int:job_id>/retry-failed", methods=["OPTIONS"])
@bulk_api.route("/api/ebay/bulk-jobs/<int:job_id>/events", methods=["OPTIONS"])
@bulk_api.route("/api/ebay/title-optimization-campaign", methods=["OPTIONS"])
@bulk_api.route("/api/ebay/description-restoration-campaign", methods=["OPTIONS"])
@bulk_api.route("/api/ebay/bulk-job-items/<int:item_id>/<action>", methods=["OPTIONS"])
def bulk_preflight(job_id=None, item_id=None, action=None):
    return _cors(current_app.response_class(status=204))


@bulk_api.route("/api/ebay/title-optimization-campaign", methods=["GET"])
def read_title_optimization_campaign():
    shop_id = _authorized_shop_id(request.args.get("shopId"))
    if shop_id is None:
        return _error("invalid shop credentials", 401)
    job = _campaign_job(shop_id, active_only=True) or _campaign_job(shop_id, active_only=False)
    if job:
        return _cors(jsonify({"ok": True, "campaign": job}))
    candidates = _title_campaign_candidates(shop_id)
    return _cors(jsonify({
        "ok": True,
        "campaign": None,
        "eligibleCount": len(candidates),
        "criteria": _title_campaign_criteria(shop_id),
    }))


@bulk_api.route("/api/ebay/title-optimization-campaign", methods=["POST"])
def start_title_optimization_campaign():
    payload = _payload()
    if payload is None:
        return _error("a JSON object is required", 400)
    shop_id = _authorized_shop_id(payload.get("shopId"))
    if shop_id is None:
        return _error("invalid shop credentials", 401)
    active = _campaign_job(shop_id, active_only=True)
    if active:
        active = _refill_title_campaign(active, shop_id)
        active["joinedExisting"] = True
        return _cors(jsonify({"ok": True, "campaign": active}))
    initialize_bulk_job_schema(_database())
    with connect_database(_database()) as conn:
        legacy = conn.execute(
            """
            SELECT id FROM ebayBulkJobs
            WHERE shopId=? AND kind='regenerate' AND campaignType IS NULL
              AND status IN ('queued','running')
            ORDER BY id DESC LIMIT 1
            """,
            (shop_id,),
        ).fetchone()
    if legacy:
        try:
            promoted = _promote_legacy_job_to_title_campaign(int(legacy[0]), shop_id)
        except LookupError:
            active = _campaign_job(shop_id, active_only=True)
            if active:
                active["joinedExisting"] = True
                return _cors(jsonify({"ok": True, "campaign": active}))
            return _error("the active regeneration batch changed; retry", 409)
        return _cors(jsonify({"ok": True, "campaign": promoted}))
    previous_campaign = _campaign_job(shop_id, active_only=False)
    if previous_campaign:
        previous_campaign = _refill_title_campaign(previous_campaign, shop_id)
        previous_campaign["joinedExisting"] = True
        return _cors(jsonify({"ok": True, "campaign": previous_campaign}))
    candidates = _title_campaign_candidates(shop_id)
    if not candidates:
        return _error("no eligible listing for this shop", 409)
    started_at = TITLE_POWERUP_ROLLOUT_AT
    with connect_database(_database()) as conn:
        initial_succeeded = {
            str(row[0]) for row in conn.execute(
                """
                SELECT ebayId FROM ebayListingTitleOptimizations
                WHERE shopId=? AND optimizedAt>=?
                """,
                (shop_id, started_at),
            )
        }
    criteria = _title_campaign_criteria(shop_id)
    job = create_bulk_job(
        shop_id,
        "regenerate",
        candidates,
        request_key=f"title-powerup:{shop_id}:{started_at}",
        campaign_type="title_powerup",
        campaign_started_at=started_at,
        campaign_criteria=criteria,
        initial_succeeded_keys=initial_succeeded,
        database=_database(),
    )
    return _cors(jsonify({"ok": True, "campaign": _compact_job(job)})), 201


@bulk_api.route("/api/ebay/description-restoration-campaign", methods=["GET"])
def read_description_restoration_campaign():
    shop_id = _authorized_shop_id(request.args.get("shopId"))
    if shop_id is None:
        return _error("invalid shop credentials", 401)
    job = _description_campaign_job(shop_id)
    if job:
        return _cors(jsonify({"ok": True, "campaign": job}))
    candidates = _description_campaign_candidates(shop_id)
    return _cors(jsonify({
        "ok": True,
        "campaign": None,
        "eligibleCount": len(candidates),
    }))


@bulk_api.route("/api/ebay/description-restoration-campaign", methods=["POST"])
def start_description_restoration_campaign():
    payload = _payload()
    if payload is None:
        return _error("a JSON object is required", 400)
    shop_id = _authorized_shop_id(payload.get("shopId"))
    if shop_id is None:
        return _error("invalid shop credentials", 401)
    existing = _description_campaign_job(shop_id)
    if existing:
        existing["joinedExisting"] = True
        return _cors(jsonify({"ok": True, "campaign": existing}))
    candidates = _description_campaign_candidates(shop_id)
    if not candidates:
        return _error("no eligible listing for this shop", 409)
    started_at = int(time.time())
    job = create_bulk_job(
        shop_id,
        "regenerate",
        candidates,
        request_key=f"description-restore-20261130:{shop_id}",
        campaign_type=DESCRIPTION_RESTORE_CAMPAIGN,
        campaign_started_at=started_at,
        campaign_criteria={
            "shopId": shop_id,
            "field": "listingDescription",
            "refreshSupplier": True,
            "preserve": ["title", "category", "aspects", "images", "price", "stock"],
        },
        database=_database(),
    )
    return _cors(jsonify({"ok": True, "campaign": _compact_job(job)})), 201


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
        kind = str(payload.get("kind") or "")
        job = create_bulk_job(
            shop_id, kind, items,
            request_key=payload.get("requestId"),
            join_active=kind == "regenerate" and payload.get("joinActive") is True,
            database=_database(),
        )
    except ValueError as exc:
        return _error(str(exc), 400)
    return _cors(jsonify({"ok": True, "job": job})), 201


@bulk_api.route("/api/ebay/bulk-jobs/<int:job_id>", methods=["GET"])
def read_job(job_id: int):
    shop_id = _authorized_shop_id(request.args.get("shopId"))
    if shop_id is None:
        return _error("invalid shop credentials", 401)
    job = _job_for_shop(job_id, shop_id, include_items=True)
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
        job = _refill_title_campaign(job, shop_id)
        item = claim_bulk_item(job_id, worker_id, database=_database())
    except ValueError as exc:
        return _error(str(exc), 400)
    return _cors(jsonify({"ok": True, "item": item.to_dict() if item else None,
                          "job": get_bulk_job(job_id, include_items=False, database=_database())}))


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
    payload, shop_id, error = _owned_item_payload(item_id)
    if error:
        return error
    try:
        job = complete_bulk_item(
            item_id, str(payload.get("workerId") or ""), str(payload.get("correlationId") or ""),
            status=str(payload.get("status") or "succeeded"),
            stage=str(payload.get("stage") or "completed"),
            duration_ms=payload.get("durationMs"),
            title_optimized=payload.get("titleOptimized") is True,
            include_items=False,
            database=_database(),
        )
    except (ValueError, PermissionError) as exc:
        return _error(str(exc), 409)
    job = _refill_title_campaign(_compact_job(job), shop_id)
    return _cors(jsonify({"ok": True, "job": _compact_job(job)}))


@bulk_api.route("/api/ebay/bulk-job-items/<int:item_id>/fail", methods=["POST"])
def fail_item(item_id: int):
    payload, shop_id, error = _owned_item_payload(item_id)
    if error:
        return error
    message = str(payload.get("message") or "processing failed")
    decision = classify_bulk_error(code=payload.get("code"), message=message)
    try:
        job = fail_bulk_item(
            item_id, str(payload.get("workerId") or ""), str(payload.get("correlationId") or ""),
            decision, message=message, stage=str(payload.get("stage") or "unknown"),
            duration_ms=payload.get("durationMs"), retry_after_seconds=payload.get("retryAfterSeconds"),
            include_items=False,
            database=_database(),
        )
    except (ValueError, PermissionError) as exc:
        return _error(str(exc), 409)
    job = _refill_title_campaign(_compact_job(job), shop_id)
    return _cors(jsonify({"ok": True, "decision": {
        "code": decision.code, "scope": decision.scope.value, "action": decision.action.value,
    }, "job": _compact_job(job)}))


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
