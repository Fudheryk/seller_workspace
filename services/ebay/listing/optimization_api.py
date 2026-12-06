from __future__ import annotations

import hmac
from pathlib import Path

from flask import Blueprint, current_app, jsonify, request

from projects.seller_workspace.core.database import DATABASE, connect_database
from projects.seller_workspace.services.ebay.listing.optimization_campaign import (
    OptimizationCampaignError,
    approve_proposals,
    begin_analysis_interaction,
    claim_analysis_batch,
    complete_analysis_interaction,
    create_optimization_campaign,
    get_campaign,
    get_leased_analysis_batch,
    get_latest_campaign,
    list_campaign_proposals,
    list_analysis_interactions,
    prune_analysis_interactions,
    plan_optimization_campaign,
    reject_proposals,
    release_analysis_batch,
    submit_analysis_batch,
)
from projects.seller_workspace.services.ebay.listing.optimization_prompts import (
    build_aspect_prompt,
    build_category_title_prompt,
    validate_proposal_category_choices,
)
from projects.seller_workspace.services.ebay.listing.optimization_source import (
    synchronize_shop_optimization_source,
)
from projects.seller_workspace.services.ebay.taxonomy.client import EbayTaxonomyClient
from projects.seller_workspace.services.ebay.taxonomy.repository import TaxonomyRepository
from projects.seller_workspace.services.ebay.taxonomy.resolver import LazyTaxonomyResolver


optimization_api = Blueprint("ebay_listing_optimization", __name__)


@optimization_api.after_request
def optimization_cors(response):
    """Cover Flask's automatic OPTIONS responses as well as JSON responses."""

    return _cors(response)


def _database() -> str | Path:
    return current_app.config.get("EBAY_LISTING_DATABASE", DATABASE)


def _cors(response):
    response.headers["Access-Control-Allow-Origin"] = "*"
    response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    response.headers["Access-Control-Allow-Headers"] = "Authorization, Content-Type"
    response.headers["Access-Control-Max-Age"] = "600"
    return response


def _response(payload: dict, status: int = 200):
    return _cors(jsonify(payload)), status


def _payload() -> dict:
    value = request.get_json(silent=True)
    if not isinstance(value, dict):
        raise OptimizationCampaignError("JSON object required")
    return value


def _authorized_shop_id(value) -> int | None:
    try:
        shop_id = int(value)
    except (TypeError, ValueError):
        return None
    if shop_id <= 0:
        return None
    scheme, separator, supplied = request.headers.get("Authorization", "").partition(" ")
    if not separator or scheme.casefold() != "bearer" or not supplied.strip():
        return None
    with connect_database(_database()) as conn:
        row = conn.execute(
            "SELECT token FROM shopParameters WHERE shopId=? LIMIT 1", (shop_id,)
        ).fetchone()
    expected = str(row[0]) if row and row[0] is not None else ""
    return shop_id if expected and hmac.compare_digest(expected, supplied.strip()) else None


def _campaign_for_shop(campaign_id: int, shop_id: int) -> dict | None:
    try:
        campaign = get_campaign(campaign_id, database=_database())
    except LookupError:
        return None
    return campaign if campaign["shopId"] == shop_id else None


def _taxonomy():
    database = _database()
    cache_key = "ebay_listing_optimization_taxonomy"
    resolver = current_app.extensions.get(cache_key)
    if (
        resolver is None
        or str(resolver.repository.database) != str(database)
    ):
        resolver = LazyTaxonomyResolver(
            TaxonomyRepository(database), EbayTaxonomyClient()
        )
        current_app.extensions[cache_key] = resolver
    return resolver


@optimization_api.route("/api/ebay/listing-optimization-campaign", methods=["OPTIONS"])
@optimization_api.route("/api/ebay/listing-optimization-campaign/start", methods=["OPTIONS"])
@optimization_api.route("/api/ebay/listing-optimization-campaigns/<int:campaign_id>", methods=["OPTIONS"])
@optimization_api.route("/api/ebay/listing-optimization-campaigns/<int:campaign_id>/<action>", methods=["OPTIONS"])
def optimization_preflight(campaign_id=None, action=None):
    return _cors(current_app.response_class(status=204))


@optimization_api.get("/api/ebay/listing-optimization-campaign")
def latest_campaign():
    shop_id = _authorized_shop_id(request.args.get("shopId"))
    if shop_id is None:
        return _response({"ok": False, "error": "invalid shop credentials"}, 401)
    campaign = get_latest_campaign(shop_id, database=_database())
    return _response({"ok": True, "campaign": campaign})


