from __future__ import annotations
from projects.seller_workspace.core.database import connect_database

import hashlib
import hmac
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from flask import Blueprint, current_app, g, jsonify, request

from projects.seller_workspace.core.database import DATABASE, sqlite3
from projects.seller_workspace.services.captcha_alerts import notify_captcha_detected, request_client_context
from projects.seller_workspace.services.ebay.accounts import get_shop_connection
from projects.seller_workspace.services.ebay.listing.models import (
    ListingContractError,
    SourceAlreadyCapturedError,
    SUPPORTED_MARKETPLACES,
)
from projects.seller_workspace.services.ebay.listing.source_videos import is_usable_source_video_url
from projects.seller_workspace.services.ebay.listing_economics import shop_advertising_rate
from projects.seller_workspace.services.ebay.listing.listing_regeneration import (
    MAX_OLDEST_REGENERABLE,
    list_oldest_regenerable_listings,
    peek_listing_for_regeneration,
    resolve_listing_for_regeneration,
    restore_supplier_description_without_ai,
)
from projects.seller_workspace.services.ebay.listing.repository import (
    create_product_source,
    find_shop_product_draft_id,
    list_linked_shops_known_source_occupancy,
)
from projects.seller_workspace.services.ebay.listing.source_adapters import resolve_source_adapter
from projects.seller_workspace.services.ebay.listing.url_identity import (
    canonical_source_identity,
    strip_url_query_and_fragment,
)
from projects.seller_workspace.services.ebay.supplier_product_guard import (
    assert_supplier_product_allowed,
    evaluate_supplier_product,
)
from projects.seller_workspace.services.ebay.shop_mode import MANUAL_CSV, get_shop_integration_mode

MAX_CAPTURE_HTML_BYTES = 8 * 1024 * 1024
MAX_CAPTURE_VIDEO_URLS = 10
MAX_SOURCE_PREFLIGHT_URLS = 500

capture_api = Blueprint("ebay_listing_capture", __name__)


def _database() -> str | Path:
    return current_app.config.get("EBAY_LISTING_DATABASE", DATABASE)


def _cors(response):
    response.headers["Access-Control-Allow-Origin"] = "*"
    response.headers["Access-Control-Allow-Methods"] = "POST, OPTIONS"
    response.headers["Access-Control-Allow-Headers"] = "Authorization, Content-Type"
    response.headers["Access-Control-Expose-Headers"] = "Server-Timing"
    response.headers["Access-Control-Max-Age"] = "600"
    return response


@capture_api.before_request
def _start_capture_request_timing():
    g.ebay_capture_request_started = time.perf_counter()


@capture_api.after_request
def _add_capture_server_timing(response):
    started = getattr(g, "ebay_capture_request_started", None)
    if started is not None:
        duration_ms = max(0.0, (time.perf_counter() - started) * 1000.0)
        response.headers["Server-Timing"] = f"app;dur={duration_ms:.2f}"
    return response


def _error(message: str, status: int):
    return _cors(jsonify({"ok": False, "error": message})), status


def _bearer_token() -> str | None:
    scheme, separator, value = request.headers.get("Authorization", "").partition(" ")
    if separator and scheme.lower() == "bearer" and value.strip():
        return value.strip()
    return None


def _shop_token_matches(shop_id: int, supplied_token: str, database: str | Path) -> bool:
    try:
        with connect_database(database) as conn:
            row = conn.execute(
                "SELECT token FROM shopParameters WHERE shopId = ? LIMIT 1",
                (shop_id,),
            ).fetchone()
    except sqlite3.OperationalError:
        return False
    expected = str(row[0]) if row and row[0] is not None else ""
    return bool(expected) and hmac.compare_digest(expected, supplied_token)


def _other_source_marketplaces(
    occupancy: dict[str, tuple[str, ...]],
    selected: str,
) -> dict[str, list[str]]:
    selected_keys = set(occupancy.get(selected, ())) if selected else set()
    other: dict[str, list[str]] = {}
    for marketplace, keys in occupancy.items():
        if selected and marketplace == selected:
            continue
        for key in keys:
            if key in selected_keys:
                continue
            bucket = other.setdefault(key, [])
            if marketplace not in bucket:
                bucket.append(marketplace)
    for marketplaces in other.values():
        marketplaces.sort()
    return other