@optimization_api.post("/api/ebay/listing-optimization-campaign/start")
def start_campaign():
    try:
        payload = _payload()
        shop_id = _authorized_shop_id(payload.get("shopId"))
        if shop_id is None:
            return _response({"ok": False, "error": "invalid shop credentials"}, 401)
        latest = get_latest_campaign(shop_id, database=_database())
        if latest and latest["status"] in {"queued", "running", "review", "applying"}:
            return _response({"ok": True, "campaign": latest, "joinedExisting": True})
        prune_analysis_interactions(database=_database())
        synchronization = synchronize_shop_optimization_source(
            shop_id,
            page_size=int(payload.get("pageSize") or 100),
            max_fallback=int(payload.get("maxFallback") or 25),
            database=_database(),
        )
        mode = str(payload.get("mode") or "incremental")
        stale_after_days = int(payload.get("staleAfterDays") or 183)
        stale_limit = int(payload.get("staleLimit") or 100)
        model_name = str(payload.get("modelName") or "ChatGPT Free (modèle non exposé)")
        prompt_version = str(
            payload.get("promptVersion") or "listing-optimization-v10-incremental-scope"
        )
        plan = plan_optimization_campaign(
            shop_id, mode=mode, prompt_version=prompt_version,
            stale_after_days=stale_after_days, stale_limit=stale_limit,
            database=_database(),
        )
        if not plan["candidateCount"]:
            catalog_up_to_date = not plan["blockedCount"]
            return _response({
                "ok": True, "campaign": None, "synchronization": synchronization,
                "joinedExisting": False, "catalogUpToDate": catalog_up_to_date,
                "catalogBlocked": not catalog_up_to_date,
                "plan": {key: value for key, value in plan.items() if key != "candidates"},
            })
        campaign = create_optimization_campaign(
            shop_id,
            model_name,
            prompt_version=prompt_version,
            category_batch_size=int(payload.get("categoriesPerLot") or 10),
            listing_batch_size=int(payload.get("listingsPerPrompt") or 10),
            mode=mode,
            stale_after_days=stale_after_days,
            stale_limit=stale_limit,
            database=_database(),
        )
        return _response({
            "ok": True, "campaign": campaign, "synchronization": synchronization,
            "joinedExisting": False, "catalogUpToDate": False,
            "plan": {key: value for key, value in plan.items() if key != "candidates"},
        })
    except (OptimizationCampaignError, TypeError, ValueError) as exc:
        return _response({"ok": False, "error": str(exc)}, 400)


@optimization_api.get("/api/ebay/listing-optimization-campaigns/<int:campaign_id>")
def campaign_status(campaign_id: int):
    shop_id = _authorized_shop_id(request.args.get("shopId"))
    if shop_id is None:
        return _response({"ok": False, "error": "invalid shop credentials"}, 401)
    campaign = _campaign_for_shop(campaign_id, shop_id)
    if campaign is None:
        return _response({"ok": False, "error": "campaign not found"}, 404)
    return _response({"ok": True, "campaign": campaign})


@optimization_api.post("/api/ebay/listing-optimization-campaigns/<int:campaign_id>/claim-analysis")
def claim_analysis(campaign_id: int):
    try:
        payload = _payload()
        shop_id = _authorized_shop_id(payload.get("shopId"))
        if shop_id is None:
            return _response({"ok": False, "error": "invalid shop credentials"}, 401)
        if _campaign_for_shop(campaign_id, shop_id) is None:
            return _response({"ok": False, "error": "campaign not found"}, 404)
        batch = claim_analysis_batch(
            campaign_id,
            str(payload.get("workerId") or ""),
            lease_seconds=int(payload.get("leaseSeconds") or 900),
            database=_database(),
        )
        if batch is not None:
            try:
                batch["categoryPrompt"] = build_category_title_prompt(batch, _taxonomy())
            except Exception as exc:
                release_analysis_batch(
                    campaign_id, batch["batchId"], batch["leaseOwner"], str(exc),
                    database=_database(),
                )
                raise OptimizationCampaignError(
                    f"unable to prepare category prompt: {exc}"
                ) from exc
        return _response({"ok": True, "batch": batch})
    except (OptimizationCampaignError, TypeError, ValueError) as exc:
        return _response({"ok": False, "error": str(exc)}, 400)


@optimization_api.post("/api/ebay/listing-optimization-campaigns/<int:campaign_id>/aspect-prompt")
def aspect_prompt(campaign_id: int):
    try:
        payload = _payload()
        shop_id = _authorized_shop_id(payload.get("shopId"))
        if shop_id is None:
            return _response({"ok": False, "error": "invalid shop credentials"}, 401)
        if _campaign_for_shop(campaign_id, shop_id) is None:
            return _response({"ok": False, "error": "campaign not found"}, 404)
        batch_id = int(payload.get("batchId"))
        lease_owner = str(payload.get("leaseOwner") or "")
        preliminary = payload.get("preliminary")
        if not isinstance(preliminary, dict):
            raise OptimizationCampaignError("preliminary must be an object")
        batch = get_leased_analysis_batch(
            campaign_id, batch_id, lease_owner, database=_database()
        )
        try:
            prompt = build_aspect_prompt(batch, preliminary, _taxonomy())
        except Exception as exc:
            release_analysis_batch(
                campaign_id, batch_id, lease_owner, str(exc), database=_database()
            )
            raise OptimizationCampaignError(
                f"unable to prepare aspect prompt: {exc}"
            ) from exc
        return _response({"ok": True, "prompt": prompt})
    except (OptimizationCampaignError, TypeError, ValueError) as exc:
        return _response({"ok": False, "error": str(exc)}, 400)


@optimization_api.post("/api/ebay/listing-optimization-campaigns/<int:campaign_id>/release-analysis")
def release_analysis(campaign_id: int):
    try:
        payload = _payload()
        shop_id = _authorized_shop_id(payload.get("shopId"))
        if shop_id is None:
            return _response({"ok": False, "error": "invalid shop credentials"}, 401)
        if _campaign_for_shop(campaign_id, shop_id) is None:
            return _response({"ok": False, "error": "campaign not found"}, 404)
        release_analysis_batch(
            campaign_id,
            int(payload.get("batchId")),
            str(payload.get("leaseOwner") or ""),
            str(payload.get("error") or "worker interrupted"),
            database=_database(),
        )
        return _response({"ok": True})
    except (OptimizationCampaignError, TypeError, ValueError) as exc:
        return _response({"ok": False, "error": str(exc)}, 400)


@optimization_api.post("/api/ebay/listing-optimization-campaigns/<int:campaign_id>/audit-start")
def audit_start(campaign_id: int):
    try:
        payload = _payload()
        shop_id = _authorized_shop_id(payload.get("shopId"))
        if shop_id is None:
            return _response({"ok": False, "error": "invalid shop credentials"}, 401)
        if _campaign_for_shop(campaign_id, shop_id) is None:
            return _response({"ok": False, "error": "campaign not found"}, 404)
        interaction_id = begin_analysis_interaction(
            campaign_id,
            int(payload.get("batchId")),
            str(payload.get("leaseOwner") or ""),
            str(payload.get("workerId") or ""),
            str(payload.get("phase") or ""),
            str(payload.get("prompt") or ""),
            started_at_ms=int(payload.get("startedAtMs")) if payload.get("startedAtMs") else None,
            database=_database(),
        )
        return _response({"ok": True, "interactionId": interaction_id})
    except (OptimizationCampaignError, TypeError, ValueError) as exc:
        return _response({"ok": False, "error": str(exc)}, 400)


@optimization_api.post("/api/ebay/listing-optimization-campaigns/<int:campaign_id>/audit-complete")
def audit_complete(campaign_id: int):
    try:
        payload = _payload()
        shop_id = _authorized_shop_id(payload.get("shopId"))
        if shop_id is None:
            return _response({"ok": False, "error": "invalid shop credentials"}, 401)
        if _campaign_for_shop(campaign_id, shop_id) is None:
            return _response({"ok": False, "error": "campaign not found"}, 404)
        response_json = payload.get("responseJson")
        if response_json is not None and not isinstance(response_json, dict):
            raise OptimizationCampaignError("responseJson must be an object or null")
        invalid_attempts = payload.get("invalidAttempts") or []
        if not isinstance(invalid_attempts, list):
            raise OptimizationCampaignError("invalidAttempts must be an array")
        complete_analysis_interaction(
            campaign_id,
            int(payload.get("interactionId")),
            effective_prompt=(
                str(payload.get("effectivePrompt"))
                if payload.get("effectivePrompt") is not None else None
            ),
            response_raw=str(payload.get("responseRaw") or ""),
            response_json=response_json,
            invalid_attempts=invalid_attempts,
            error=str(payload.get("error") or "").strip() or None,
            completed_at_ms=(
                int(payload.get("completedAtMs")) if payload.get("completedAtMs") else None
            ),
            database=_database(),
        )
        return _response({"ok": True})
    except (OptimizationCampaignError, TypeError, ValueError) as exc:
        return _response({"ok": False, "error": str(exc)}, 400)