def _destination_history(
    source_type: str,
    source_id: str,
    *,
    shop_id: int,
    marketplace_id: str,
    database: str | Path,
) -> dict | None:
    """Return the latest destination-specific removal without changing guard policy."""

    clauses = ["sourceType=?", "sourceId=?", "shopId=?"]
    params: list[object] = [source_type, source_id, int(shop_id)]
    if marketplace_id:
        clauses.append("marketplaceId=?")
        params.append(marketplace_id)
    try:
        with connect_database(database) as conn:
            row = conn.execute(
                f"""SELECT state, reasonCode, reasonText, ebayId, marketplaceId, occurredAt,
                           productId
                    FROM ebayListingHistory
                    WHERE {' AND '.join(clauses)}
                    ORDER BY occurredAt DESC LIMIT 1""",
                params,
            ).fetchone()
    except sqlite3.OperationalError:
        return None
    if row is None:
        return None
    state, reason_code, reason_text, ebay_id, history_marketplace, occurred_at, product_id = row
    if product_id is not None:
        try:
            with connect_database(database) as conn:
                active = conn.execute(
                    """
                    SELECT currentEbayId
                    FROM ebayListingSeries
                    WHERE shopId=? AND productId=? AND marketplaceId=?
                      AND reconciliationState='active' AND currentEbayId IS NOT NULL
                    """,
                    (int(shop_id), int(product_id), str(history_marketplace or marketplace_id)),
                ).fetchone()
        except sqlite3.OperationalError:
            active = None
        if active is not None:
            return {
                "kind": "active_listing",
                "label": "Dans le shop",
                "active": True,
                "scope": "destination",
                "shopId": int(shop_id),
                "marketplaceId": str(history_marketplace or marketplace_id),
                "ebayId": str(active[0]),
                "reasonCode": "",
                "reasonText": "",
                "occurredAt": int(occurred_at),
            }
    code = str(reason_code or "")
    if str(state) == "restricted" or code == "RequireCompliance":
        kind = "ebay_policy_history"
        label = "Restriction eBay enregistrée"
    elif code:
        kind = "manual_removal"
        label = "Retiré manuellement"
    else:
        kind = "other_removal"
        label = "Autre retrait"
    return {
        "kind": kind,
        "label": label,
        "active": False,
        "scope": "destination",
        "shopId": int(shop_id),
        "marketplaceId": str(history_marketplace or marketplace_id),
        "ebayId": str(ebay_id or ""),
        "reasonCode": code,
        "reasonText": str(reason_text or ""),
        "occurredAt": int(occurred_at),
    }


def _destination_guard_status(
    decision,
    *,
    shop_id: int,
    marketplace_id: str,
    database: str | Path,
) -> dict | None:
    block = decision.active_block
    if block:
        correctable = str(block.get("restrictionSubstatus") or "").casefold() == "correctable"
        return {
            "kind": "ebay_restriction" if correctable else "ebay_policy_violation",
            "label": "Restriction eBay corrigeable" if correctable else "Infraction eBay — produit bloqué",
            "active": True,
            "scope": "all_internal_shops",
            "shopId": int(shop_id),
            "marketplaceId": marketplace_id,
            "ebayId": str(block.get("originEbayId") or ""),
            "reasonCode": str(block.get("policyId") or ""),
            "reasonText": str(block.get("policyText") or ""),
            "occurredAt": int(block.get("lastDetectedAt") or block.get("firstDetectedAt") or 0),
        }
    return _destination_history(
        decision.source_type,
        decision.source_id,
        shop_id=shop_id,
        marketplace_id=marketplace_id,
        database=database,
    )


@capture_api.route("/api/ebay/listing-sources", methods=["OPTIONS"])
@capture_api.route("/api/ebay/listing-sources/known", methods=["OPTIONS"])
@capture_api.route("/api/ebay/listing-sources/preflight", methods=["OPTIONS"])
@capture_api.route("/api/ebay/listing-regeneration/resolve", methods=["OPTIONS"])
@capture_api.route("/api/ebay/listing-regeneration/peek", methods=["OPTIONS"])
@capture_api.route("/api/ebay/listing-regeneration/oldest", methods=["OPTIONS"])
@capture_api.route("/api/ebay/listing-regeneration/restore-description", methods=["OPTIONS"])
def listing_source_preflight():
    return _cors(current_app.response_class(status=204))


@capture_api.route("/api/ebay/listing-sources/preflight", methods=["POST"])
def preflight_listing_sources():
    """Evaluate supplier history and policy blocks before a browser queues URLs."""

    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return _error("a JSON object is required", 400)
    shop_id = payload.get("shopId")
    if isinstance(shop_id, bool) or not isinstance(shop_id, int) or shop_id <= 0:
        return _error("shopId must be a positive integer", 400)
    token = _bearer_token()
    if token is None or not _shop_token_matches(shop_id, token, _database()):
        return _error("invalid shop credentials", 401)
    urls = payload.get("urls")
    if not isinstance(urls, list) or len(urls) > MAX_SOURCE_PREFLIGHT_URLS:
        return _error(
            f"urls must be an array containing at most {MAX_SOURCE_PREFLIGHT_URLS} entries",
            400,
        )
    marketplace_id = payload.get("marketplaceId")
    selected_marketplace = ""
    if marketplace_id is not None and str(marketplace_id).strip():
        if not isinstance(marketplace_id, str) or marketplace_id.strip().upper() not in SUPPORTED_MARKETPLACES:
            return _error("unsupported marketplaceId", 400)
        selected_marketplace = marketplace_id.strip().upper()
    results = []
    database = _database()
    for value in urls:
        url = str(value or "").strip()
        identity = canonical_source_identity(source_url=url)
        if identity is None:
            results.append({"url": url, "decision": "INVALID", "error": "unsupported supplier product URL"})
            continue
        decision = evaluate_supplier_product(
            source_type=identity[0], source_id=identity[1], database=database
        )
        results.append({
            "url": url,
            **decision.to_dict(),
            "destinationStatus": _destination_guard_status(
                decision,
                shop_id=shop_id,
                marketplace_id=selected_marketplace,
                database=database,
            ),
        })
    return _cors(jsonify({
        "ok": True,
        "shopId": shop_id,
        "marketplaceId": selected_marketplace or None,
        "items": results,
    }))


@capture_api.route("/api/ebay/listing-sources/known", methods=["POST"])
def list_known_listing_sources():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return _error("a JSON object is required", 400)
    shop_id = payload.get("shopId")
    if isinstance(shop_id, bool) or not isinstance(shop_id, int) or shop_id <= 0:
        return _error("shopId must be a positive integer", 400)
    marketplace_id = payload.get("marketplaceId")
    selected = ""
    if marketplace_id is not None:
        if not isinstance(marketplace_id, str) or marketplace_id.strip().upper() not in SUPPORTED_MARKETPLACES:
            return _error("unsupported marketplaceId", 400)
        selected = marketplace_id.strip().upper()
    token = _bearer_token()
    if token is None or not _shop_token_matches(shop_id, token, _database()):
        return _error("invalid shop credentials", 401)
    try:
        occupancy = list_linked_shops_known_source_occupancy(shop_id, database=_database())
    except ListingContractError as exc:
        return _error(str(exc), 400)
    if selected:
        keys = list(occupancy.get(selected, ()))
    else:
        keys = list(dict.fromkeys(key for marketplace_keys in occupancy.values() for key in marketplace_keys))
    return _cors(
        jsonify(
            {
                "ok": True,
                "shopId": shop_id,
                "marketplaceId": selected or None,
                "keys": keys,
                "otherMarketplaces": _other_source_marketplaces(occupancy, selected),
            }
        )
    )