@optimization_api.get("/api/ebay/listing-optimization-campaigns/<int:campaign_id>/interactions")
def interactions(campaign_id: int):
    try:
        shop_id = _authorized_shop_id(request.args.get("shopId"))
        if shop_id is None:
            return _response({"ok": False, "error": "invalid shop credentials"}, 401)
        if _campaign_for_shop(campaign_id, shop_id) is None:
            return _response({"ok": False, "error": "campaign not found"}, 404)
        audit = list_analysis_interactions(
            campaign_id,
            limit=int(request.args.get("limit") or 100),
            offset=int(request.args.get("offset") or 0),
            database=_database(),
        )
        return _response({"ok": True, "audit": audit})
    except (OptimizationCampaignError, TypeError, ValueError) as exc:
        return _response({"ok": False, "error": str(exc)}, 400)


@optimization_api.get("/api/ebay/listing-optimization-campaigns/<int:campaign_id>/proposals")
def proposals(campaign_id: int):
    try:
        shop_id = _authorized_shop_id(request.args.get("shopId"))
        if shop_id is None:
            return _response({"ok": False, "error": "invalid shop credentials"}, 401)
        if _campaign_for_shop(campaign_id, shop_id) is None:
            return _response({"ok": False, "error": "campaign not found"}, 404)
        review = list_campaign_proposals(
            campaign_id,
            status=request.args.get("status"),
            limit=int(request.args.get("limit") or 100),
            offset=int(request.args.get("offset") or 0),
            database=_database(),
        )
        return _response({"ok": True, "review": review})
    except (OptimizationCampaignError, TypeError, ValueError) as exc:
        return _response({"ok": False, "error": str(exc)}, 400)


@optimization_api.post("/api/ebay/listing-optimization-campaigns/<int:campaign_id>/submit-analysis")
def submit_analysis(campaign_id: int):
    try:
        payload = _payload()
        shop_id = _authorized_shop_id(payload.get("shopId"))
        if shop_id is None:
            return _response({"ok": False, "error": "invalid shop credentials"}, 401)
        if _campaign_for_shop(campaign_id, shop_id) is None:
            return _response({"ok": False, "error": "campaign not found"}, 404)
        proposals = payload.get("proposals")
        if not isinstance(proposals, list):
            raise OptimizationCampaignError("proposals must be an array")
        batch_id = int(payload.get("batchId"))
        lease_owner = str(payload.get("leaseOwner") or "")
        batch = get_leased_analysis_batch(
            campaign_id, batch_id, lease_owner, database=_database()
        )
        validate_proposal_category_choices(batch, proposals, _taxonomy())
        campaign = submit_analysis_batch(
            campaign_id,
            batch_id,
            lease_owner,
            proposals,
            model_name=str(payload.get("modelName") or "").strip() or None,
            prompt_version=str(payload.get("promptVersion") or "").strip() or None,
            database=_database(),
        )
        return _response({"ok": True, "campaign": campaign})
    except (OptimizationCampaignError, TypeError, ValueError) as exc:
        return _response({"ok": False, "error": str(exc)}, 400)


@optimization_api.post("/api/ebay/listing-optimization-campaigns/<int:campaign_id>/approve")
def approve(campaign_id: int):
    try:
        payload = _payload()
        shop_id = _authorized_shop_id(payload.get("shopId"))
        if shop_id is None:
            return _response({"ok": False, "error": "invalid shop credentials"}, 401)
        if _campaign_for_shop(campaign_id, shop_id) is None:
            return _response({"ok": False, "error": "campaign not found"}, 404)
        ebay_ids = payload.get("ebayIds")
        if not isinstance(ebay_ids, list):
            raise OptimizationCampaignError("ebayIds must be an array")
        campaign = approve_proposals(
            campaign_id, ebay_ids, database=_database()
        )
        return _response({"ok": True, "campaign": campaign})
    except (OptimizationCampaignError, TypeError, ValueError) as exc:
        return _response({"ok": False, "error": str(exc)}, 400)


@optimization_api.post("/api/ebay/listing-optimization-campaigns/<int:campaign_id>/reject")
def reject(campaign_id: int):
    try:
        payload = _payload()
        shop_id = _authorized_shop_id(payload.get("shopId"))
        if shop_id is None:
            return _response({"ok": False, "error": "invalid shop credentials"}, 401)
        if _campaign_for_shop(campaign_id, shop_id) is None:
            return _response({"ok": False, "error": "campaign not found"}, 404)
        ebay_ids = payload.get("ebayIds")
        if not isinstance(ebay_ids, list):
            raise OptimizationCampaignError("ebayIds must be an array")
        campaign = reject_proposals(campaign_id, ebay_ids, database=_database())
        return _response({"ok": True, "campaign": campaign})
    except (OptimizationCampaignError, TypeError, ValueError) as exc:
        return _response({"ok": False, "error": str(exc)}, 400)


def init_app(app) -> None:
    app.register_blueprint(optimization_api)