@capture_api.route("/api/ebay/listing-regeneration/restore-description", methods=["POST"])
def restore_listing_supplier_description():
    """Restore supplier HTML directly; no assistant workflow or LLM is involved."""

    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return _error("a JSON object is required", 400)
    shop_id = payload.get("shopId")
    if isinstance(shop_id, bool) or not isinstance(shop_id, int) or shop_id <= 0:
        return _error("shopId must be a positive integer", 400)
    token = _bearer_token()
    if token is None or not _shop_token_matches(shop_id, token, _database()):
        return _error("invalid shop credentials", 401)
    listing_ref = payload.get("listingUrl") or payload.get("ebayId")
    try:
        result = restore_supplier_description_without_ai(
            shop_id,
            listing_ref,
            payload.get("productDraftId"),
            database=_database(),
        )
    except ListingContractError as exc:
        return _error(str(exc), 409)
    except Exception as exc:
        current_app.logger.exception(
            "Unable to restore deterministic supplier description for shop %s",
            shop_id,
        )
        return _error(str(exc), 502)
    return _cors(jsonify(result))


@capture_api.route("/api/ebay/listing-regeneration/resolve", methods=["POST"])
def resolve_listing_regeneration():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return _error("a JSON object is required", 400)
    shop_id = payload.get("shopId")
    if isinstance(shop_id, bool) or not isinstance(shop_id, int) or shop_id <= 0:
        return _error("shopId must be a positive integer", 400)
    token = _bearer_token()
    if token is None or not _shop_token_matches(shop_id, token, _database()):
        return _error("invalid shop credentials", 401)
    listing_ref = payload.get("listingUrl") or payload.get("ebayId")
    try:
        regenerable = resolve_listing_for_regeneration(shop_id, listing_ref, database=_database())
    except ListingContractError as exc:
        return _error(str(exc), 409)
    return _cors(jsonify({"ok": True, "purpose": "regenerate", **regenerable.to_dict()}))


@capture_api.route("/api/ebay/listing-regeneration/peek", methods=["POST"])
def peek_listing_regeneration():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return _error("a JSON object is required", 400)
    shop_id = payload.get("shopId")
    if isinstance(shop_id, bool) or not isinstance(shop_id, int) or shop_id <= 0:
        return _error("shopId must be a positive integer", 400)
    token = _bearer_token()
    if token is None or not _shop_token_matches(shop_id, token, _database()):
        return _error("invalid shop credentials", 401)
    listing_ref = payload.get("listingUrl") or payload.get("ebayId")
    try:
        peeked = peek_listing_for_regeneration(shop_id, listing_ref, database=_database())
    except ListingContractError as exc:
        return _error(str(exc), 400)
    if peeked is None:
        return _cors(jsonify({"ok": True, "owned": False}))
    return _cors(jsonify({"ok": True, "owned": True, **peeked}))


@capture_api.route("/api/ebay/listing-regeneration/oldest", methods=["POST"])
def list_oldest_listing_regenerations():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return _error("a JSON object is required", 400)
    shop_id = payload.get("shopId")
    if isinstance(shop_id, bool) or not isinstance(shop_id, int) or shop_id <= 0:
        return _error("shopId must be a positive integer", 400)
    token = _bearer_token()
    if token is None or not _shop_token_matches(shop_id, token, _database()):
        return _error("invalid shop credentials", 401)
    marketplace_id = payload.get("marketplaceId")
    selected = None
    if marketplace_id is not None and str(marketplace_id).strip():
        if not isinstance(marketplace_id, str) or marketplace_id.strip().upper() not in SUPPORTED_MARKETPLACES:
            return _error("unsupported marketplaceId", 400)
        selected = marketplace_id.strip().upper()
    try:
        listings = list_oldest_regenerable_listings(
            shop_id,
            limit=payload.get("limit") if payload.get("limit") is not None else 10,
            marketplace_id=selected,
            database=_database(),
        )
    except ListingContractError as exc:
        return _error(str(exc), 400)
    return _cors(
        jsonify(
            {
                "ok": True,
                "shopId": shop_id,
                "marketplaceId": selected,
                "limit": len(listings),
                "maxLimit": MAX_OLDEST_REGENERABLE,
                "listings": listings,
            }
        )
    )


@capture_api.route("/api/ebay/listing-sources", methods=["POST"])
def capture_listing_source():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return _error("a JSON object is required", 400)

    shop_id = payload.get("shopId")
    if isinstance(shop_id, bool) or not isinstance(shop_id, int) or shop_id <= 0:
        return _error("shopId must be a positive integer", 400)
    token = _bearer_token()
    if token is None or not _shop_token_matches(shop_id, token, _database()):
        return _error("invalid shop credentials", 401)
    connection = get_shop_connection(shop_id, database=str(_database()))
    integration_mode = get_shop_integration_mode(
        shop_id,
        has_oauth_connection=connection is not None,
        database=_database(),
    )
    if integration_mode.explicitly_configured and integration_mode.mode == MANUAL_CSV:
        return _error(
            "supplier capture is disabled in NO API mode; import a Seller Hub CSV instead",
            409,
        )

    marketplace_id = payload.get("marketplaceId")
    selected_marketplace = ""
    if marketplace_id is not None and str(marketplace_id).strip():
        if not isinstance(marketplace_id, str) or marketplace_id.strip().upper() not in SUPPORTED_MARKETPLACES:
            return _error("unsupported marketplaceId", 400)
        selected_marketplace = marketplace_id.strip().upper()

    purpose = str(payload.get("purpose") or "").strip().lower()
    regenerate_ebay_id = str(payload.get("ebayId") or payload.get("regenerateEbayId") or "").strip()
    regenerating = purpose == "regenerate"
    if regenerating and not regenerate_ebay_id:
        return _error("ebayId is required to regenerate a listing", 400)

    source_url = payload.get("url")
    html = payload.get("html")
    if not isinstance(source_url, str) or not source_url.strip():
        return _error("url must be a non-empty string", 400)
    if not isinstance(html, str) or not html.strip():
        return _error("html must be a non-empty string", 400)
    if len(html.encode("utf-8")) > MAX_CAPTURE_HTML_BYTES:
        return _error("captured HTML exceeds the 8 MiB limit", 413)

    raw_video_urls = payload.get("videoUrls", [])
    if not isinstance(raw_video_urls, list) or len(raw_video_urls) > MAX_CAPTURE_VIDEO_URLS:
        return _error("videoUrls must be an array containing at most 10 URLs", 400)
    try:
        captured_video_urls = _validated_video_urls(raw_video_urls)
    except ListingContractError as exc:
        return _error(str(exc), 400)

    try:
        provider, adapter = resolve_source_adapter(source_url)
        adapted = adapter.adapt_response(SimpleNamespace(status_code=200, text=html), source_url)
        if captured_video_urls:
            videos = tuple(dict.fromkeys((*adapted.canonical_product.videos, *captured_video_urls)))
            raw_payload = dict(adapted.raw_payload)
            raw_payload["videos"] = list(videos)
            adapted = replace(
                adapted,
                raw_payload=raw_payload,
                canonical_product=replace(adapted.canonical_product, videos=videos),
            )
        if adapted.canonical_product.source_type != provider.provider_id:
            raise ListingContractError("source adapter returned an inconsistent provider type")
        if not regenerating:
            assert_supplier_product_allowed(
                source_type=adapted.canonical_product.source_type,
                source_id=adapted.canonical_product.source_id,
                source_url=adapted.canonical_product.source_url,
                readd_confirmed=payload.get("readdConfirmed") is True,
                database=_database(),
            )
        if regenerating:
            regenerable = resolve_listing_for_regeneration(shop_id, regenerate_ebay_id, database=_database())
            if selected_marketplace and regenerable.marketplace_id != selected_marketplace:
                selected_marketplace = regenerable.marketplace_id
            if adapted.canonical_product.source_url != regenerable.source_url:
                captured_url = strip_url_query_and_fragment(adapted.canonical_product.source_url)
                expected_url = strip_url_query_and_fragment(regenerable.source_url)
                if captured_url != expected_url:
                    raise ListingContractError(
                        "the captured supplier page is not the first source attached to this listing"
                    )
            selected_marketplace = selected_marketplace or regenerable.marketplace_id
        existing_id = find_shop_product_draft_id(
            shop_id,
            adapted.canonical_product,
            marketplace_id=selected_marketplace or None,
            database=_database(),
        )
        stored = create_product_source(
            adapted.raw_payload,
            adapted.canonical_product,
            shop_id=shop_id,
            marketplace_id=selected_marketplace or None,
            refresh=regenerating,
            database=_database(),
        )
        reused = existing_id is not None and stored.product_draft_id == existing_id
    except SourceAlreadyCapturedError as exc:
        return (
            _cors(
                jsonify(
                    {
                        "ok": False,
                        "error": str(exc),
                        "productDraftId": exc.product_draft_id,
                    }
                )
            ),
            409,
        )
    except ListingContractError as exc:
        guard = getattr(exc, "guard", None)
        if guard is not None:
            return _cors(jsonify({"ok": False, "error": str(exc),
                                  "code": getattr(exc, "code", "supplier_product_guard_rejected"),
                                  "guard": guard})), 409
        if (
            "CAPTCHA" in str(exc).upper()
            and current_app.config.get("CAPTCHA_ALERT_EMAIL_ENABLED", not current_app.testing)
        ):
            provider_name = "vevor" if "vevor." in source_url.casefold() else (
                "amazon" if "amazon." in source_url.casefold() else "unknown"
            )
            worker_id = str(payload.get("workerId") or "").strip()[:128]
            try:
                notify_captcha_detected(
                    source="chrome_listing_capture",
                    provider=provider_name,
                    source_url=source_url,
                    message=str(exc),
                    shop_id=shop_id,
                    worker_id=worker_id,
                    client_context=request_client_context(request),
                    incident_key=(
                        "capture:"
                        + hashlib.sha256(
                            f"{shop_id}:{worker_id}:{source_url}:{html}".encode("utf-8")
                        ).hexdigest()
                    ),
                    database=_database(),
                )
            except Exception:
                current_app.logger.exception("Unable to send listing capture CAPTCHA alert")
        return _error(str(exc), 422)

    advertising_rate = shop_advertising_rate(shop_id, selected_marketplace or "", database=_database())

    raw = stored.raw_payload if isinstance(stored.raw_payload, dict) else {}
    canonical = stored.canonical_payload if isinstance(stored.canonical_payload, dict) else {}
    response = jsonify(
        {
            "ok": True,
            "shopId": shop_id,
            "marketplaceId": selected_marketplace or None,
            "captureId": stored.capture_id,
            "productDraftId": stored.product_draft_id,
            "reused": reused,
            "advertisingRate": format(advertising_rate, "f") if advertising_rate is not None else None,
            "status": stored.status,
            "source": {
                "provider": provider.provider_id,
                "providerLabel": provider.label,
                "type": stored.source_type,
                "id": stored.source_id,
                "url": stored.source_url,
                "title": canonical.get("title"),
                "imageCount": len(canonical.get("images") or []),
                "videoCount": len(canonical.get("videos") or []),
            },
            "sanitization": {
                "originalBytes": raw.get("html_bytes"),
                "cleanedBytes": raw.get("cleaned_html_bytes"),
                "removedElements": raw.get("removed_elements"),
                "removedAttributes": raw.get("removed_attributes"),
            },
            "nextStep": "FIELDS" if regenerating else "CATEGORY",
            "purpose": "regenerate" if regenerating else "create",
            "regenerateEbayId": regenerate_ebay_id or None,
        }
    )
    return _cors(response), 200 if reused else 201


def _validated_video_urls(values: list) -> tuple[str, ...]:
    result = []
    for value in values:
        if not isinstance(value, str):
            raise ListingContractError("videoUrls entries must be strings")
        if not is_usable_source_video_url(value):
            continue
        result.append(value.strip())
    return tuple(dict.fromkeys(result))


def init_app(app) -> None:
    app.register_blueprint(capture_api)
    from projects.seller_workspace.services.ebay.listing.bulk_api import init_app as init_bulk_api

    init_bulk_api(app)
