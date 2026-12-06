from __future__ import annotations
from projects.seller_workspace.core.database import connect_database

import json
import os
import secrets
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlencode, urlparse

from flask import Blueprint, current_app, jsonify, request

from projects.seller_workspace.core.database import DATABASE, configure_database_concurrency, sqlite3
from projects.seller_workspace.services.ebay.accounts import (
    configure_shop_api,
    create_connect_grant,
    get_connected_shop_marketplace,
    get_shop_connection,
    get_shop_enrollment_discovery,
    schedule_shop_enrollment_discovery,
    validate_encryption_configuration,
)
from projects.seller_workspace.services.ebay.api_migration import (
    ensure_api_activation_allowed,
    get_api_migration_state,
)
from projects.seller_workspace.services.ebay.api_cutover import get_api_cutover_pilot
from projects.seller_workspace.services.ebay.activity import (
    ActivityError,
    activity_aspect_resolution_metrics,
    activity_nature_counts,
    activity_view_counts,
    get_activity_event,
    list_activity_events,
    record_activity_event,
)
from projects.seller_workspace.services.ebay.performance_feedback import (
    PerformanceFeedbackError,
    latest_performance_feedback,
    performance_follow_ups_for_listings,
    record_performance_advice_feedback,
    record_performance_advice_follow_up,
)
from projects.seller_workspace.services.ebay.automatic_sync import (
    configure_automatic_sync,
    get_automatic_sync_settings,
)
from projects.seller_workspace.services.ebay.ads_automation import (
    get_ads_automation_settings,
    save_ads_automation_settings,
)
from projects.seller_workspace.services.ebay.client import EbayApiError, EbayConfigurationError
from projects.seller_workspace.services.ebay.config import load_ebay_oauth_config
from projects.seller_workspace.services.ebay.listing.capture_api import (
    MAX_CAPTURE_HTML_BYTES,
    _bearer_token,
    _shop_token_matches,
)
from projects.seller_workspace.services.ebay.listing.aspect_completion import MissingRequiredAspectsError
from projects.seller_workspace.services.ebay.listing.models import SUPPORTED_MARKETPLACES, ListingContractError
from projects.seller_workspace.services.ebay.listing.title_editor import (
    update_inline_listing_title,
)
from projects.seller_workspace.services.ebay.listing.review_workspace import (
    complete_shop_review_draft,
    get_shop_review_draft,
    list_shop_review_drafts,
    publish_shop_review_draft,
    reject_shop_review_draft,
)
from projects.seller_workspace.services.ebay.listing.validator import ListingValidationError
from projects.seller_workspace.services.ebay.listing_economics import (
    calculate_minimum_price,
    calculate_net_margin,
    calculate_required_net_margin,
    estimate_profit,
    get_listing_advertising_rates,
    get_listing_advertising_settings,
    get_product_draft_advertising_rates,
    get_marketplace_profit_settings,
    get_shop_profit_settings,
    list_marketplace_profit_settings,
    save_marketplace_profit_settings,
    save_shop_profit_settings,
)
from projects.seller_workspace.services.ebay.listing.schema import (
    MARKETPLACE_ITEM_LOCATION_SCHEMA,
    SHOP_PRICING_SCHEMA,
    SHOP_PUBLICATION_SETTINGS_SCHEMA,
)
from projects.seller_workspace.services.ebay.listing.readiness import check_seller_readiness
from projects.seller_workspace.services.ebay.listing.seller_config import (
    SellerMarketplaceConfig,
    get_enabled_seller_marketplace_configs,
    get_seller_marketplace_config,
    save_seller_marketplace_config,
)
from projects.seller_workspace.services.ebay.listing.seller_resolution import (
    auto_bind_existing_shop_marketplace_resources,
    provision_shop_marketplace_from_shared_template,
)
from projects.seller_workspace.services.ebay.listing.item_location import (
    SHARED_LOCATION_TEMPLATE_MARKETPLACES,
    configure_marketplace_item_location,
    configure_marketplace_item_location_from_shared_template,
    get_marketplace_item_location,
    import_existing_marketplace_item_location,
    list_marketplace_item_locations,
)
from projects.seller_workspace.services.ebay.listing.compliance import (
    empty_compliance,
    is_vevor,
    list_listing_compliance,
    save_manual_warranty,
)
from projects.seller_workspace.services.ebay.listing.shop_pricing import get_shop_listing_pricing, upsert_shop_listing_pricing
from projects.seller_workspace.services.ebay.listing_table_sort import (
    LISTING_SORT_COLUMNS,
    LISTING_SORT_DIRECTIONS,
    sort_listing_payloads,
)
from projects.seller_workspace.services.ebay.exchange_rates import eur_equivalent, get_eur_reference_rates
from projects.seller_workspace.services.ebay.source_currency import infer_source_currency
from projects.seller_workspace.services.ebay.sync_state import UNAVAILABLE_LISTING_PRICE
from projects.seller_workspace.services.ebay.restock_alerts import (
    RestockAlertError,
    get_listing_restock_alerts,
    set_listing_restock_alert,
)
from projects.seller_workspace.services.ebay.stock_strategy import (
    MARKETPLACE_STOCK_SETTINGS_SCHEMA,
    auto_stock_should_be_available,
    get_marketplace_stock_settings,
    list_marketplace_stock_settings,
    save_marketplace_stock_settings,
    set_listing_stock_modes,
)
from projects.seller_workspace.services.ebay.selling_limit import (
    get_selling_limit_settings,
    initialize_selling_limit_schema,
    refresh_ebay_selling_limit,
    save_selling_limit_guard,
)
from projects.seller_workspace.services.ebay.listing.shop_settings import (
    ShopIntegrationSettings,
    get_shop_integration_settings,
    save_shop_integration_settings,
)
from projects.seller_workspace.services.ebay.manual_listing_import import (
    MAX_IMPORT_BYTES,
    ManualListingImportError,
    import_seller_hub_listings,
    list_manual_shop_listings,
)
from projects.seller_workspace.services.ebay.discovered_listings import (
    DiscoveredListingError,
    get_custom_label_candidates,
    list_discovered_listing_ids,
    list_discovered_listings,
    get_discovered_listing,
    reconcile_discovered_listing_links,
)
from projects.seller_workspace.services.ebay.listing_identifier_search import (
    resolve_shop_listing_identifiers,
)
from projects.seller_workspace.services.ebay.listing_history import list_listing_history
from projects.seller_workspace.services.ebay.listing_protection import (
    get_listing_protections,
    isolate_missing_listings_after_discovery,
    ensure_protected_listings_are_discoverable,
)
from projects.seller_workspace.services.ebay.listing_association import (
    change_existing_listing_source,
    confirm_existing_product_association,
    list_existing_product_candidates,
    update_listing_product_source_url,
)
from projects.seller_workspace.services.ebay.listing_controls import (
    ignore_untracked_listing,
    pause_linked_listing,
    restore_ignored_listing,
    resume_linked_listing,
)
from projects.seller_workspace.services.ebay.initial_scrape import get_initial_scrape_requests
from projects.seller_workspace.services.ebay.listing_audit import (
    audit_shop_seller_listings,
    persist_seller_listing_audit,
    prune_missing_untracked_listings,
)
from projects.seller_workspace.services.ebay.listing_removal import (
    remove_shop_listings,
    validate_bulk_removal_confirmations,
)
from projects.seller_workspace.services.ebay.listing_pricing import (
    apply_listing_markups,
    default_markup_payload,
    get_listing_markups,
)
from projects.seller_workspace.services.ebay.listing_routes import get_listing_routes
from projects.seller_workspace.services.ebay.sku_identity import get_canonical_skus
from projects.seller_workspace.services.ebay.listing.source_adapters import resolve_source_adapter
from projects.seller_workspace.services.ebay.source_listing_association import (
    confirm_source_listing_association,
    preview_source_listing_association,
)
from projects.seller_workspace.services.ebay.shop_mode import (
    MANUAL_CSV,
    configure_shop_integration_mode,
    get_shop_integration_mode,
)
from projects.seller_workspace.services.ebay.shop_preferences import get_shop_preferences, save_default_marketplace
from projects.seller_workspace.services.ebay.review_queue import ReviewQueueError, list_review_items
from projects.seller_workspace.services.ebay.taxonomy.client import EbayTaxonomyClient
from projects.seller_workspace.services.ebay.taxonomy.repository import TaxonomyRepository
from projects.seller_workspace.services.ebay.taxonomy.resolver import LazyTaxonomyResolver
from projects.seller_workspace.services.web_auth_api import current_request_web_user
from projects.seller_workspace.services.system_health import build_system_health

shop_overview_api = Blueprint("shop_overview_api", __name__)
_ACTIVE_MANUAL_SYNC_JOB_IDS: set[str] = set()
_ACTIVE_MANUAL_SYNC_LOCK = threading.Lock()
_ACTIVE_LISTING_REFRESH_JOB_IDS: set[str] = set()
_ACTIVE_LISTING_REFRESH_LOCK = threading.Lock()
SUPPLIER_SYNC_CACHE_SECONDS = 60 * 60

MANUAL_LISTING_SYNC_SCHEMA = """
CREATE TABLE IF NOT EXISTS ebayManualListingSyncJobs (
    jobId TEXT PRIMARY KEY,
    shopId INTEGER NOT NULL,
    scope TEXT NOT NULL CHECK(scope IN ('all', 'selected')),
    status TEXT NOT NULL CHECK(status IN ('queued', 'running', 'completed', 'failed')),
    requestedItemIdsJson TEXT NOT NULL DEFAULT '[]',
    resultJson TEXT NOT NULL DEFAULT '{}',
    error TEXT,
    created INTEGER NOT NULL,
    updated INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ebayManualListingSyncJobs_shop_status
    ON ebayManualListingSyncJobs(shopId, status, updated);
"""

LISTING_REFRESH_SCHEMA = """
CREATE TABLE IF NOT EXISTS ebayListingRefreshJobs (
    jobId TEXT PRIMARY KEY,
    shopId INTEGER NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('queued', 'running', 'completed', 'failed')),
    resultJson TEXT NOT NULL DEFAULT '{}',
    error TEXT,
    created INTEGER NOT NULL,
    updated INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ebayListingRefreshJobs_shop_status
    ON ebayListingRefreshJobs(shopId, status, updated);
"""


def _database() -> str | Path:
    return current_app.config.get("EBAY_LISTING_DATABASE", DATABASE)


def _cors(response):
    response.headers["Access-Control-Allow-Origin"] = "*"
    response.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, OPTIONS"
    response.headers["Access-Control-Allow-Headers"] = "Authorization, Content-Type"
    response.headers["Access-Control-Max-Age"] = "600"
    return response


def _error(message: str, status: int, extra: dict | None = None):
    payload = {"ok": False, "error": message}
    if extra:
        payload.update(extra)
    return _cors(jsonify(payload)), status


def _taxonomy():
    configured = current_app.config.get("EBAY_LISTING_TAXONOMY")
    if configured is not None:
        return configured
    return LazyTaxonomyResolver(TaxonomyRepository(_database()), EbayTaxonomyClient())


def _authorized_shop(shop_id: int) -> bool:
    web_user = current_request_web_user(database=_database())
    if web_user is not None and shop_id in web_user.shop_ids:
        return True
    token = _bearer_token()
    return token is not None and _shop_token_matches(shop_id, token, _database())


@shop_overview_api.route("/api/shops/overview", methods=["OPTIONS"])
def shop_overview_preflight():
    return _cors(current_app.response_class(status=204))


@shop_overview_api.route("/api/shops/manual-listings/import", methods=["OPTIONS"])
def manual_listing_import_preflight():
    return _cors(current_app.response_class(status=204))


@shop_overview_api.route("/api/shops/listings", methods=["OPTIONS"])
@shop_overview_api.route("/api/shops/listings/resolve-identifiers", methods=["OPTIONS"])
def shop_listings_preflight():
    return _cors(current_app.response_class(status=204))


@shop_overview_api.route("/api/shops/listings/refresh", methods=["OPTIONS"])
def shop_listings_refresh_preflight():
    return _cors(current_app.response_class(status=204))


@shop_overview_api.route("/api/shops/listings/sync", methods=["OPTIONS"])
def shop_listings_sync_preflight():
    return _cors(current_app.response_class(status=204))


@shop_overview_api.route("/api/shops/listings/remove", methods=["OPTIONS"])
def shop_listings_remove_preflight():
    return _cors(current_app.response_class(status=204))


@shop_overview_api.route("/api/shops/listings/association", methods=["OPTIONS"])
def shop_listing_association_preflight():
    return _cors(current_app.response_class(status=204))


@shop_overview_api.route("/api/shops/listings/source-url", methods=["OPTIONS"])
def shop_listing_source_url_preflight():
    return _cors(current_app.response_class(status=204))


@shop_overview_api.route("/api/shops/listings/association-candidates", methods=["OPTIONS"])
def shop_listing_association_candidates_preflight():
    return _cors(current_app.response_class(status=204))


@shop_overview_api.route("/api/shops/listings/action", methods=["OPTIONS"])
def shop_listing_action_preflight():
    return _cors(current_app.response_class(status=204))


@shop_overview_api.route("/api/shops/listings/markup", methods=["OPTIONS"])
@shop_overview_api.route("/api/shops/listings/ads", methods=["OPTIONS"])
@shop_overview_api.route("/api/shops/listings/stock-mode", methods=["OPTIONS"])
@shop_overview_api.route("/api/shops/listings/title", methods=["OPTIONS"])
def shop_listing_markup_preflight():
    return _cors(current_app.response_class(status=204))


@shop_overview_api.route("/api/shops/listings/warranty", methods=["OPTIONS"])
@shop_overview_api.route("/api/shops/listings/restock-alert", methods=["OPTIONS"])
def shop_listing_warranty_preflight():
    return _cors(current_app.response_class(status=204))


@shop_overview_api.route("/api/shops/pricing/minimum", methods=["OPTIONS"])
def shop_pricing_minimum_preflight():
    return _cors(current_app.response_class(status=204))


@shop_overview_api.route("/api/shops/listings/source-association", methods=["OPTIONS"])
def shop_listing_source_association_preflight():
    return _cors(current_app.response_class(status=204))


@shop_overview_api.route("/api/shops/review", methods=["OPTIONS"])
def shop_review_preflight():
    return _cors(current_app.response_class(status=204))


@shop_overview_api.route("/api/shops/review/draft", methods=["OPTIONS"])
@shop_overview_api.route("/api/shops/review/draft/correct", methods=["OPTIONS"])
@shop_overview_api.route("/api/shops/review/draft/publish", methods=["OPTIONS"])
@shop_overview_api.route("/api/shops/review/draft/reject", methods=["OPTIONS"])
def shop_review_draft_preflight():
    return _cors(current_app.response_class(status=204))


@shop_overview_api.route("/api/shops/activity", methods=["OPTIONS"])
@shop_overview_api.route("/api/shops/activity/detail", methods=["OPTIONS"])
@shop_overview_api.route("/api/shops/aspects", methods=["OPTIONS"])
def shop_activity_preflight():
    return _cors(current_app.response_class(status=204))


@shop_overview_api.route("/api/shops/onboarding/connect", methods=["POST"])
def shop_onboarding_connect():
    payload = request.get_json(silent=True)
    shop_id = payload.get("shopId") if isinstance(payload, dict) else None
    if isinstance(shop_id, bool) or not isinstance(shop_id, int) or shop_id <= 0:
        return _error("shopId must be a positive integer", 400)
    if not _authorized_shop(shop_id):
        return _error("invalid shop credentials", 401)
    try:
        load_ebay_oauth_config()
        validate_encryption_configuration()
        connection = get_shop_connection(shop_id, database=str(_database()))
        if connection is not None:
            state = schedule_shop_enrollment_discovery(shop_id, database=str(_database()))
            return _cors(
                jsonify(
                    {
                        "ok": True,
                        "connected": True,
                        "discovery": {
                            "status": state.status,
                            "attemptCount": state.attempt_count,
                            "nextAttemptAt": state.next_attempt_at,
                        },
                    }
                )
            )
        grant = secrets.token_urlsafe(32)
        expires_at = int(time.time()) + 600
        create_connect_grant(shop_id, grant, expires_at, database=str(_database()))
        base_url = os.getenv("EBAY_OAUTH_PUBLIC_BASE_URL", "https://w3line.pro").rstrip("/")
        url = f"{base_url}/ebay/connect?{urlencode({'grant': grant})}"
    except (EbayConfigurationError, ValueError, ListingContractError) as exc:
        return _error(str(exc), 400)
    return _cors(jsonify({"ok": True, "connected": False, "connectUrl": url, "expiresAt": expires_at}))


@shop_overview_api.route(
    "/api/shops/onboarding/status", methods=["POST"], provide_automatic_options=False
)
def shop_onboarding_status():
    payload = request.get_json(silent=True)
    shop_id = payload.get("shopId") if isinstance(payload, dict) else None
    if isinstance(shop_id, bool) or not isinstance(shop_id, int) or shop_id <= 0:
        return _error("shopId must be a positive integer", 400)
    if not _authorized_shop(shop_id):
        return _error("invalid shop credentials", 401)
    return _cors(jsonify({"ok": True, **_onboarding_status_payload(shop_id, _database())}))


@shop_overview_api.route(
    "/api/shops/onboarding/recheck-resources",
    methods=["POST"],
    provide_automatic_options=False,
)
def shop_onboarding_recheck_resources():
    """Reconcile reusable locations and unambiguous target-account policies."""

    payload = request.get_json(silent=True)
    shop_id = payload.get("shopId") if isinstance(payload, dict) else None
    if isinstance(shop_id, bool) or not isinstance(shop_id, int) or shop_id <= 0:
        return _error("shopId must be a positive integer", 400)
    if not _authorized_shop(shop_id):
        return _error("invalid shop credentials", 401)
    if get_shop_connection(shop_id, database=str(_database())) is None:
        return _error("Connect the eBay seller account first", 400)
    copied_locations = []
    bound_policies = []
    warnings = []
    for marketplace_id in sorted(SUPPORTED_MARKETPLACES):
        try:
            copied = (
                configure_marketplace_item_location_from_shared_template(
                    shop_id, marketplace_id, database=_database()
                )
                if marketplace_id in SHARED_LOCATION_TEMPLATE_MARKETPLACES
                else None
            )
            if copied is not None:
                copied_locations.append(marketplace_id)
            bound = auto_bind_existing_shop_marketplace_resources(
                shop_id, marketplace_id, database=_database()
            )
            if bound is None:
                bound = provision_shop_marketplace_from_shared_template(
                    shop_id, marketplace_id, database=_database()
                )
            if bound is not None:
                bound_policies.append(marketplace_id)
        except (EbayApiError, EbayConfigurationError, ListingContractError, ValueError) as exc:
            warnings.append(f"{marketplace_id}: {exc}")
    return _cors(
        jsonify(
            {
                "ok": True,
                **_onboarding_status_payload(shop_id, _database()),
                "reconciliation": {
                    "copiedLocations": copied_locations,
                    "boundPolicies": bound_policies,
                    "warnings": warnings,
                },
            }
        )
    )


@shop_overview_api.route(
    "/api/shops/onboarding/marketplace-config",
    methods=["POST"],
    provide_automatic_options=False,
)
def shop_onboarding_marketplace_config():
    payload = request.get_json(silent=True)
    shop_id = payload.get("shopId") if isinstance(payload, dict) else None
    if isinstance(shop_id, bool) or not isinstance(shop_id, int) or shop_id <= 0:
        return _error("shopId must be a positive integer", 400)
    if not _authorized_shop(shop_id):
        return _error("invalid shop credentials", 401)
    marketplace_id = str(payload.get("marketplaceId") or "").strip().upper()
    if marketplace_id not in SUPPORTED_MARKETPLACES:
        return _error("a supported marketplaceId is required", 400)
    try:
        connection = get_shop_connection(shop_id, database=str(_database()))
        if connection is None:
            raise EbayConfigurationError("Connect the eBay seller account first")
        readiness = check_seller_readiness(
            shop_id, marketplace_id=marketplace_id, database=str(_database())
        )
        if not readiness.ready:
            raise ListingContractError(
                "Create the missing eBay seller resources first: "
                + ", ".join(readiness.missing)
            )
        selected = {
            "payment": str(payload.get("paymentPolicyId") or "").strip(),
            "fulfillment": str(payload.get("fulfillmentPolicyId") or "").strip(),
            "return": str(payload.get("returnPolicyId") or "").strip(),
            "fallback_return": str(payload.get("fallbackReturnPolicyId") or "").strip(),
            "location": str(payload.get("inventoryLocationKey") or "").strip(),
        }
        _require_onboarding_resource("payment policy", selected["payment"], readiness.payment_policies)
        _require_onboarding_resource(
            "fulfillment policy", selected["fulfillment"], readiness.fulfillment_policies
        )
        _require_onboarding_resource("return policy", selected["return"], readiness.return_policies)
        _require_onboarding_resource(
            "fallback return policy", selected["fallback_return"], readiness.return_policies
        )
        _require_return_payer(readiness.return_policies, selected["return"], "BUYER")
        _require_return_payer(
            readiness.return_policies, selected["fallback_return"], "SELLER"
        )
        enabled_locations = tuple(
            value for value in readiness.inventory_locations if value.status in {None, "ENABLED"}
        )
        _require_onboarding_resource(
            "enabled inventory location", selected["location"], enabled_locations
        )
        before = get_seller_marketplace_config(
            connection.account_id, marketplace_id, database=_database()
        )
        saved = save_seller_marketplace_config(
            SellerMarketplaceConfig(
                ebay_account_id=connection.account_id,
                marketplace_id=marketplace_id,
                payment_policy_id=selected["payment"],
                fulfillment_policy_id=selected["fulfillment"],
                return_policy_id=selected["return"],
                inventory_location_key=selected["location"],
                enabled=True,
                fallback_return_policy_id=selected["fallback_return"],
            ),
            database=_database(),
        )
        preferences = get_shop_preferences(shop_id, database=_database())
        if not preferences.default_marketplace_id:
            save_default_marketplace(
                shop_id,
                marketplace_id,
                available_marketplace_ids=_available_marketplace_ids(shop_id, _database()),
                database=_database(),
            )
        record_activity_event(
            shop_id,
            "settings",
            "ebay_marketplace_onboarding_configured",
            "eBay marketplace onboarding configured",
            marketplace_id=marketplace_id,
            source="seller_web",
            actor="user",
            before=(before.__dict__ if before else {}),
            after=saved.__dict__,
            database=_database(),
        )
    except (EbayApiError, EbayConfigurationError, ListingContractError, ValueError) as exc:
        return _error(str(exc), 400)
    return _cors(jsonify({"ok": True, **_onboarding_status_payload(shop_id, _database())}))


@shop_overview_api.route(
    "/api/shops/onboarding/activate-api",
    methods=["POST"],
    provide_automatic_options=False,
)
def shop_onboarding_activate_api():
    payload = request.get_json(silent=True)
    shop_id = payload.get("shopId") if isinstance(payload, dict) else None
    if isinstance(shop_id, bool) or not isinstance(shop_id, int) or shop_id <= 0:
        return _error("shopId must be a positive integer", 400)
    if not _authorized_shop(shop_id):
        return _error("invalid shop credentials", 401)
    if payload.get("confirmation") != f"ENABLE-API-WRITES-{shop_id}":
        return _error("Explicit API write confirmation is required", 400)
    try:
        status = _onboarding_status_payload(shop_id, _database())
        if not status["canActivateApiWrites"]:
            remaining = [
                step["label"] for step in status["steps"] if step["state"] != "complete"
            ]
            raise EbayConfigurationError(
                "Complete every onboarding prerequisite first: " + ", ".join(remaining)
            )
        ensure_api_activation_allowed(shop_id, database=_database())
        configure_shop_integration_mode(shop_id, "api", database=_database())
        configure_shop_api(
            shop_id,
            True,
            "api",
            max_updates_per_run=50,
            allow_zero_quantity=True,
            database=str(_database()),
        )
        configure_automatic_sync(shop_id, True, database=_database())
        save_shop_integration_settings(
            ShopIntegrationSettings(shop_id=shop_id, integration_validated=True),
            database=_database(),
        )
        record_activity_event(
            shop_id,
            "settings",
            "ebay_api_writes_enabled",
            "eBay API writes enabled after onboarding validation",
            source="seller_web",
            actor="user",
            before={"apiEnabled": False},
            after={
                "apiEnabled": True,
                "automaticPriceStockEnabled": True,
                "maxUpdatesPerRun": 50,
                "allowZeroQuantity": True,
            },
            database=_database(),
        )
    except (EbayApiError, EbayConfigurationError, ListingContractError, ValueError) as exc:
        return _error(str(exc), 400)
    return _cors(jsonify({"ok": True, **_onboarding_status_payload(shop_id, _database())}))


@shop_overview_api.route("/api/shops/onboarding/default-marketplace", methods=["PUT"])
def shop_onboarding_default_marketplace():
    payload = request.get_json(silent=True)
    shop_id = payload.get("shopId") if isinstance(payload, dict) else None
    marketplace_id = payload.get("marketplaceId") if isinstance(payload, dict) else None
    if isinstance(shop_id, bool) or not isinstance(shop_id, int) or shop_id <= 0:
        return _error("shopId must be a positive integer", 400)
    if not _authorized_shop(shop_id):
        return _error("invalid shop credentials", 401)
    try:
        before = get_shop_preferences(shop_id, database=_database())
        saved = save_default_marketplace(
            shop_id,
            str(marketplace_id or ""),
            available_marketplace_ids=_available_marketplace_ids(shop_id, _database()),
            database=_database(),
        )
        record_activity_event(
            shop_id,
            "settings",
            "default_marketplace_updated",
            "Default marketplace updated",
            subject_id=saved.default_marketplace_id,
            source="seller_web",
            before={"defaultMarketplaceId": before.default_marketplace_id},
            after={"defaultMarketplaceId": saved.default_marketplace_id},
            database=_database(),
        )
    except ListingContractError as exc:
        return _error(str(exc), 400)
    return _cors(
        jsonify(
            {
                "ok": True,
                "shopId": shop_id,
                "defaultMarketplaceId": saved.default_marketplace_id,
            }
        )
    )


@shop_overview_api.route("/api/shops/settings", methods=["GET", "PUT"])
def shop_settings():
    payload = request.get_json(silent=True) if request.method == "PUT" else None
    raw_shop_id = payload.get("shopId") if isinstance(payload, dict) else request.args.get("shopId")
    try:
        shop_id = int(raw_shop_id)
    except (TypeError, ValueError):
        return _error("shopId must be a positive integer", 400)
    if shop_id <= 0 or not _authorized_shop(shop_id):
        return _error("invalid shop credentials", 401)
    _initialize_editable_shop_settings(_database())
    if request.method == "GET":
        return _cors(jsonify({"ok": True, **_shop_settings_payload(shop_id, _database())}))
    if not isinstance(payload, dict):
        return _error("a JSON object is required", 400)
    before = _shop_settings_payload(shop_id, _database())
    try:
        shop_name = None
        if "name" in payload:
            shop_name = str(payload.get("name") or "").strip()
            if not shop_name or len(shop_name) > 80:
                raise ListingContractError("shop name must contain between 1 and 80 characters")
        quantity = int(payload.get("defaultQuantity"))
        if isinstance(payload.get("defaultQuantity"), bool) or not 1 <= quantity <= 999:
            raise ListingContractError("default quantity must be between 1 and 999")
        if payload.get("sellingLimitGuard") not in {None, ""}:
            save_selling_limit_guard(
                shop_id,
                payload["sellingLimitGuard"],
                payload.get("sellingLimitCurrency"),
                database=_database(),
            )
        with connect_database(_database()) as conn:
            if conn.execute("SELECT 1 FROM shopParameters WHERE shopId=?", (shop_id,)).fetchone() is None:
                raise ListingContractError("shop parameters are missing")
        raw_locations = payload.get("itemLocations")
        available_marketplaces = _available_marketplace_ids(shop_id, _database())
        connection = get_shop_connection(shop_id, database=str(_database()))
        if raw_locations is not None:
            if not isinstance(raw_locations, list):
                raise ListingContractError("itemLocations must be an array")
            if connection is None and raw_locations:
                raise ListingContractError("connect the shop to eBay before saving item locations")
            if connection is not None:
                available_marketplaces.update(
                    config.marketplace_id
                    for config in get_enabled_seller_marketplace_configs(
                        connection.account_id, database=_database()
                    )
                )
            for raw_location in raw_locations:
                if not isinstance(raw_location, dict):
                    raise ListingContractError("each item location must be an object")
                marketplace_id = str(raw_location.get("marketplaceId") or "").strip().upper()
                if marketplace_id not in available_marketplaces:
                    raise ListingContractError(
                        f"item location marketplace was not discovered for this shop: {marketplace_id}"
                    )
                configure_marketplace_item_location(
                    shop_id,
                    marketplace_id,
                    raw_location,
                    database=_database(),
                )
        raw_marketplace_profit = payload.get("marketplaceProfitSettings")
        if raw_marketplace_profit is not None:
            if not isinstance(raw_marketplace_profit, list):
                raise ListingContractError("marketplaceProfitSettings must be an array")
            if connection is not None:
                available_marketplaces.update(
                    config.marketplace_id
                    for config in get_enabled_seller_marketplace_configs(
                        connection.account_id, database=_database()
                    )
                )
            for raw_profit in raw_marketplace_profit:
                if not isinstance(raw_profit, dict):
                    raise ListingContractError("each marketplace profit setting must be an object")
                marketplace_id = str(raw_profit.get("marketplaceId") or "").strip().upper()
                if marketplace_id not in available_marketplaces:
                    raise ListingContractError(
                        f"profit marketplace was not discovered for this shop: {marketplace_id}"
                    )
                required = ("ebayVariableFeeRate", "ebayFixedFee", "defaultAdvertisingRate")
                if any(raw_profit.get(field) in {None, ""} for field in required):
                    raise ListingContractError(
                        f"all profit calculation fields are required for {marketplace_id}"
                    )
                current_marketplace_profit = get_marketplace_profit_settings(
                    shop_id, marketplace_id, database=_database()
                )
                save_marketplace_profit_settings(
                    shop_id,
                    marketplace_id,
                    raw_profit["ebayVariableFeeRate"],
                    raw_profit["ebayFixedFee"],
                    raw_profit["defaultAdvertisingRate"],
                    raw_profit.get("minimumNetMargin")
                    or (
                        format(current_marketplace_profit.minimum_net_margin, "f")
                        if current_marketplace_profit else "17"
                    ),
                    margin_coefficient=raw_profit.get("marginCoefficient")
                    or (
                        format(current_marketplace_profit.margin_coefficient, "f")
                        if current_marketplace_profit else "0.5"
                    ),
                    margin_base=raw_profit.get("marginBase")
                    or (
                        format(current_marketplace_profit.margin_base, "f")
                        if current_marketplace_profit else "7"
                    ),
                    maximum_advertising_rate=raw_profit.get("maximumAdvertisingRate")
                    or (
                        format(current_marketplace_profit.maximum_advertising_rate, "f")
                        if current_marketplace_profit else "4"
                    ),
                    database=_database(),
                )
                automation = raw_profit.get("adsAutomation")
                if automation is not None:
                    if not isinstance(automation, dict):
                        raise ListingContractError("adsAutomation must be an object")
                    current_automation = get_ads_automation_settings(
                        shop_id, marketplace_id, database=_database()
                    )
                    save_ads_automation_settings(
                        shop_id,
                        marketplace_id,
                        enabled=automation.get("enabled", current_automation.enabled),
                        review_window_days=automation.get(
                            "reviewWindowDays", current_automation.review_window_days
                        ),
                        cooldown_days=automation.get(
                            "cooldownDays", current_automation.cooldown_days
                        ),
                        step_rate=automation.get(
                            "stepRate", format(current_automation.step_rate, "f")
                        ),
                        database=_database(),
                    )
        raw_marketplace_stock = payload.get("marketplaceStockSettings")
        if raw_marketplace_stock is not None:
            if not isinstance(raw_marketplace_stock, list):
                raise ListingContractError("marketplaceStockSettings must be an array")
            for raw_stock in raw_marketplace_stock:
                if not isinstance(raw_stock, dict):
                    raise ListingContractError("each marketplace stock setting must be an object")
                marketplace_id = str(raw_stock.get("marketplaceId") or "").strip().upper()
                if marketplace_id not in available_marketplaces:
                    raise ListingContractError(
                        f"stock marketplace was not discovered for this shop: {marketplace_id}"
                    )
                save_marketplace_stock_settings(
                    shop_id,
                    marketplace_id,
                    raw_stock.get("shippingDelayBusinessDays"),
                    raw_stock.get("minimumAutoStockConfidence"),
                    raw_stock.get("defaultStockMode", "Suiveur"),
                    database=_database(),
                )
        raw_business_policies = payload.get("businessPolicies")
        if raw_business_policies is not None:
            if not isinstance(raw_business_policies, list):
                raise ListingContractError("businessPolicies must be an array")
            if connection is None:
                raise ListingContractError("connect the shop to eBay before saving policies")
            for raw_policies in raw_business_policies:
                if not isinstance(raw_policies, dict):
                    raise ListingContractError("each business policy setting must be an object")
                marketplace_id = str(raw_policies.get("marketplaceId") or "").strip().upper()
                if marketplace_id not in SUPPORTED_MARKETPLACES:
                    raise ListingContractError("Select a supported policy marketplace")
                readiness = check_seller_readiness(
                    shop_id, marketplace_id=marketplace_id, database=str(_database())
                )
                payment_id = str(raw_policies.get("paymentPolicyId") or "").strip()
                fulfillment_id = str(raw_policies.get("fulfillmentPolicyId") or "").strip()
                return_id = str(raw_policies.get("returnPolicyId") or "").strip()
                fallback_id = str(raw_policies.get("fallbackReturnPolicyId") or "").strip()
                _require_onboarding_resource("payment policy", payment_id, readiness.payment_policies)
                _require_onboarding_resource(
                    "fulfillment policy", fulfillment_id, readiness.fulfillment_policies
                )
                _require_onboarding_resource("return policy", return_id, readiness.return_policies)
                _require_onboarding_resource(
                    "fallback return policy", fallback_id, readiness.return_policies
                )
                _require_return_payer(readiness.return_policies, return_id, "BUYER")
                _require_return_payer(readiness.return_policies, fallback_id, "SELLER")
                current = get_seller_marketplace_config(
                    connection.account_id, marketplace_id, database=_database()
                )
                if current is None:
                    raise ListingContractError(
                        f"Complete onboarding for {marketplace_id} before changing its policies"
                    )
                updated_config = SellerMarketplaceConfig(
                    ebay_account_id=connection.account_id,
                    marketplace_id=marketplace_id,
                    payment_policy_id=payment_id,
                    fulfillment_policy_id=fulfillment_id,
                    return_policy_id=return_id,
                    inventory_location_key=current.inventory_location_key,
                    enabled=current.enabled,
                    fallback_return_policy_id=fallback_id,
                )
                if updated_config != current:
                    save_seller_marketplace_config(
                        updated_config,
                        database=_database(),
                    )
                    record_activity_event(
                        shop_id,
                        "settings",
                        "ebay_business_policies_updated",
                        "eBay Business Policies updated",
                        marketplace_id=marketplace_id,
                        source="web_settings",
                        actor="user",
                        before=current.__dict__,
                        after=updated_config.__dict__,
                        details={"fallbackUse": "ebay_category_requirement_21920443"},
                        database=_database(),
                    )
        current_pricing = get_shop_listing_pricing(shop_id, database=_database())
        pricing_mode = payload.get("defaultPricingMode")
        if pricing_mode in {None, ""}:
            pricing_mode = (
                current_pricing.default_pricing_mode if current_pricing else "percent"
            )
        amount = payload.get("defaultAmount")
        if "defaultAmount" not in payload and current_pricing is not None:
            amount = (
                format(current_pricing.default_amount, "f")
                if current_pricing.default_amount is not None
                else None
            )
        pricing = upsert_shop_listing_pricing(
            shop_id,
            payload.get("defaultMargin"),
            payload.get("currencyCode"),
            default_pricing_mode=pricing_mode,
            default_amount=amount,
            database=_database(),
        )
        profit_fields = (
            "ebayVariableFeeRate", "ebayFixedFee", "defaultAdvertisingRate"
        )
        supplied_profit_values = [payload.get(field) for field in profit_fields]
        if any(value not in {None, ""} for value in supplied_profit_values):
            if any(value in {None, ""} for value in supplied_profit_values):
                raise ListingContractError(
                    "all three profit estimation fields must be supplied"
                )
            current_profit = get_shop_profit_settings(shop_id, database=_database())
            save_shop_profit_settings(
                shop_id,
                payload["ebayVariableFeeRate"],
                payload["ebayFixedFee"],
                payload["defaultAdvertisingRate"],
                payload.get("minimumNetMargin")
                or (
                    format(current_profit.minimum_net_margin, "f")
                    if current_profit
                    else "17"
                ),
                margin_coefficient=payload.get("marginCoefficient")
                or (
                    format(current_profit.margin_coefficient, "f")
                    if current_profit
                    else "0.5"
                ),
                margin_base=payload.get("marginBase")
                or (
                    format(current_profit.margin_base, "f")
                    if current_profit
                    else "7"
                ),
                maximum_advertising_rate=payload.get("maximumAdvertisingRate")
                or (
                    format(current_profit.maximum_advertising_rate, "f")
                    if current_profit
                    else "4"
                ),
                database=_database(),
            )
        with connect_database(_database()) as conn:
            cursor = conn.execute(
                "UPDATE shopParameters SET name=COALESCE(?, name), defaultQuantity=?, updated=strftime('%s','now') WHERE shopId=?",
                (shop_name, quantity, shop_id),
            )
        if cursor.rowcount != 1:
            raise ListingContractError("unable to update shop parameters")
    except (EbayApiError, EbayConfigurationError, ListingContractError, TypeError, ValueError) as exc:
        return _error(str(exc), 400)
    after = _shop_settings_payload(shop_id, _database())
    record_activity_event(
        shop_id,
        "settings",
        "defaults_updated",
        "Shop defaults updated",
        source="web_settings",
        actor="user",
        before={"name": before["name"], **before["defaults"]},
        after={"name": after["name"], **after["defaults"]},
        details={"pricing": str(pricing.default_margin)},
        database=_database(),
    )
    return _cors(jsonify({"ok": True, **after}))


@shop_overview_api.route("/api/shops/settings/business-policies", methods=["GET"])
def shop_business_policies():
    try:
        shop_id = int(request.args.get("shopId"))
    except (TypeError, ValueError):
        return _error("shopId must be a positive integer", 400)
    if shop_id <= 0 or not _authorized_shop(shop_id):
        return _error("invalid shop credentials", 401)
    connection = get_shop_connection(shop_id, database=str(_database()))
    if connection is None:
        return _cors(jsonify({"ok": True, "shopId": shop_id, "marketplaces": []}))
    values = []
    for marketplace_id in sorted(SUPPORTED_MARKETPLACES):
        config = get_seller_marketplace_config(
            connection.account_id, marketplace_id, database=_database()
        )
        try:
            readiness = check_seller_readiness(
                shop_id, marketplace_id=marketplace_id, database=str(_database())
            )
            values.append({
                "marketplaceId": marketplace_id,
                "configured": config.__dict__ if config else None,
                "paymentPolicies": [value.__dict__ for value in readiness.payment_policies],
                "fulfillmentPolicies": [value.__dict__ for value in readiness.fulfillment_policies],
                "returnPolicies": [value.__dict__ for value in readiness.return_policies],
                "error": None,
            })
        except (EbayApiError, EbayConfigurationError, ValueError) as exc:
            values.append({
                "marketplaceId": marketplace_id,
                "configured": config.__dict__ if config else None,
                "paymentPolicies": [], "fulfillmentPolicies": [], "returnPolicies": [],
                "error": str(exc),
            })
    return _cors(jsonify({"ok": True, "shopId": shop_id, "marketplaces": values}))


@shop_overview_api.route(
    "/api/shops/settings/selling-limit/refresh", methods=["POST"], provide_automatic_options=False
)
def refresh_shop_selling_limit():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return _error("a JSON object is required", 400)
    shop_id = payload.get("shopId")
    if isinstance(shop_id, bool) or not isinstance(shop_id, int) or shop_id <= 0:
        return _error("shopId must be a positive integer", 400)
    if not _authorized_shop(shop_id):
        return _error("invalid shop credentials", 401)
    return _cors(
        jsonify(
            {
                "ok": True,
                "shopId": shop_id,
                "sellingLimit": refresh_ebay_selling_limit(
                    shop_id, database=_database(), force=payload.get("force") is True
                ),
            }
        )
    )


@shop_overview_api.route("/api/shops/activity", methods=["POST"], provide_automatic_options=False)
def shop_activity():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return _error("a JSON object is required", 400)
    shop_id = payload.get("shopId")
    if isinstance(shop_id, bool) or not isinstance(shop_id, int) or shop_id <= 0:
        return _error("shopId must be a positive integer", 400)
    if not _authorized_shop(shop_id):
        return _error("invalid shop credentials", 401)
    limit, offset = payload.get("limit", 50), payload.get("offset", 0)
    if any(isinstance(value, bool) or not isinstance(value, int) for value in (limit, offset)):
        return _error("limit and offset must be integers", 400)
    try:
        events, total = list_activity_events(
            shop_id,
            category=_optional_filter(payload, "category"),
            nature=_optional_filter(payload, "nature"),
            view=str(payload.get("view") or "important"),
            search=str(payload.get("search") or ""),
            limit=limit,
            offset=offset,
            database=_database(),
        )
        nature_counts = activity_nature_counts(shop_id, database=_database())
        view_counts = activity_view_counts(shop_id, database=_database())
        from projects.seller_workspace.services.ebay.performance_collection import describe_proven_capabilities

        capabilities = describe_proven_capabilities(shop_id, database=_database())
    except (ActivityError, DiscoveredListingError) as exc:
        return _error(str(exc), 400)
    except sqlite3.OperationalError as exc:
        if "locked" in str(exc).lower():
            return _error("Activity is temporarily busy during synchronization; retry shortly.", 503)
        raise
    response = jsonify(
        {
            "ok": True,
            "shopId": shop_id,
            "events": [event.to_summary_dict() for event in events],
            "natureCounts": nature_counts,
            "viewCounts": view_counts,
            "capabilities": capabilities,
            "pagination": {
                "limit": limit,
                "offset": offset,
                "total": total,
                "hasMore": offset + len(events) < total,
            },
        }
    )
    return _cors(response)


@shop_overview_api.post("/api/shops/aspects")
def shop_aspects():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return _error("a JSON object is required", 400)
    shop_id = payload.get("shopId")
    if isinstance(shop_id, bool) or not isinstance(shop_id, int) or shop_id <= 0:
        return _error("shopId must be a positive integer", 400)
    if not _authorized_shop(shop_id):
        return _error("invalid shop credentials", 401)
    try:
        metrics = activity_aspect_resolution_metrics(
            shop_id, days=30, database=_database()
        )
    except ActivityError as exc:
        return _error(str(exc), 400)
    except sqlite3.OperationalError as exc:
        if "locked" in str(exc).lower():
            return _error("Aspect metrics are temporarily busy; retry shortly.", 503)
        raise
    return _cors(
        jsonify(
            {
                "ok": True,
                "shopId": shop_id,
                "periodDays": 30,
                "aspectResolutionMetrics": metrics,
            }
        )
    )


@shop_overview_api.post("/api/shops/performance")
def shop_performance():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return _error("a JSON object is required", 400)
    shop_id = payload.get("shopId")
    if isinstance(shop_id, bool) or not isinstance(shop_id, int) or shop_id <= 0:
        return _error("shopId must be a positive integer", 400)
    if not _authorized_shop(shop_id):
        return _error("invalid shop credentials", 401)
    limit = payload.get("limit", 100)
    offset = payload.get("offset", 0)
    if any(isinstance(value, bool) or not isinstance(value, int) for value in (limit, offset)):
        return _error("limit and offset must be integers", 400)
    from projects.seller_workspace.services.ebay.performance_collection import (
        PerformanceCollectionError,
        list_shop_day_performance,
        list_shop_period_performance,
    )

    try:
        start_day = str(payload.get("startDay") or "").strip()
        end_day = str(payload.get("endDay") or "").strip()
        common = {
            "marketplace_id": str(payload.get("marketplaceId") or ""),
            "search": str(payload.get("search") or ""),
            "limit": limit,
            "offset": offset,
            "database": _database(),
            "refund_attachment": str(payload.get("refundAttachment") or "sale"),
            "sort_by": str(payload.get("sortBy") or ""),
            "sort_direction": str(payload.get("sortDirection") or "asc"),
            "advice_group": str(payload.get("adviceGroup") or ""),
        }
        if start_day and end_day and (start_day != end_day or common["sort_by"] or common["advice_group"]):
            page = list_shop_period_performance(
                shop_id,
                start_day=start_day,
                end_day=end_day,
                force_refresh=payload.get("forceRefresh") is True,
                **common,
            )
        else:
            selected_day = start_day or end_day or str(payload.get("day") or "") or None
            daily_common = {key: value for key, value in common.items() if key not in {"sort_by", "sort_direction", "advice_group"}}
            page = list_shop_day_performance(shop_id, day=selected_day, **daily_common)
            if page["day"]:
                scored = list_shop_period_performance(
                    shop_id,
                    start_day=page["day"],
                    end_day=page["day"],
                    marketplace_id=common["marketplace_id"],
                    search=common["search"],
                    limit=limit,
                    offset=offset,
                    database=_database(),
                    refund_attachment=common["refund_attachment"],
                    sort_by=common["sort_by"],
                    sort_direction=common["sort_direction"],
                    advice_group=common["advice_group"],
                    force_refresh=payload.get("forceRefresh") is True,
                )
                score_by_id = {
                    row["ebayId"]: row.get("diagnosticScore") for row in scored["rows"]
                }
                for row in page["rows"]:
                    row["diagnosticScore"] = score_by_id.get(row["ebayId"], {
                        "state": "insufficient_data", "label": "—",
                    })
                advice_by_id = {
                    row["ebayId"]: row.get("performanceAdvice") for row in scored["rows"]
                }
                for row in page["rows"]:
                    row["performanceAdvice"] = advice_by_id.get(row["ebayId"])
                page["period"] = scored["period"]
                page["adviceSummary"] = scored.get("adviceSummary")
    except PerformanceCollectionError as exc:
        return _error(str(exc), 400)
    except sqlite3.OperationalError as exc:
        if "locked" in str(exc).lower():
            return _error("Performance is temporarily busy; retry shortly.", 503)
        raise
    total = int(page["total"])
    recommendation_ids = [
        str((row.get("performanceAdvice") or {}).get("recommendationId") or "")
        for row in page["rows"]
    ]
    feedback_by_id = latest_performance_feedback(
        shop_id, recommendation_ids, database=_database()
    )
    follow_up_by_ebay_id = performance_follow_ups_for_listings(
        shop_id,
        [str(row.get("ebayId") or "") for row in page["rows"]],
        database=_database(),
    )
    for row in page["rows"]:
        advice = row.get("performanceAdvice") or {}
        advice["operatorFeedback"] = feedback_by_id.get(
            str(advice.get("recommendationId") or "")
        )
        row["performanceFollowUp"] = follow_up_by_ebay_id.get(str(row.get("ebayId") or ""))
    return _cors(
        jsonify(
            {
                "ok": True,
                "shopId": shop_id,
                "day": page["day"],
                "days": page["days"],
                "period": page.get("period"),
                "summary": page["summary"],
                "aggregate": page.get("aggregate"),
                "adviceSummary": page.get("adviceSummary"),
                "refundAttachment": page.get("refundAttachment") or "sale",
                "refunds": page.get("refunds"),
                "rows": page["rows"],
                "cache": page.get("cache"),
                "pagination": {
                    "limit": page["limit"],
                    "offset": page["offset"],
                    "total": total,
                    "hasMore": page["offset"] + len(page["rows"]) < total,
                },
            }
        )
    )


@shop_overview_api.post("/api/shops/performance/feedback")
def shop_performance_feedback():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return _error("a JSON object is required", 400)
    shop_id = payload.get("shopId")
    if isinstance(shop_id, bool) or not isinstance(shop_id, int) or shop_id <= 0:
        return _error("shopId must be a positive integer", 400)
    user = current_request_web_user(database=_database())
    if user is None:
        return _error("authentication required", 401)
    if shop_id not in user.shop_ids:
        return _error("shop is not available to this user", 403)
    try:
        saved = record_performance_advice_feedback(
            shop_id,
            payload.get("ebayId"),
            payload.get("recommendation"),
            feedback=str(payload.get("feedback") or ""),
            reasons=payload.get("reasons") if isinstance(payload.get("reasons"), list) else (),
            comment=str(payload.get("comment") or ""),
            action_planned=payload.get("actionPlanned", False),
            request_id=str(payload.get("requestId") or ""),
            actor=user.email,
            marketplace_id=str(payload.get("marketplaceId") or ""),
            evidence=payload.get("evidence") if isinstance(payload.get("evidence"), dict) else None,
            database=_database(),
        )
    except PerformanceFeedbackError as exc:
        return _error(str(exc), 400)
    follow_up = performance_follow_ups_for_listings(
        shop_id, [str(payload.get("ebayId") or "")], database=_database()
    ).get(str(payload.get("ebayId") or ""))
    return _cors(jsonify({"ok": True, "feedback": saved, "performanceFollowUp": follow_up}))


@shop_overview_api.post("/api/shops/performance/follow-up")
def shop_performance_follow_up():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return _error("a JSON object is required", 400)
    shop_id = payload.get("shopId")
    if isinstance(shop_id, bool) or not isinstance(shop_id, int) or shop_id <= 0:
        return _error("shopId must be a positive integer", 400)
    user = current_request_web_user(database=_database())
    if user is None:
        return _error("authentication required", 401)
    if shop_id not in user.shop_ids:
        return _error("shop is not available to this user", 403)
    try:
        saved = record_performance_advice_follow_up(
            shop_id,
            payload.get("ebayId"),
            payload.get("initialFeedbackEventId"),
            outcome=str(payload.get("outcome") or ""),
            action_performed=payload.get("actionPerformed", False),
            action_type=str(payload.get("actionType") or ""),
            action_date=str(payload.get("actionDate") or ""),
            comment=str(payload.get("comment") or ""),
            current_evidence=(
                payload.get("currentEvidence")
                if isinstance(payload.get("currentEvidence"), dict) else None
            ),
            request_id=str(payload.get("requestId") or ""),
            actor=user.email,
            marketplace_id=str(payload.get("marketplaceId") or ""),
            database=_database(),
        )
    except PerformanceFeedbackError as exc:
        return _error(str(exc), 400)
    return _cors(jsonify({"ok": True, "followUp": saved}))


@shop_overview_api.post("/api/shops/sales")
def shop_sales():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return _error("a JSON object is required", 400)
    user = current_request_web_user(database=_database())
    if user is None:
        return _error("authentication required", 401)
    selected_shop = payload.get("shopId")
    if isinstance(selected_shop, bool) or not isinstance(selected_shop, int) or selected_shop <= 0:
        return _error("shopId must be a positive integer", 400)
    if selected_shop not in user.shop_ids:
        return _error("shop is not available to this user", 403)
    limit = payload.get("limit", 200)
    offset = payload.get("offset", 0)
    if any(isinstance(value, bool) or not isinstance(value, int) for value in (limit, offset)):
        return _error("limit and offset must be integers", 400)
    from projects.seller_workspace.services.ebay.sales import SalesError, list_month_sales

    try:
        page = list_month_sales(
            user.shop_ids,
            shop_id=selected_shop,
            marketplace_id=str(payload.get("marketplaceId") or ""),
            year=payload.get("year"),
            month=payload.get("month"),
            limit=limit,
            offset=offset,
            database=_database(),
        )
    except (SalesError, TypeError, ValueError) as exc:
        return _error(str(exc), 400)
    except sqlite3.OperationalError as exc:
        if "locked" in str(exc).lower():
            return _error("Sales is temporarily busy; retry shortly.", 503)
        raise
    return _cors(jsonify({"ok": True, **page}))


@shop_overview_api.post("/api/shops/sales-categories")
def shop_sales_categories():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return _error("a JSON object is required", 400)
    user = current_request_web_user(database=_database())
    if user is None:
        return _error("authentication required", 401)
    selected_shop = payload.get("shopId")
    if isinstance(selected_shop, bool) or not isinstance(selected_shop, int) or selected_shop <= 0:
        return _error("shopId must be a positive integer", 400)
    if selected_shop not in user.shop_ids:
        return _error("shop is not available to this user", 403)
    days = payload.get("days", 90)
    if isinstance(days, bool) or not isinstance(days, int):
        return _error("days must be an integer", 400)
    from projects.seller_workspace.services.ebay.sales_categories import (
        SalesCategoryError,
        analyze_sales_categories,
    )

    try:
        report = analyze_sales_categories(
            user.shop_ids,
            shop_id=selected_shop,
            days=days,
            marketplace_id=str(payload.get("marketplaceId") or ""),
            database=_database(),
        )
    except SalesCategoryError as exc:
        return _error(str(exc), 400)
    except sqlite3.OperationalError as exc:
        if "locked" in str(exc).lower():
            return _error("Sales categories is temporarily busy; retry shortly.", 503)
        raise
    return _cors(jsonify({"ok": True, **report}))


@shop_overview_api.post("/api/shops/performance/month")
def shop_performance_month():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return _error("a JSON object is required", 400)
    shop_id = payload.get("shopId")
    if isinstance(shop_id, bool) or not isinstance(shop_id, int) or shop_id <= 0:
        return _error("shopId must be a positive integer", 400)
    if not _authorized_shop(shop_id):
        return _error("invalid shop credentials", 401)
    from projects.seller_workspace.services.ebay.performance_collection import (
        PerformanceCollectionError,
        listing_month_performance,
    )

    try:
        page = listing_month_performance(
            shop_id,
            str(payload.get("ebayId") or ""),
            str(payload.get("startMonth") or payload.get("month") or ""),
            end_month=str(payload.get("endMonth") or payload.get("month") or ""),
            through_day=str(payload.get("endDay") or "") or None,
            database=_database(),
        )
    except PerformanceCollectionError as exc:
        return _error(str(exc), 400)
    except sqlite3.OperationalError as exc:
        if "locked" in str(exc).lower():
            return _error("Performance is temporarily busy; retry shortly.", 503)
        raise
    if page is None:
        return _error("listing was not found for this shop", 404)
    advice = page.get("performanceAdvice") or {}
    recommendation_id = str(advice.get("recommendationId") or "")
    if recommendation_id:
        advice["operatorFeedback"] = latest_performance_feedback(
            shop_id, [recommendation_id], database=_database()
        ).get(recommendation_id)
        page["performanceAdvice"] = advice
    page["performanceFollowUp"] = performance_follow_ups_for_listings(
        shop_id, [str(payload.get("ebayId") or "")], database=_database()
    ).get(str(payload.get("ebayId") or ""))
    return _cors(jsonify({"ok": True, "shopId": shop_id, **page}))


@shop_overview_api.post("/api/shops/activity/detail")
def shop_activity_detail():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return _error("a JSON object is required", 400)
    shop_id, event_id = payload.get("shopId"), payload.get("eventId")
    if any(
        isinstance(value, bool) or not isinstance(value, int) or value <= 0
        for value in (shop_id, event_id)
    ):
        return _error("shopId and eventId must be positive integers", 400)
    if not _authorized_shop(shop_id):
        return _error("invalid shop credentials", 401)
    try:
        event = get_activity_event(shop_id, event_id, database=_database())
    except ActivityError as exc:
        return _error(str(exc), 400)
    if event is None:
        return _error("activity event not found", 404)
    return _cors(jsonify({"ok": True, "event": event.to_dict()}))


@shop_overview_api.route("/api/shops/review", methods=["POST"], provide_automatic_options=False)
def shop_review():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return _error("a JSON object is required", 400)
    shop_id = payload.get("shopId")
    if isinstance(shop_id, bool) or not isinstance(shop_id, int) or shop_id <= 0:
        return _error("shopId must be a positive integer", 400)
    if not _authorized_shop(shop_id):
        return _error("invalid shop credentials", 401)
    limit = payload.get("limit", 50)
    offset = payload.get("offset", 0)
    if isinstance(limit, bool) or not isinstance(limit, int):
        return _error("limit must be an integer", 400)
    if isinstance(offset, bool) or not isinstance(offset, int):
        return _error("offset must be an integer", 400)
    try:
        status = _optional_filter(payload, "status") or "open"
        items, total = list_review_items(
            shop_id,
            source=_optional_filter(payload, "source"),
            status=status,
            severity=_optional_filter(payload, "severity"),
            limit=limit,
            offset=offset,
            database=_database(),
        )
    except (DiscoveredListingError, ReviewQueueError) as exc:
        return _error(str(exc), 400)
    response = jsonify(
        {
            "ok": True,
            "shopId": shop_id,
            "drafts": list_shop_review_drafts(shop_id, database=_database()) if status == "open" else [],
            "reviewItems": [item.to_dict() for item in items],
            "pagination": {
                "limit": limit,
                "offset": offset,
                "total": total,
                "hasMore": offset + len(items) < total,
            },
        }
    )
    return _cors(response)


def _review_draft_request():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return None, _error("a JSON object is required", 400)
    shop_id = payload.get("shopId")
    draft_id = payload.get("listingDraftId")
    if isinstance(shop_id, bool) or not isinstance(shop_id, int) or shop_id <= 0:
        return None, _error("shopId must be a positive integer", 400)
    if not _authorized_shop(shop_id):
        return None, _error("invalid shop credentials", 401)
    if isinstance(draft_id, bool) or not isinstance(draft_id, int) or draft_id <= 0:
        return None, _error("listingDraftId must be a positive integer", 400)
    return (payload, shop_id, draft_id), None


def _review_draft_error(exc):
    if isinstance(exc, PermissionError):
        return _error(str(exc), 401)
    if isinstance(exc, MissingRequiredAspectsError):
        return _error(str(exc), 409, exc.to_api_extra())
    if isinstance(exc, ListingValidationError):
        return _error(
            str(exc),
            422,
            {
                "code": "listing_invalid",
                "issues": [
                    {"code": issue.code, "field": issue.field, "message": issue.message}
                    for issue in exc.issues
                ],
            },
        )
    if isinstance(exc, (ListingContractError, ValueError)):
        extra = {}
        message = str(exc)
        if "source URL" in message:
            extra = {"code": "source_url_missing"}
        return _error(message, 422, extra or None)
    if isinstance(exc, (EbayApiError, EbayConfigurationError)):
        return _error(str(exc), 502, {"code": "publish_failed"})
    raise exc


@shop_overview_api.route("/api/shops/review/draft", methods=["POST"], provide_automatic_options=False)
def shop_review_draft():
    parsed, error = _review_draft_request()
    if error is not None:
        return error
    _, shop_id, draft_id = parsed
    try:
        detail = get_shop_review_draft(shop_id, draft_id, _taxonomy(), database=_database())
    except Exception as exc:
        return _review_draft_error(exc)
    return _cors(jsonify({"ok": True, "draft": detail}))


@shop_overview_api.route(
    "/api/shops/review/draft/correct", methods=["POST"], provide_automatic_options=False
)
def shop_review_draft_correct():
    parsed, error = _review_draft_request()
    if error is not None:
        return error
    payload, shop_id, draft_id = parsed
    try:
        detail = complete_shop_review_draft(
            shop_id,
            draft_id,
            _taxonomy(),
            payload.get("aspects"),
            database=_database(),
        )
    except Exception as exc:
        return _review_draft_error(exc)
    return _cors(jsonify({"ok": True, "draft": detail}))


@shop_overview_api.route(
    "/api/shops/review/draft/publish", methods=["POST"], provide_automatic_options=False
)
def shop_review_draft_publish():
    parsed, error = _review_draft_request()
    if error is not None:
        return error
    payload, shop_id, draft_id = parsed
    try:
        result = publish_shop_review_draft(
            shop_id,
            draft_id,
            _taxonomy(),
            aspects=payload.get("aspects"),
            database=_database(),
        )
    except Exception as exc:
        return _review_draft_error(exc)
    return _cors(jsonify({"ok": True, "published": True, **result})), 201


@shop_overview_api.route(
    "/api/shops/review/draft/reject", methods=["POST"], provide_automatic_options=False
)
def shop_review_draft_reject():
    parsed, error = _review_draft_request()
    if error is not None:
        return error
    payload, shop_id, draft_id = parsed
    comment = payload.get("comment")
    if comment is not None and not isinstance(comment, str):
        return _error("comment must be a string", 400)
    try:
        result = reject_shop_review_draft(
            shop_id,
            draft_id,
            comment=comment,
            database=_database(),
        )
    except Exception as exc:
        return _review_draft_error(exc)
    return _cors(jsonify({"ok": True, **result}))


@shop_overview_api.route("/api/shops/listings", methods=["POST"], provide_automatic_options=False)
def shop_listings():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return _error("a JSON object is required", 400)
    shop_id = payload.get("shopId")
    if isinstance(shop_id, bool) or not isinstance(shop_id, int) or shop_id <= 0:
        return _error("shopId must be a positive integer", 400)
    if not _authorized_shop(shop_id):
        return _error("invalid shop credentials", 401)
    limit = payload.get("limit", 50)
    offset = payload.get("offset", 0)
    if isinstance(limit, bool) or not isinstance(limit, int):
        return _error("limit must be an integer", 400)
    if isinstance(offset, bool) or not isinstance(offset, int):
        return _error("offset must be an integer", 400)
    all_rows = payload.get("allRows", False)
    if not isinstance(all_rows, bool):
        return _error("allRows must be a boolean", 400)
    if all_rows:
        limit = 200
        offset = 0
    issues_only = payload.get("issuesOnly", False)
    if not isinstance(issues_only, bool):
        return _error("issuesOnly must be a boolean", 400)
    ids_only = payload.get("idsOnly", False)
    if not isinstance(ids_only, bool):
        return _error("idsOnly must be a boolean", 400)
    sort_by = str(payload.get("sortBy") or "").strip()
    sort_direction = str(payload.get("sortDirection") or "asc").strip().lower()
    history_state = str(payload.get("historyState") or "").strip()
    if history_state not in {"", "manual_ended", "restricted"}:
        return _error("unsupported historyState", 400)
    try:
        item_ids = _listing_item_id_filter(payload)
    except DiscoveredListingError as exc:
        return _error(str(exc), 400)
    if sort_by and sort_by not in LISTING_SORT_COLUMNS:
        return _error("unsupported sortBy", 400)
    if sort_by and sort_direction not in LISTING_SORT_DIRECTIONS:
        return _error("sortDirection must be asc or desc", 400)
    try:
        if history_state:
            history, total = list_listing_history(
                shop_id,
                history_state,
                marketplace_id=_optional_filter(payload, "marketplaceId") or "",
                supplier_host=_optional_filter(payload, "supplierHost") or "",
                search=str(payload.get("search") or ""),
                limit=limit,
                offset=offset,
                database=_database(),
            )
            if all_rows and len(history) < total:
                history = list(history)
                batch_offset = len(history)
                while batch_offset < total:
                    batch, total = list_listing_history(
                        shop_id,
                        history_state,
                        marketplace_id=_optional_filter(payload, "marketplaceId") or "",
                        supplier_host=_optional_filter(payload, "supplierHost") or "",
                        search=str(payload.get("search") or ""),
                        limit=200,
                        offset=batch_offset,
                        database=_database(),
                    )
                    if not batch:
                        break
                    history.extend(batch)
                    batch_offset += len(batch)
            if ids_only:
                return _cors(jsonify({
                    "ok": True,
                    "shopId": shop_id,
                    "itemIds": [item["ebayId"] for item in history],
                    "defaultMarkup": default_markup_payload(shop_id, database=_database()),
                }))
            return _cors(jsonify({
                "ok": True,
                "shopId": shop_id,
                "defaultMarkup": default_markup_payload(shop_id, database=_database()),
                "supplierFilters": _shop_supplier_availability(shop_id, _database()),
                "attentionCounts": _listing_attention_counts(shop_id, _database()),
                "listings": history,
                "historyState": history_state,
                "sort": {"by": None, "direction": None},
                "pagination": {
                    "limit": total if all_rows else limit,
                    "offset": offset,
                    "total": total,
                    "hasMore": offset + len(history) < total,
                },
            }))
        if ids_only:
            item_ids = list_discovered_listing_ids(
                shop_id,
                marketplace_id=_optional_filter(payload, "marketplaceId"),
                link_status=_optional_filter(payload, "linkStatus"),
                remote_state=_optional_filter(payload, "remoteState"),
                issues_only=issues_only,
                search=str(payload.get("search") or ""),
                availability=_availability_filter(payload),
                stock_mode=_stock_mode_filter(payload),
                supplier_host=_optional_filter(payload, "supplierHost"),
                ebay_ids=item_ids,
                database=_database(),
            )
            return _cors(
                jsonify(
                    {
                        "ok": True,
                        "shopId": shop_id,
                        "itemIds": item_ids,
                        "defaultMarkup": default_markup_payload(shop_id, database=_database()),
                    }
                )
            )
        filters = {
            "marketplace_id": _optional_filter(payload, "marketplaceId"),
            "link_status": _optional_filter(payload, "linkStatus"),
            "remote_state": _optional_filter(payload, "remoteState"),
            "issues_only": issues_only,
            "search": str(payload.get("search") or ""),
            "availability": _availability_filter(payload),
            "stock_mode": _stock_mode_filter(payload),
            "supplier_host": _optional_filter(payload, "supplierHost"),
            "ebay_ids": item_ids,
        }
        if sort_by or all_rows:
            if limit < 1 or limit > 200:
                raise DiscoveredListingError("limit must be between 1 and 200")
            if offset < 0:
                raise DiscoveredListingError("offset cannot be negative")
            all_listings = []
            batch_offset = 0
            total = 0
            while True:
                batch, total = list_discovered_listings(
                    shop_id,
                    **filters,
                    limit=200,
                    offset=batch_offset,
                    database=_database(),
                )
                all_listings.extend(batch)
                batch_offset += len(batch)
                if not batch or batch_offset >= total:
                    break
            serialized = _serialize_discovered_listings(shop_id, all_listings, _database())
            sorted_listings = (
                sort_listing_payloads(
                    serialized,
                    sort_by=sort_by,
                    direction=sort_direction,
                )
                if sort_by
                else serialized
            )
            listing_payloads = (
                sorted_listings
                if all_rows
                else sorted_listings[offset : offset + limit]
            )
            listings = []
        else:
            listings, total = list_discovered_listings(
                shop_id,
                **filters,
                limit=limit,
                offset=offset,
                database=_database(),
            )
            listing_payloads = _serialize_discovered_listings(shop_id, listings, _database())
    except (DiscoveredListingError, ValueError) as exc:
        return _error(str(exc), 400)
    response = jsonify(
        {
            "ok": True,
            "shopId": shop_id,
            "defaultMarkup": default_markup_payload(shop_id, database=_database()),
            "supplierFilters": _shop_supplier_availability(shop_id, _database()),
            "attentionCounts": _listing_attention_counts(shop_id, _database()),
            "listings": listing_payloads,
            "sort": {"by": sort_by or None, "direction": sort_direction if sort_by else None},
            "pagination": {
                "limit": total if all_rows else limit,
                "offset": offset,
                "total": total,
                "hasMore": offset + len(listing_payloads) < total,
            },
        }
    )
    return _cors(response)


@shop_overview_api.route(
    "/api/shops/listings/resolve-identifiers",
    methods=["POST"],
    provide_automatic_options=False,
)
def resolve_shop_listing_identifier_tags():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return _error("a JSON object is required", 400)
    shop_id = payload.get("shopId")
    if isinstance(shop_id, bool) or not isinstance(shop_id, int) or shop_id <= 0:
        return _error("shopId must be a positive integer", 400)
    if not _authorized_shop(shop_id):
        return _error("invalid shop credentials", 401)
    try:
        matches = resolve_shop_listing_identifiers(
            shop_id,
            payload.get("identifiers"),
            database=_database(),
        )
    except DiscoveredListingError as exc:
        return _error(str(exc), 400)
    return _cors(jsonify({"ok": True, "shopId": shop_id, "matches": matches}))


@shop_overview_api.route(
    "/api/shops/listings/refresh",
    methods=["GET", "POST"],
    provide_automatic_options=False,
)
def shop_listings_refresh():
    """Queue or inspect a read-only refresh of the seller's active listings."""

    payload = request.get_json(silent=True) if request.method == "POST" else None
    raw_shop_id = (
        payload.get("shopId") if isinstance(payload, dict) else request.args.get("shopId")
    )
    try:
        shop_id = None if isinstance(raw_shop_id, bool) else int(raw_shop_id)
    except (TypeError, ValueError):
        shop_id = None
    if isinstance(shop_id, bool) or not isinstance(shop_id, int) or shop_id <= 0:
        return _error("shopId must be a positive integer", 400)
    if not _authorized_shop(shop_id):
        return _error("invalid shop credentials", 401)
    if request.method == "GET":
        job_id = str(request.args.get("jobId") or "").strip()
        if not job_id:
            return _error("jobId is required", 400)
        result = _listing_refresh_status(shop_id, job_id, database=str(_database()))
        if result is None:
            return _error("listing refresh job not found", 404)
        return _cors(jsonify(result))
    if get_shop_connection(shop_id, database=str(_database())) is None:
        return _error("this shop has no connected eBay account", 409)

    result, status = _queue_listing_refresh(shop_id, database=str(_database()))
    return _cors(jsonify(result)), status


def _queue_listing_refresh(shop_id: int, *, database: str) -> tuple[dict, int]:
    now = int(time.time())
    with connect_database(database) as connection:
        connection.executescript(LISTING_REFRESH_SCHEMA)
        active = connection.execute(
            """SELECT jobId, status FROM ebayListingRefreshJobs
               WHERE shopId=? AND status IN ('queued', 'running')
               ORDER BY created DESC LIMIT 1""",
            (shop_id,),
        ).fetchone()
        if active:
            with _ACTIVE_LISTING_REFRESH_LOCK:
                active_here = str(active[0]) in _ACTIVE_LISTING_REFRESH_JOB_IDS
            if active_here:
                return {
                    "ok": True,
                    "shopId": shop_id,
                    "jobId": str(active[0]),
                    "status": str(active[1]),
                    "alreadyRunning": True,
                }, 202
            connection.execute(
                """UPDATE ebayListingRefreshJobs
                   SET status='failed', error=?, updated=? WHERE jobId=?""",
                ("Refresh interrupted by an application restart", now, active[0]),
            )
        job_id = secrets.token_urlsafe(18)
        connection.execute(
            """INSERT INTO ebayListingRefreshJobs
                   (jobId, shopId, status, created, updated)
               VALUES (?, ?, 'queued', ?, ?)""",
            (job_id, shop_id, now, now),
        )
    with _ACTIVE_LISTING_REFRESH_LOCK:
        _ACTIVE_LISTING_REFRESH_JOB_IDS.add(job_id)
    worker = threading.Thread(
        target=_run_listing_refresh,
        args=(job_id, shop_id, database),
        name=f"ebay-listing-refresh-{shop_id}",
        daemon=True,
    )
    worker.start()
    return {
        "ok": True,
        "shopId": shop_id,
        "jobId": job_id,
        "status": "queued",
        "alreadyRunning": False,
    }, 202


def _run_listing_refresh(job_id: str, shop_id: int, database: str) -> None:
    try:
        with connect_database(database) as connection:
            connection.execute(
                """UPDATE ebayListingRefreshJobs
                   SET status='running', updated=? WHERE jobId=?""",
                (int(time.time()), job_id),
            )
        observed_at = int(time.time())
        audit = audit_shop_seller_listings(shop_id, database=database)
        persist_seller_listing_audit(audit, observed_at=observed_at, database=database)
        removed = prune_missing_untracked_listings(audit, database=database)
        reconcile_discovered_listing_links(shop_id, database=database)
        isolate_missing_listings_after_discovery(shop_id, database=database)
        ensure_protected_listings_are_discoverable(shop_id, database=database)
        summary = audit.to_dict()
        result = {
            "activeListings": summary["remoteActiveCount"],
            "removedStaleListings": removed,
            "counts": summary["counts"],
            "refreshedAt": observed_at,
            "ebayWritePerformed": False,
        }
        with connect_database(database) as connection:
            connection.execute(
                """UPDATE ebayListingRefreshJobs
                   SET status='completed', resultJson=?, error=NULL, updated=?
                   WHERE jobId=?""",
                (json.dumps(result), int(time.time()), job_id),
            )
    except Exception as exc:
        with connect_database(database) as connection:
            connection.execute(
                """UPDATE ebayListingRefreshJobs
                   SET status='failed', error=?, updated=? WHERE jobId=?""",
                (str(exc)[:2000], int(time.time()), job_id),
            )
    finally:
        with _ACTIVE_LISTING_REFRESH_LOCK:
            _ACTIVE_LISTING_REFRESH_JOB_IDS.discard(job_id)


def _listing_refresh_status(
    shop_id: int,
    job_id: str,
    *,
    database: str,
) -> dict | None:
    with connect_database(database) as connection:
        connection.executescript(LISTING_REFRESH_SCHEMA)
        row = connection.execute(
            """SELECT status, resultJson, error, created, updated
               FROM ebayListingRefreshJobs WHERE jobId=? AND shopId=?""",
            (job_id, shop_id),
        ).fetchone()
        if row and str(row[0]) in {"queued", "running"}:
            with _ACTIVE_LISTING_REFRESH_LOCK:
                active_here = job_id in _ACTIVE_LISTING_REFRESH_JOB_IDS
            if not active_here:
                interrupted = "Refresh interrupted by an application restart"
                now = int(time.time())
                connection.execute(
                    """UPDATE ebayListingRefreshJobs
                       SET status='failed', error=?, updated=?
                       WHERE jobId=? AND shopId=?""",
                    (interrupted, now, job_id, shop_id),
                )
                row = ("failed", row[1], interrupted, row[3], now)
    if row is None:
        return None
    status = str(row[0])
    result = _json_object(row[1])
    return {
        "ok": status != "failed",
        "shopId": shop_id,
        "jobId": job_id,
        "status": status,
        "inProgress": status in {"queued", "running"},
        "error": str(row[2]) if row[2] else None,
        "created": int(row[3]),
        "updated": int(row[4]),
        **result,
    }


@shop_overview_api.route(
    "/api/shops/listings/sync",
    methods=["GET", "POST"],
    provide_automatic_options=False,
)
def shop_listings_sync():
    """Queue or inspect a supplier/eBay price and stock synchronization."""

    if request.method == "GET":
        return _manual_listing_sync_status()

    payload = request.get_json(silent=True)
    shop_id = payload.get("shopId") if isinstance(payload, dict) else None
    if isinstance(shop_id, bool) or not isinstance(shop_id, int) or shop_id <= 0:
        return _error("shopId must be a positive integer", 400)
    if not _authorized_shop(shop_id):
        return _error("invalid shop credentials", 401)
    if get_shop_connection(shop_id, database=str(_database())) is None:
        return _error("this shop has no connected eBay account", 409)

    sync_all = payload.get("all") is True
    raw_item_ids = payload.get("itemIds")
    if not sync_all and not isinstance(raw_item_ids, list):
        return _error("itemIds must be an array, or all must be true", 400)
    requested_ids = {
        str(value).strip()
        for value in (raw_item_ids or [])
        if not isinstance(value, bool) and str(value).strip()
    }
    if not sync_all and not requested_ids:
        return _error("select at least one listing", 400)
    force_scrape = payload.get("forceScrape", False)
    if not isinstance(force_scrape, bool):
        return _error("forceScrape must be a boolean", 400)

    result, status = _queue_manual_listing_sync(
        shop_id,
        sync_all=sync_all,
        requested_ids=requested_ids,
        database=str(_database()),
        force_scrape=force_scrape,
    )
    return _cors(jsonify(result)), status


def _queue_manual_listing_sync(
    shop_id: int,
    *,
    sync_all: bool,
    requested_ids: set[str],
    database: str,
    force_scrape: bool = False,
) -> tuple[dict, int]:
    now = int(time.time())
    with connect_database(database) as connection:
        connection.executescript(MANUAL_LISTING_SYNC_SCHEMA)
        connection.execute(
            """UPDATE ebayManualListingSyncJobs
               SET status='failed', error='Synchronization interrupted', updated=?
               WHERE status IN ('queued', 'running') AND updated < ?""",
            (now, now - 4 * 60 * 60),
        )
        active = connection.execute(
            """SELECT jobId, status FROM ebayManualListingSyncJobs
               WHERE shopId=? AND status IN ('queued', 'running')
               ORDER BY created DESC LIMIT 1""",
            (shop_id,),
        ).fetchone()
        if active:
            with _ACTIVE_MANUAL_SYNC_LOCK:
                active_in_this_process = active[0] in _ACTIVE_MANUAL_SYNC_JOB_IDS
            if active_in_this_process:
                return {
                    "ok": True, "shopId": shop_id, "jobId": active[0],
                    "status": active[1], "alreadyRunning": True,
                }, 202
            connection.execute(
                """UPDATE ebayManualListingSyncJobs
                   SET status='failed', error='Synchronization interrupted by an application restart', updated=?
                   WHERE jobId=?""",
                (now, active[0]),
            )
        job_id = secrets.token_urlsafe(18)
        connection.execute(
            """INSERT INTO ebayManualListingSyncJobs
                   (jobId, shopId, scope, status, requestedItemIdsJson, created, updated)
               VALUES (?, ?, ?, 'queued', ?, ?, ?)""",
            (
                job_id,
                shop_id,
                "all" if sync_all else "selected",
                json.dumps(sorted(requested_ids)),
                now,
                now,
            ),
        )
    with _ACTIVE_MANUAL_SYNC_LOCK:
        _ACTIVE_MANUAL_SYNC_JOB_IDS.add(job_id)
    worker = threading.Thread(
        target=_run_manual_listing_sync,
        args=(job_id, shop_id, sync_all, requested_ids, database, force_scrape),
        name=f"ebay-manual-sync-{shop_id}",
        daemon=True,
    )
    worker.start()
    return {
        "ok": True, "shopId": shop_id, "jobId": job_id,
        "status": "queued", "alreadyRunning": False,
    }, 202


@shop_overview_api.get("/api/shops/<int:shop_id>/sync/status")
def shop_sync_status(shop_id: int):
    """Return the latest persistent synchronization state for one shop."""

    if shop_id <= 0:
        return _error("shopId must be a positive integer", 400)
    if not _authorized_shop(shop_id):
        return _error("invalid shop credentials", 401)
    return _cors(jsonify({"ok": True, **_shop_sync_status_payload(shop_id, _database())}))


def _shop_sync_status_payload(shop_id: int, database: str | Path) -> dict:
    now = int(time.time())
    with connect_database(database) as connection:
        connection.executescript(MANUAL_LISTING_SYNC_SCHEMA)
        row = connection.execute(
            """SELECT jobId, scope, status, resultJson, error, created, updated
               FROM ebayManualListingSyncJobs
               WHERE shopId=? ORDER BY created DESC, rowid DESC LIMIT 1""",
            (int(shop_id),),
        ).fetchone()
        if row and row[2] in {"queued", "running"}:
            with _ACTIVE_MANUAL_SYNC_LOCK:
                active_here = str(row[0]) in _ACTIVE_MANUAL_SYNC_JOB_IDS
            if not active_here and int(row[6]) < now - 30:
                interrupted = "Synchronization interrupted by an application restart"
                connection.execute(
                    """UPDATE ebayManualListingSyncJobs
                       SET status='failed', error=?, updated=? WHERE jobId=?""",
                    (interrupted, now, row[0]),
                )
                row = (*row[:2], "failed", row[3], interrupted, row[5], now)
        completed = connection.execute(
            """SELECT updated FROM ebayManualListingSyncJobs
               WHERE shopId=? AND status='completed'
               ORDER BY updated DESC LIMIT 1""",
            (int(shop_id),),
        ).fetchone()
        sync_run = None
        automatic_completed = None
        if _table_exists(connection, "ebaySyncRuns"):
            sync_run = connection.execute(
                """SELECT id, mode, status, requestedCount, updatedCount,
                          failedCount, errorSummary, startedAt, finishedAt
                   FROM ebaySyncRuns WHERE shopId=?
                   ORDER BY startedAt DESC, id DESC LIMIT 1""",
                (int(shop_id),),
            ).fetchone()
            automatic_completed = connection.execute(
                """SELECT finishedAt FROM ebaySyncRuns
                   WHERE shopId=? AND status='completed' AND finishedAt IS NOT NULL
                   ORDER BY finishedAt DESC LIMIT 1""",
                (int(shop_id),),
            ).fetchone()

    manual_result = _json_object(row[3]) if row else {}
    manual_state = None
    if row:
        progress = manual_result.get("progress") if isinstance(manual_result.get("progress"), dict) else {}
        total = _nonnegative_int(progress.get("total", manual_result.get("requestedCount", 0)))
        status = str(row[2])
        done_default = total if status == "completed" else 0
        manual_state = {
            "eventAt": int(row[6]), "jobId": str(row[0]), "status": status,
            "type": "full" if str(row[1]) == "all" else "price_stock",
            "scope": str(row[1]), "started": row[5],
            "progress": {
                "done": min(total, _nonnegative_int(progress.get("done", done_default))) if total else 0,
                "total": total,
            },
            "updatedCount": _nonnegative_int(manual_result.get("updatedCount", 0)),
            "eligibleCount": _nonnegative_int(manual_result.get("eligibleCount", 0)),
            "requestedCount": _nonnegative_int(
                manual_result.get("requestedCount", total)
            ),
            "excludedCount": _nonnegative_int(
                manual_result.get(
                    "excludedCount",
                    max(0, total - _nonnegative_int(manual_result.get("eligibleCount", 0)))
                    if "eligibleCount" in manual_result else 0,
                )
            ),
            "error": str(row[4]) if row[4] else None,
        }
    automatic_state = None
    if sync_run:
        automatic_status = str(sync_run[2])
        automatic_total = _nonnegative_int(sync_run[3])
        automatic_done = _nonnegative_int(sync_run[4]) + _nonnegative_int(sync_run[5])
        automatic_state = {
            "eventAt": int(sync_run[8] or sync_run[7]),
            "jobId": f"api-{sync_run[0]}", "status": automatic_status,
            "type": "price_stock", "scope": "all", "started": sync_run[7],
            "progress": {
                "done": min(automatic_total, automatic_done) if automatic_total else 0,
                "total": automatic_total,
            },
            "updatedCount": _nonnegative_int(sync_run[4]),
            "eligibleCount": automatic_total,
            "requestedCount": automatic_total,
            "excludedCount": 0,
            "error": str(sync_run[6]) if sync_run[6] else None,
        }
    if manual_state and manual_state["status"] in {"queued", "running"}:
        state = manual_state
    else:
        available = [candidate for candidate in (manual_state, automatic_state) if candidate]
        state = max(available, key=lambda candidate: candidate["eventAt"]) if available else None
    completed_values = [
        int(value[0]) for value in (completed, automatic_completed)
        if value and value[0] is not None
    ]
    status = state["status"] if state else "idle"
    return {
        "shopId": int(shop_id),
        "jobId": state["jobId"] if state else None,
        "inProgress": status in {"queued", "running"},
        "status": status,
        "type": state["type"] if state else None,
        "scope": state["scope"] if state else None,
        "startedAt": _utc_iso(state["started"]) if state else None,
        "progress": state["progress"] if state else {"done": 0, "total": 0},
        "lastCompletedAt": _utc_iso(max(completed_values)) if completed_values else None,
        "updatedCount": state["updatedCount"] if state else 0,
        "eligibleCount": state["eligibleCount"] if state else 0,
        "requestedCount": state["requestedCount"] if state else 0,
        "excludedCount": state["excludedCount"] if state else 0,
        "error": state["error"] if state else None,
    }


def _manual_listing_sync_status():
    try:
        shop_id = int(request.args.get("shopId", ""))
    except (TypeError, ValueError):
        return _error("shopId must be a positive integer", 400)
    job_id = str(request.args.get("jobId") or "").strip()
    if shop_id <= 0 or not job_id:
        return _error("shopId and jobId are required", 400)
    if not _authorized_shop(shop_id):
        return _error("invalid shop credentials", 401)
    with connect_database(_database()) as connection:
        connection.executescript(MANUAL_LISTING_SYNC_SCHEMA)
        row = connection.execute(
            """SELECT status, resultJson, error FROM ebayManualListingSyncJobs
               WHERE jobId=? AND shopId=?""",
            (job_id, shop_id),
        ).fetchone()
    if row is None:
        return _error("synchronization job was not found", 404)
    if row[0] in {"queued", "running"}:
        with _ACTIVE_MANUAL_SYNC_LOCK:
            active_in_this_process = job_id in _ACTIVE_MANUAL_SYNC_JOB_IDS
        if not active_in_this_process:
            interrupted = "Synchronization interrupted by an application restart"
            with connect_database(_database()) as connection:
                connection.execute(
                    """UPDATE ebayManualListingSyncJobs
                       SET status='failed', error=?, updated=? WHERE jobId=? AND shopId=?""",
                    (interrupted, int(time.time()), job_id, shop_id),
                )
            row = ("failed", row[1], interrupted)
    result = json.loads(row[1] or "{}")
    return _cors(jsonify({
        "ok": row[0] != "failed", "shopId": shop_id, "jobId": job_id,
        "status": row[0], "error": row[2], **result,
    }))


def _run_manual_listing_sync(
    job_id: str,
    shop_id: int,
    sync_all: bool,
    requested_ids: set[str],
    database: str,
    force_scrape: bool = False,
) -> None:
    now = int(time.time())
    with connect_database(database) as connection:
        connection.execute(
            "UPDATE ebayManualListingSyncJobs SET status='running', updated=? WHERE jobId=?",
            (now, job_id),
        )
    try:
        observed_at = int(time.time())
        with connect_database(database) as connection:
            linked_rows = connection.execute(
                """SELECT DISTINCT CAST(ebayId AS TEXT), productId FROM listings
                   WHERE shopId=? AND productId IS NOT NULL AND ebayId IS NOT NULL
                     AND TRIM(CAST(ebayId AS TEXT)) <> ''""",
                (shop_id,),
            ).fetchall()
        target_ids = (
            {str(row[0]) for row in linked_rows} if sync_all else requested_ids
        )
        _update_manual_sync_progress(
            database, job_id, done=0, total=len(target_ids),
            extra={"scope": "all" if sync_all else "selected"},
        )
        product_ids = sorted(
            {int(row[1]) for row in linked_rows if str(row[0]) in target_ids}
        )
        stale_product_ids = (
            product_ids
            if force_scrape
            else _supplier_products_requiring_refresh(
                product_ids, observed_at=observed_at, database=database
            )
        )
        from projects.seller_workspace.product.runner import scrape_selected_products
        from projects.seller_workspace.services.ebay.service import update_changed_shop_listings
        from projects.seller_workspace.shop.export import get_shop_update_rows

        scrape_result = (
            scrape_selected_products([], {}, product_ids=stale_product_ids, database=database)
            if stale_product_ids else None
        )
        candidate_rows = [
            row for row in get_shop_update_rows(shop_id, database=database)
            if str(row[1]) in target_ids
        ]

        def persist_api_progress(done, _changed_total, partial_result):
            _update_manual_sync_progress(
                database,
                job_id,
                done=min(int(done), len(target_ids)),
                total=len(target_ids),
                extra={
                    "eligibleCount": len(candidate_rows),
                    "updatedCount": partial_result.updated_count,
                    "apiCalls": partial_result.calls,
                    "warnings": list(partial_result.warnings),
                    "errors": dict(getattr(partial_result, "errors", {})),
                },
            )

        update_result = update_changed_shop_listings(
            shop_id,
            candidate_rows,
            database=database,
            progress_callback=persist_api_progress,
            audit_source="manual_sync",
            sync_intent="manual_all" if sync_all else "manual_selected",
        )
        sync_warnings = list(update_result.warnings)
        selling_limit_refresh = None
        if sync_all:
            try:
                selling_limit_refresh = refresh_ebay_selling_limit(
                    shop_id, database=database, force=True
                )
                refresh_errors = [
                    str(value)
                    for value in (
                        selling_limit_refresh.get("ebayLimit", {}).get("lastError"),
                        selling_limit_refresh.get("usage", {}).get("lastError"),
                    )
                    if value
                ]
                if refresh_errors:
                    sync_warnings.append(
                        "Monthly limits refresh deferred: " + "; ".join(refresh_errors)
                    )
                record_activity_event(
                    shop_id,
                    "sync",
                    "selling_limit_refreshed_after_full_sync",
                    (
                        "Monthly limits refresh deferred"
                        if refresh_errors else "Monthly limits refreshed after full synchronization"
                    ),
                    subject_type="sync_job",
                    subject_id=job_id,
                    source="manual_sync",
                    outcome="warning" if refresh_errors else "success",
                    after={
                        "currency": selling_limit_refresh.get("currency"),
                        "amountUsed": selling_limit_refresh.get("usage", {}).get("amountUsed"),
                        "quantityUsed": selling_limit_refresh.get("usage", {}).get("quantityUsed"),
                        "fetchedAt": selling_limit_refresh.get("usage", {}).get("fetchedAt"),
                    },
                    details={"errors": refresh_errors},
                    source_key=f"selling_limit_after_full_sync:{job_id}",
                    database=database,
                )
            except Exception as refresh_error:
                message = f"Monthly limits refresh deferred: {refresh_error}"
                sync_warnings.append(message)
                record_activity_event(
                    shop_id,
                    "sync",
                    "selling_limit_refresh_deferred",
                    "Monthly limits refresh deferred",
                    subject_type="sync_job",
                    subject_id=job_id,
                    source="manual_sync",
                    outcome="warning",
                    details={"error": str(refresh_error)},
                    source_key=f"selling_limit_after_full_sync:{job_id}",
                    database=database,
                )
        processed_ids = (
            getattr(scrape_result, "processed_product_ids", ()) if scrape_result else ()
        )
        _update_manual_sync_progress(
            database, job_id, done=min(len(processed_ids), len(target_ids)),
            total=len(target_ids),
        )
        result = {
            "scope": "all" if sync_all else "selected",
            "forceScrape": force_scrape,
            "requestedCount": len(target_ids),
            "eligibleCount": len(candidate_rows),
            "excludedCount": max(0, len(target_ids) - len(candidate_rows)),
            "scrapedProductCount": len(processed_ids),
            "freshSupplierProductCount": len(product_ids) - len(stale_product_ids),
            "updatedCount": update_result.updated_count,
            "updatedItemIds": update_result.updated_item_ids,
            "warnings": sync_warnings,
            "errors": dict(getattr(update_result, "errors", {})),
            "apiCalls": update_result.calls,
            "syncedAt": observed_at,
            "sellingLimitRefresh": selling_limit_refresh,
            "progress": {"done": len(target_ids), "total": len(target_ids)},
        }
        with connect_database(database) as connection:
            connection.execute(
                """UPDATE ebayManualListingSyncJobs
                   SET status='completed', resultJson=?, error=NULL, updated=? WHERE jobId=?""",
                (json.dumps(result), int(time.time()), job_id),
            )
    except Exception as exc:
        with connect_database(database) as connection:
            connection.execute(
                """UPDATE ebayManualListingSyncJobs
                   SET status='failed', error=?, updated=? WHERE jobId=?""",
                (str(exc)[:2000], int(time.time()), job_id),
            )
    finally:
        with _ACTIVE_MANUAL_SYNC_LOCK:
            _ACTIVE_MANUAL_SYNC_JOB_IDS.discard(job_id)


def _supplier_products_requiring_refresh(
    product_ids,
    *,
    observed_at: int,
    database: str | Path,
) -> list[int]:
    ids = sorted({int(value) for value in product_ids})
    if not ids:
        return []
    placeholders = ",".join("?" for _ in ids)
    with connect_database(database) as connection:
        return [
            int(row[0])
            for row in connection.execute(
                f"""SELECT id FROM products
                    WHERE id IN ({placeholders})
                      AND COALESCE(updated, 0) < ?
                    ORDER BY updated, id""",
                (*ids, int(observed_at) - SUPPLIER_SYNC_CACHE_SECONDS),
            ).fetchall()
        ]


def _update_manual_sync_progress(
    database: str | Path,
    job_id: str,
    *,
    done: int,
    total: int,
    extra: dict | None = None,
) -> None:
    with connect_database(database) as connection:
        row = connection.execute(
            "SELECT resultJson FROM ebayManualListingSyncJobs WHERE jobId=?",
            (job_id,),
        ).fetchone()
        result = _json_object(row[0]) if row else {}
        result.update(extra or {})
        result["progress"] = {
            "done": max(0, int(done)), "total": max(0, int(total))
        }
        result["requestedCount"] = max(0, int(total))
        connection.execute(
            """UPDATE ebayManualListingSyncJobs
               SET resultJson=?, updated=? WHERE jobId=?""",
            (json.dumps(result), int(time.time()), job_id),
        )


def _json_object(value: object) -> dict:
    try:
        parsed = json.loads(str(value or "{}"))
    except (TypeError, ValueError, json.JSONDecodeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _nonnegative_int(value: object) -> int:
    if isinstance(value, bool):
        return 0
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def _utc_iso(value: object) -> str | None:
    if value is None:
        return None
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(int(value)))


@shop_overview_api.route(
    "/api/shops/listings/remove",
    methods=["POST"],
    provide_automatic_options=False,
)
def shop_listings_remove():
    payload = request.get_json(silent=True)
    shop_id = payload.get("shopId") if isinstance(payload, dict) else None
    if isinstance(shop_id, bool) or not isinstance(shop_id, int) or shop_id <= 0:
        return _error("shopId must be a positive integer", 400)
    if not _authorized_shop(shop_id):
        return _error("invalid shop credentials", 401)
    item_ids = payload.get("itemIds")
    if not isinstance(item_ids, list):
        return _error("itemIds must be an array", 400)
    try:
        validate_bulk_removal_confirmations(item_ids, payload.get("confirmations"))
        result = remove_shop_listings(
            shop_id,
            item_ids,
            str(payload.get("reason") or ""),
            operator_comment=str(payload.get("operatorComment") or ""),
            confirmations=payload.get("confirmations"),
            database=_database(),
        )
    except (EbayApiError, EbayConfigurationError, ListingContractError) as exc:
        return _error(str(exc), 400)
    return _cors(jsonify({"ok": not result.errors, **result.to_dict()}))


@shop_overview_api.route(
    "/api/shops/listings/association-candidates",
    methods=["POST"],
    provide_automatic_options=False,
)
def shop_listing_association_candidates():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return _error("a JSON object is required", 400)
    shop_id = payload.get("shopId")
    ebay_id = str(payload.get("ebayId") or "").strip()
    if isinstance(shop_id, bool) or not isinstance(shop_id, int) or shop_id <= 0:
        return _error("shopId must be a positive integer", 400)
    if not _authorized_shop(shop_id):
        return _error("invalid shop credentials", 401)
    try:
        provider, candidates = list_existing_product_candidates(
            shop_id,
            ebay_id,
            search=str(payload.get("search") or ""),
            database=_database(),
        )
    except ListingContractError as exc:
        return _error(str(exc), 400)
    return _cors(
        jsonify(
            {
                "ok": True,
                "shopId": shop_id,
                "ebayId": ebay_id,
                "inferredProvider": provider,
                "requiresConfirmation": True,
                "candidates": [candidate.to_dict() for candidate in candidates],
            }
        )
    )


@shop_overview_api.route(
    "/api/shops/listings/association",
    methods=["PUT"],
    provide_automatic_options=False,
)
def shop_listing_association():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return _error("a JSON object is required", 400)
    shop_id = payload.get("shopId")
    product_id = payload.get("productId")
    ebay_id = str(payload.get("ebayId") or "").strip()
    if isinstance(shop_id, bool) or not isinstance(shop_id, int) or shop_id <= 0:
        return _error("shopId must be a positive integer", 400)
    if not _authorized_shop(shop_id):
        return _error("invalid shop credentials", 401)
    if payload.get("confirm") is not True:
        return _error("confirm must be true", 400)
    if isinstance(product_id, bool) or not isinstance(product_id, int) or product_id <= 0:
        return _error("productId must be a positive integer", 400)
    try:
        operation = (
            change_existing_listing_source if payload.get("replace") is True else confirm_existing_product_association
        )
        association = operation(shop_id, ebay_id, product_id, database=_database())
    except ListingContractError as exc:
        return _error(str(exc), 409)
    return _cors(jsonify({"ok": True, "association": association.to_dict()}))


@shop_overview_api.route(
    "/api/shops/listings/source-url",
    methods=["PUT"],
    provide_automatic_options=False,
)
def shop_listing_source_url():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return _error("a JSON object is required", 400)
    shop_id = payload.get("shopId")
    ebay_id = str(payload.get("ebayId") or "").strip()
    source_url = str(payload.get("sourceUrl") or "").strip()
    if isinstance(shop_id, bool) or not isinstance(shop_id, int) or shop_id <= 0:
        return _error("shopId must be a positive integer", 400)
    if not _authorized_shop(shop_id):
        return _error("invalid shop credentials", 401)
    if payload.get("confirm") is not True:
        return _error("confirm must be true", 400)
    try:
        result = update_listing_product_source_url(
            shop_id,
            ebay_id,
            source_url,
            database=_database(),
        )
    except ListingContractError as exc:
        return _error(str(exc), 409)
    return _cors(jsonify({"ok": True, "source": result.to_dict()}))


@shop_overview_api.route(
    "/api/shops/listings/source-association",
    methods=["POST", "PUT"],
    provide_automatic_options=False,
)
def shop_listing_source_association():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return _error("a JSON object is required", 400)
    shop_id = payload.get("shopId")
    ebay_id = str(payload.get("ebayId") or "").strip()
    source_url = payload.get("url")
    html = payload.get("html")
    if isinstance(shop_id, bool) or not isinstance(shop_id, int) or shop_id <= 0:
        return _error("shopId must be a positive integer", 400)
    if not _authorized_shop(shop_id):
        return _error("invalid shop credentials", 401)
    if not isinstance(source_url, str) or not source_url.strip():
        return _error("url must be a non-empty string", 400)
    if not isinstance(html, str) or not html.strip():
        return _error("html must be a non-empty string", 400)
    if len(html.encode("utf-8")) > MAX_CAPTURE_HTML_BYTES:
        return _error("captured HTML exceeds the 8 MiB limit", 413)
    if request.method == "PUT" and payload.get("confirm") is not True:
        return _error("confirm must be true", 400)
    try:
        _, adapter = resolve_source_adapter(source_url)
        adapted = adapter.adapt_response(SimpleNamespace(status_code=200, text=html), source_url)
        if request.method == "POST":
            preview = preview_source_listing_association(shop_id, ebay_id, adapted, database=_database())
            return _cors(jsonify({"ok": True, "preview": preview.to_dict()}))
        expected_source_id = str(payload.get("expectedSourceId") or "").strip()
        expected_source_url = str(payload.get("expectedSourceUrl") or "").strip()
        canonical = adapted.canonical_product
        if not expected_source_id or not expected_source_url:
            raise ListingContractError("the confirmed source preview is required")
        if canonical.source_id != expected_source_id or canonical.source_url != expected_source_url:
            raise ListingContractError("the supplier page changed after preview; verify it again")
        result = confirm_source_listing_association(shop_id, ebay_id, adapted, database=_database())
    except ListingContractError as exc:
        return _error(str(exc), 409)
    return _cors(jsonify({"ok": True, **result}))


@shop_overview_api.route("/api/shops/listings/action", methods=["PUT"], provide_automatic_options=False)
def shop_listing_action():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return _error("a JSON object is required", 400)
    shop_id = payload.get("shopId")
    ebay_id = str(payload.get("ebayId") or "").strip()
    action = str(payload.get("action") or "").strip()
    if isinstance(shop_id, bool) or not isinstance(shop_id, int) or shop_id <= 0:
        return _error("shopId must be a positive integer", 400)
    if not _authorized_shop(shop_id):
        return _error("invalid shop credentials", 401)
    actions = {
        "ignore": ignore_untracked_listing,
        "unignore": restore_ignored_listing,
        "pause": pause_linked_listing,
        "resume": resume_linked_listing,
    }
    if action not in actions:
        return _error("action must be ignore, unignore, pause or resume", 400)
    try:
        actions[action](shop_id, ebay_id, database=_database())
    except ListingContractError as exc:
        return _error(str(exc), 409)
    return _cors(jsonify({"ok": True, "shopId": shop_id, "ebayId": ebay_id, "action": action}))


@shop_overview_api.route("/api/shops/listings/markup", methods=["PUT"], provide_automatic_options=False)
def shop_listing_markup():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return _error("a JSON object is required", 400)
    shop_id = payload.get("shopId")
    if isinstance(shop_id, bool) or not isinstance(shop_id, int) or shop_id <= 0:
        return _error("shopId must be a positive integer", 400)
    if not _authorized_shop(shop_id):
        return _error("invalid shop credentials", 401)
    try:
        result = apply_listing_markups(
            shop_id,
            payload.get("itemIds"),
            mode=payload.get("mode"),
            value=payload.get("value"),
            price=payload.get("price"),
            restore=payload.get("restore"),
            managed=payload.get("managed") is True,
            database=_database(),
        )
    except ListingContractError as exc:
        return _error(str(exc), 400)
    return _cors(jsonify({"ok": True, "shopId": shop_id, **result}))


@shop_overview_api.route("/api/shops/listings/ads", methods=["PUT"], provide_automatic_options=False)
def shop_listing_ads():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return _error("a JSON object is required", 400)
    shop_id = payload.get("shopId")
    ebay_id = str(payload.get("ebayId") or "").strip()
    managed = payload.get("managed", False)
    if isinstance(shop_id, bool) or not isinstance(shop_id, int) or shop_id <= 0:
        return _error("shopId must be a positive integer", 400)
    if not _authorized_shop(shop_id):
        return _error("invalid shop credentials", 401)
    if not ebay_id.isdigit():
        return _error("ebayId must be a numeric Item ID", 400)
    if not isinstance(managed, bool):
        return _error("managed must be a boolean", 400)
    try:
        from projects.seller_workspace.services.ebay.service import (
            apply_listing_advertising_rate,
        )

        result = apply_listing_advertising_rate(
            shop_id,
            ebay_id,
            advertising_rate=payload.get("advertisingRate"),
            managed=managed,
            database=_database(),
        )
    except ListingContractError as exc:
        return _error(str(exc), 400)
    except (EbayApiError, EbayConfigurationError) as exc:
        return _error(f"unable to update eBay advertising: {exc}", 502)
    return _cors(jsonify({"ok": True, "shopId": shop_id, **result}))


@shop_overview_api.route("/api/shops/listings/title", methods=["PUT"], provide_automatic_options=False)
def shop_listing_title():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return _error("a JSON object is required", 400)
    shop_id = payload.get("shopId")
    if isinstance(shop_id, bool) or not isinstance(shop_id, int) or shop_id <= 0:
        return _error("shopId must be a positive integer", 400)
    if not _authorized_shop(shop_id):
        return _error("invalid shop credentials", 401)
    try:
        result = update_inline_listing_title(
            shop_id,
            payload.get("ebayId"),
            payload.get("title"),
            database=_database(),
        )
    except ListingContractError as exc:
        return _error(str(exc), 400)
    except (EbayApiError, EbayConfigurationError) as exc:
        return _error(f"unable to update the eBay title: {exc}", 502)
    return _cors(jsonify({"ok": True, "shopId": shop_id, **result}))


@shop_overview_api.route("/api/shops/listings/stock-mode", methods=["PUT"], provide_automatic_options=False)
def shop_listing_stock_mode():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return _error("a JSON object is required", 400)
    shop_id = payload.get("shopId")
    if isinstance(shop_id, bool) or not isinstance(shop_id, int) or shop_id <= 0:
        return _error("shopId must be a positive integer", 400)
    if not _authorized_shop(shop_id):
        return _error("invalid shop credentials", 401)
    item_ids = payload.get("itemIds")
    if item_ids is None and payload.get("ebayId") is not None:
        item_ids = [payload.get("ebayId")]
    try:
        result = set_listing_stock_modes(
            shop_id, item_ids, str(payload.get("mode") or ""), database=_database()
        )
    except ListingContractError as exc:
        return _error(str(exc), 400)
    except sqlite3.OperationalError as exc:
        if "locked" in str(exc).lower():
            return _error("Stock strategy is temporarily busy during synchronization; retry shortly.", 503)
        raise
    if result["updatedItemIds"]:
        sync, status = _queue_manual_listing_sync(
            shop_id,
            sync_all=False,
            requested_ids=set(result["updatedItemIds"]),
            database=str(_database()),
        )
    else:
        sync, status = None, 200
    return _cors(jsonify({"ok": True, "shopId": shop_id, **result, "sync": sync})), status


@shop_overview_api.route("/api/shops/listings/warranty", methods=["PUT"], provide_automatic_options=False)
def shop_listing_warranty():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return _error("a JSON object is required", 400)
    shop_id = payload.get("shopId")
    ebay_id = str(payload.get("ebayId") or "").strip()
    if isinstance(shop_id, bool) or not isinstance(shop_id, int) or shop_id <= 0:
        return _error("shopId must be a positive integer", 400)
    if not _authorized_shop(shop_id):
        return _error("invalid shop credentials", 401)
    listing = get_discovered_listing(shop_id, ebay_id, database=_database())
    if listing is None:
        return _error("listing does not belong to this shop", 404)
    provider = _listing_provider_label(shop_id, ebay_id, _database())
    if is_vevor(provider):
        return _error("VEVOR warranty is managed automatically and cannot be edited", 409)
    try:
        saved = save_manual_warranty(
            shop_id, ebay_id, listing.marketplace_id,
            payload.get("duration"), payload.get("unit"), database=_database(),
        )
        # Apply immediately; the same routine also runs during ordinary synchronization.
        from projects.seller_workspace.services.ebay.service import _apply_item_location_compliance
        _apply_item_location_compliance(shop_id, [ebay_id], database=_database())
        applied = list_listing_compliance(shop_id, [ebay_id], database=_database()).get(ebay_id, saved)
    except ListingContractError as exc:
        return _error(str(exc), 400)
    except (EbayApiError, EbayConfigurationError) as exc:
        return _error(str(exc), 502)
    return _cors(jsonify({"ok": True, "compliance": applied.to_dict()}))


@shop_overview_api.put("/api/shops/listings/restock-alert")
def shop_listing_restock_alert():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return _error("a JSON object is required", 400)
    shop_id = payload.get("shopId")
    ebay_id = str(payload.get("ebayId") or "").strip()
    enabled = payload.get("enabled")
    if isinstance(shop_id, bool) or not isinstance(shop_id, int) or shop_id <= 0:
        return _error("shopId must be a positive integer", 400)
    if not isinstance(enabled, bool):
        return _error("enabled must be a boolean", 400)
    if not _authorized_shop(shop_id):
        return _error("invalid shop credentials", 401)
    try:
        state = set_listing_restock_alert(
            shop_id, ebay_id, enabled, database=_database()
        )
    except RestockAlertError as exc:
        return _error(str(exc), 409)
    return _cors(jsonify({"ok": True, "restockAlert": state}))


@shop_overview_api.route("/api/shops/pricing/minimum", methods=["POST"], provide_automatic_options=False)
def shop_pricing_minimum():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return _error("a JSON object is required", 400)
    shop_id = payload.get("shopId")
    if isinstance(shop_id, bool) or not isinstance(shop_id, int) or shop_id <= 0:
        return _error("shopId must be a positive integer", 400)
    if not _authorized_shop(shop_id):
        return _error("invalid shop credentials", 401)
    marketplace_id = str(payload.get("marketplaceId") or "").strip().upper()
    ebay_id = str(payload.get("ebayId") or "").strip()
    if not marketplace_id and ebay_id.isdigit():
        try:
            route = get_listing_routes(shop_id, [ebay_id], database=_database()).get(ebay_id)
            marketplace_id = route.marketplace_id if route else ""
        except sqlite3.OperationalError:
            marketplace_id = ""
    settings = (
        get_marketplace_profit_settings(
            shop_id, marketplace_id, database=_database()
        )
        if marketplace_id
        else get_shop_profit_settings(shop_id, database=_database())
    )
    if settings is None:
        return _error("configure eBay fees and the progressive margin in Settings first", 400)
    advertising_rate = None
    if ebay_id.isdigit():
        advertising_rate = get_listing_advertising_rates(
            shop_id, [ebay_id], database=_database()
        ).get(ebay_id)
    minimum = calculate_minimum_price(
        payload.get("cost"), settings, advertising_rate=advertising_rate
    )
    if minimum is None:
        return _error("cost must be a number greater than or equal to zero", 400)
    net_margin = None
    required = calculate_required_net_margin(
        payload.get("cost"), settings
    )
    if payload.get("price") not in {None, ""}:
        net_margin = calculate_net_margin(
            payload.get("cost"),
            payload.get("price"),
            settings,
            advertising_rate=advertising_rate,
        )
    return _cors(
        jsonify(
            {
                "ok": True,
                "shopId": shop_id,
                "minimumPrice": format(minimum, "f"),
                "requiredNetMargin": (
                    format(required, "f") if required is not None else None
                ),
                "netMargin": format(net_margin, "f") if net_margin is not None else None,
                "meetsMinimum": (
                    net_margin >= required
                    if net_margin is not None and required is not None
                    else None
                ),
                "settings": settings.to_dict(),
            }
        )
    )


@shop_overview_api.route(
    "/api/shops/manual-listings/import",
    methods=["POST"],
    provide_automatic_options=False,
)
def manual_listing_import():
    try:
        shop_id = int(request.form.get("shopId", ""))
    except ValueError:
        return _error("shopId must be a positive integer", 400)
    if shop_id <= 0:
        return _error("shopId must be a positive integer", 400)
    if not _authorized_shop(shop_id):
        return _error("invalid shop credentials", 401)
    connection = get_shop_connection(shop_id, database=str(_database()))
    mode = get_shop_integration_mode(
        shop_id,
        has_oauth_connection=connection is not None,
        database=_database(),
    )
    if mode.mode != MANUAL_CSV:
        return _error("Seller Hub CSV imports are only available in NO API mode", 409)
    marketplace_id = str(request.form.get("marketplaceId", "")).strip().upper()
    uploaded = request.files.get("file")
    if uploaded is None or not uploaded.filename:
        return _error("a Seller Hub CSV file is required", 400)
    content = uploaded.stream.read(MAX_IMPORT_BYTES + 1)
    try:
        result = import_seller_hub_listings(shop_id, marketplace_id, content, database=_database())
    except ManualListingImportError as exc:
        return _error(str(exc), 422)
    record_activity_event(
        shop_id,
        "import",
        "seller_hub_csv_imported",
        "Seller Hub CSV imported",
        marketplace_id=marketplace_id,
        source="seller_hub_csv",
        actor="user",
        after={"imported": result.imported, "linked": result.linked},
        details=result.__dict__,
        database=_database(),
    )
    response = jsonify({"ok": True, **result.__dict__})
    return _cors(response), 201


@shop_overview_api.route("/api/shops/overview", methods=["POST"], provide_automatic_options=False)
def shop_overview():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return _error("a JSON object is required", 400)
    shop_id = payload.get("shopId")
    if isinstance(shop_id, bool) or not isinstance(shop_id, int) or shop_id <= 0:
        return _error("shopId must be a positive integer", 400)
    if not _authorized_shop(shop_id):
        return _error("invalid shop credentials", 401)
    connection = get_shop_connection(shop_id, database=str(_database()))
    enrollment_mode = get_shop_integration_mode(
        shop_id,
        has_oauth_connection=connection is not None,
        database=_database(),
    )
    api_migration = get_api_migration_state(shop_id, database=_database())
    api_cutover_pilot = get_api_cutover_pilot(shop_id, database=_database())
    enrollment = get_shop_enrollment_discovery(shop_id, database=str(_database()))
    try:
        automatic = get_automatic_sync_settings(shop_id, database=_database())
    except sqlite3.OperationalError:
        automatic = None
    if api_migration.state in {"api_pending_oauth", "reconciling", "ready_for_cutover"}:
        channel = "api_pending_oauth" if connection is None else "api_read_only"
    elif enrollment_mode.mode == "manual_csv":
        channel = "manual_csv"
    elif connection is None:
        channel = "api_pending_oauth"
    elif connection.enabled and connection.update_mode in {"api", "both"}:
        channel = "api"
    else:
        channel = "api_read_only"
    products = _shop_products(shop_id, _database())
    supplier_availability = _shop_supplier_availability(shop_id, _database())
    drafts = _shop_extension_drafts(shop_id, _database())
    profit_settings = get_shop_profit_settings(shop_id, database=_database())
    manual_listings = (
        list_manual_shop_listings(shop_id, database=_database()) if enrollment_mode.mode == MANUAL_CSV else []
    )
    discovered, discovered_total = list_discovered_listings(
        shop_id, remote_state="active", limit=200, database=_database()
    )
    _, discovered_untracked = list_discovered_listings(
        shop_id,
        link_status="untracked",
        remote_state="active",
        limit=1,
        database=_database(),
    )
    _, discovered_conflicts = list_discovered_listings(
        shop_id,
        link_status="conflict",
        remote_state="active",
        limit=1,
        database=_database(),
    )
    review_items, review_total = list_review_items(shop_id, status="open", limit=100, database=_database())
    preferences = get_shop_preferences(shop_id, database=_database())
    selling_limit = get_selling_limit_settings(shop_id, database=_database())
    available_marketplaces = sorted(_available_marketplace_ids(shop_id, _database()))
    response = jsonify(
        {
            "ok": True,
            "shopId": shop_id,
            "enrollmentMode": enrollment_mode.mode,
            "desiredEnrollmentMode": ("api" if api_migration.state != "manual_csv" else enrollment_mode.mode),
            "enrollmentModeExplicit": enrollment_mode.explicitly_configured,
            "updateChannel": channel,
            "productCreationChannel": (
                "seller_hub_csv" if enrollment_mode.mode == "manual_csv" else "chrome_extension"
            ),
            "csvExportAvailable": True,
            "defaultMarketplaceId": preferences.default_marketplace_id,
            "defaultAdvertisingRate": (
                format(profit_settings.default_advertising_rate, "f")
                if profit_settings
                else None
            ),
            "availableMarketplaceIds": available_marketplaces,
            "sellingLimit": selling_limit,
            "ebay": {
                "connected": connection is not None,
                "apiEnabled": channel == "api",
                "updateMode": connection.update_mode if connection else "dry_run",
                "automaticPriceStockEnabled": bool(automatic and automatic.enabled),
                "automaticSyncStatus": automatic.last_status if automatic else "not_configured",
                "enrollmentDiscovery": {
                    "status": enrollment.status,
                    "attemptCount": enrollment.attempt_count,
                    "lastCompletedAt": enrollment.last_completed_at,
                    "lastError": enrollment.last_error,
                    "marketplaces": list(enrollment.marketplaces),
                    "listingAudit": enrollment.listing_audit,
                },
                "apiMigration": api_migration.to_dict(),
                "apiCutoverPilot": (api_cutover_pilot.to_dict() if api_cutover_pilot else None),
            },
            "products": products,
            "supplierAvailability": supplier_availability,
            "manualListings": manual_listings,
            "discoveredListings": _serialize_discovered_listings(shop_id, discovered, _database()),
            "reviewItems": [item.to_dict() for item in review_items],
            "extensionDrafts": drafts,
            "counts": {
                "products": len(products),
                "extensionDrafts": len(drafts),
                "manualListings": len(manual_listings),
                "manualListingsUnlinked": sum(listing["linkStatus"] == "unlinked" for listing in manual_listings),
                "discoveredListings": discovered_total,
                "discoveredListingsUntracked": discovered_untracked,
                "discoveredListingsConflicts": discovered_conflicts,
                "reviewOpen": review_total,
            },
        }
    )
    return _cors(response)


@shop_overview_api.get("/api/system/health")
@shop_overview_api.get("/api/shops/system/health")
def system_health():
    """Return the same system-wide health report to every authenticated user."""

    if current_request_web_user(database=_database()) is None:
        return _error("authentication required", 401)
    return _cors(jsonify({"ok": True, **build_system_health(database=_database())}))


def _available_marketplace_ids(shop_id: int, database: str | Path) -> set[str]:
    enrollment = get_shop_enrollment_discovery(shop_id, database=str(database))
    marketplace_ids = {
        str(value.get("marketplaceId", "")).strip().upper()
        for value in enrollment.marketplaces
        if isinstance(value, dict)
    }
    with connect_database(database) as conn:
        if _table_exists(conn, "ebayDiscoveredListings"):
            marketplace_ids.update(
                str(row[0]).strip().upper()
                for row in conn.execute(
                    "SELECT DISTINCT marketplaceId FROM ebayDiscoveredListings WHERE shopId = ?",
                    (shop_id,),
                ).fetchall()
                if row[0]
            )
    connected_marketplace = get_connected_shop_marketplace(shop_id, database=str(database))
    if connected_marketplace:
        marketplace_ids.add(str(connected_marketplace).strip().upper())
    return {value for value in marketplace_ids if value in SUPPORTED_MARKETPLACES}


def _require_onboarding_resource(label: str, selected_id: str, resources) -> None:
    if not selected_id or selected_id not in {value.resource_id for value in resources}:
        raise ListingContractError(f"Select a valid {label} returned by eBay")


def _require_return_payer(resources, selected_id: str, expected: str) -> None:
    resource = next(
        (value for value in resources if value.resource_id == selected_id), None
    )
    payer = str((resource.details if resource else {}).get("returnShippingCostPayer") or "").upper()
    if payer and payer != expected:
        label = "buyer" if expected == "BUYER" else "seller"
        raise ListingContractError(
            f"Select a return policy where return shipping is paid by the {label}"
        )


def _onboarding_status_payload(shop_id: int, database: str | Path) -> dict:
    connection = get_shop_connection(shop_id, database=str(database))
    enrollment = get_shop_enrollment_discovery(shop_id, database=str(database))
    preferences = get_shop_preferences(shop_id, database=database)
    connected_marketplace = (
        get_connected_shop_marketplace(shop_id, database=str(database)) if connection else None
    )
    marketplace_ids = sorted(_available_marketplace_ids(shop_id, database))
    marketplace_id = (
        preferences.default_marketplace_id
        if preferences.default_marketplace_id in SUPPORTED_MARKETPLACES
        else connected_marketplace
    )
    if marketplace_id and marketplace_id not in marketplace_ids:
        marketplace_ids.append(marketplace_id)
        marketplace_ids.sort()

    with connect_database(database) as conn:
        active_access = conn.execute(
            """
            SELECT 1
            FROM shopFeatures sf JOIN features f ON f.id=sf.featureId
            WHERE sf.shopId=? AND f.functionName='access'
              AND sf.start <= strftime('%s','now')
              AND sf.end >= strftime('%s','now')
            LIMIT 1
            """,
            (shop_id,),
        ).fetchone() is not None
        stock_configured = bool(
            marketplace_id
            and conn.execute(
                "SELECT 1 FROM ebayMarketplaceStockSettings WHERE shopId=? AND marketplaceId=?",
                (shop_id, marketplace_id),
            ).fetchone()
        )

    readiness = None
    readiness_error = None
    seller_config = None
    item_location = None
    profit_configured = False
    if connection and marketplace_id:
        try:
            readiness = check_seller_readiness(
                shop_id, marketplace_id=marketplace_id, database=str(database)
            )
        except (EbayApiError, EbayConfigurationError, ValueError) as exc:
            readiness_error = str(exc)
        seller_config = get_seller_marketplace_config(
            connection.account_id, marketplace_id, database=database
        )
        if seller_config is None and readiness and readiness.ready:
            seller_config = auto_bind_existing_shop_marketplace_resources(
                shop_id,
                marketplace_id,
                database=database,
                readiness=readiness,
            )
            if seller_config is not None:
                record_activity_event(
                    shop_id,
                    "settings",
                    "ebay_marketplace_onboarding_auto_configured",
                    "Unique eBay seller resources linked automatically",
                    marketplace_id=marketplace_id,
                    source="onboarding",
                    actor="system",
                    after=seller_config.__dict__,
                    details={
                        "selection": "single_unambiguous_target_account_resource_per_kind",
                        "fallbackReturnPolicyId": seller_config.fallback_return_policy_id,
                    },
                    database=database,
                )
        item_location = get_marketplace_item_location(
            connection.account_id, marketplace_id, database=database
        )
        if item_location is None and seller_config and seller_config.inventory_location_key:
            try:
                item_location = import_existing_marketplace_item_location(
                    shop_id,
                    marketplace_id,
                    seller_config.inventory_location_key,
                    database=database,
                )
            except (EbayApiError, EbayConfigurationError, ListingContractError, ValueError):
                # A missing/incomplete remote address remains an explicit settings step.
                item_location = None
        profit_configured = get_marketplace_profit_settings(
            shop_id, marketplace_id, fallback_to_shop=False, database=database
        ) is not None

    discovery_complete = enrollment.status == "success"
    marketplace_selected = bool(preferences.default_marketplace_id)
    return_payer_metadata = bool(
        readiness and any(
            value.details.get("returnShippingCostPayer")
            for value in readiness.return_policies
        )
    )
    buyer_return_ready = bool(
        readiness and any(
            str(value.details.get("returnShippingCostPayer") or "").upper() in {"", "BUYER"}
            for value in readiness.return_policies
        )
    )
    seller_return_ready = bool(
        readiness and (not return_payer_metadata or any(
            str(value.details.get("returnShippingCostPayer") or "").upper() == "SELLER"
            for value in readiness.return_policies
        ))
    )
    resources_ready = bool(readiness and readiness.ready and buyer_return_ready and seller_return_ready)
    settings_ready = bool(
        item_location
        and item_location.last_synced_at
        and not item_location.last_error
        and profit_configured
        and stock_configured
    )
    binding_ready = bool(
        seller_config and seller_config.enabled and seller_config.fallback_return_policy_id
    )
    automatic = get_automatic_sync_settings(shop_id, database=database)
    api_channel_enabled = bool(
        connection and connection.enabled and connection.update_mode in {"api", "both"}
    )
    integration_validated = get_shop_integration_settings(
        shop_id, database=database
    ).integration_validated
    api_enabled = api_channel_enabled and integration_validated

    def step(step_id: str, label: str, complete: bool, detail: str, action: str | None = None):
        return {
            "id": step_id,
            "label": label,
            "state": "complete" if complete else "pending",
            "detail": detail,
            "action": action,
        }

    steps = [
        step(
            "access", "Workspace access", active_access,
            "Shop access is active." if active_access else "Reactivate access before enrollment.",
        ),
        step(
            "oauth", "Connect the eBay seller account", connection is not None,
            "OAuth seller consent is connected." if connection else "Seller OAuth consent is required.",
            "connect",
        ),
        step(
            "discovery", "Discover the eBay account", discovery_complete,
            (
                f"Read-only discovery complete: {len(enrollment.marketplaces)} marketplace(s) reported."
                if discovery_complete else
                f"Discovery is {enrollment.status.replace('_', ' ')}."
            ),
            "discover",
        ),
        step(
            "marketplace", "Choose the default marketplace", marketplace_selected,
            f"Default marketplace: {preferences.default_marketplace_id}."
            if marketplace_selected else "Select the marketplace used for the first listings.",
            "marketplace",
        ),
        step(
            "resources", "Verify eBay seller resources", resources_ready,
            (
                "Payment, fulfillment, buyer-paid and seller-paid return policies, and inventory location are available."
                if resources_ready else readiness_error
                or "Create buyer-paid and seller-paid return policies plus the other Business Policies and inventory location on eBay."
            ),
            "resources",
        ),
        step(
            "settings", "Complete marketplace settings", settings_ready,
            "Location, pricing and stock settings are complete."
            if settings_ready else "Complete and save location, pricing and stock settings.",
            "settings",
        ),
        step(
            "binding", "Confirm policies for this marketplace", binding_ready,
            "The selected eBay policies are linked to this workspace."
            if binding_ready else "Review and confirm the exact policies used for publication.",
            "binding",
        ),
        step(
            "activation", "Validate API writes", api_enabled,
            (
                "API writes and automatic price/stock synchronization are enabled."
                if api_enabled and automatic.enabled else
                "API writes are enabled; automatic synchronization is still disabled."
                if api_enabled else
                "Final validation remains read-only until explicitly confirmed."
            ),
            "activate",
        ),
    ]
    prerequisites_ready = all(
        value["state"] == "complete" for value in steps if value["id"] != "activation"
    )
    resources = {
        "paymentPolicies": [],
        "fulfillmentPolicies": [],
        "returnPolicies": [],
        "inventoryLocations": [],
        "missing": [],
        "actionsRequired": [],
        "error": readiness_error,
    }
    if readiness:
        resources.update(
            {
                "paymentPolicies": [value.__dict__ for value in readiness.payment_policies],
                "fulfillmentPolicies": [value.__dict__ for value in readiness.fulfillment_policies],
                "returnPolicies": [value.__dict__ for value in readiness.return_policies],
                "inventoryLocations": [value.__dict__ for value in readiness.inventory_locations],
                "missing": list(readiness.missing),
                "actionsRequired": list(readiness.actions_required),
            }
        )
    return {
        "shopId": shop_id,
        "marketplaceId": marketplace_id,
        "availableMarketplaceIds": marketplace_ids,
        "defaultMarketplaceId": preferences.default_marketplace_id,
        "connected": connection is not None,
        "discovery": {
            "status": enrollment.status,
            "attemptCount": enrollment.attempt_count,
            "lastCompletedAt": enrollment.last_completed_at,
            "lastError": enrollment.last_error,
        },
        "resources": resources,
        "marketplaceConfig": seller_config.__dict__ if seller_config else None,
        "apiEnabled": api_enabled,
        "apiChannelEnabled": api_channel_enabled,
        "integrationValidated": integration_validated,
        "automaticSyncEnabled": automatic.enabled,
        "canActivateApiWrites": prerequisites_ready and not api_enabled,
        "complete": api_enabled and automatic.enabled,
        "completedSteps": sum(value["state"] == "complete" for value in steps),
        "totalSteps": len(steps),
        "steps": steps,
    }


def _shop_products(shop_id: int, database: str | Path) -> list[dict]:
    with connect_database(database) as conn:
        has_routes = _table_exists(conn, "ebayListingRoutes")
        has_discovered_catalog = _has_discovered_catalog(conn, shop_id)
        route_join = (
            "LEFT JOIN ebayListingRoutes route "
            "ON route.shopId = listing.shopId "
            "AND route.ebayId = CAST(listing.ebayId AS TEXT)"
            if has_routes
            else ""
        )
        route_columns = "route.marketplaceId, route.apiModel" if has_routes else "NULL, NULL"
        discovered_join = (
            "JOIN ebayDiscoveredListings discovered "
            "ON discovered.shopId = listing.shopId "
            "AND discovered.ebayId = CAST(listing.ebayId AS TEXT) "
            "AND discovered.productId = listing.productId "
            "AND discovered.remoteState = 'active' "
            "AND discovered.linkStatus = 'linked'"
            if has_discovered_catalog
            else ""
        )
        rows = conn.execute(
            f"""
            SELECT product.id, product.reference, product.title, product.url,
                   product.price, product.quantity, product.updated,
                   CAST(listing.ebayId AS TEXT), listing.margin,
                   quantity.label, {route_columns}
            FROM listings listing
            JOIN products product ON product.id = listing.productId
            {discovered_join}
            LEFT JOIN quantities quantity ON quantity.id = listing.quantityId
            {route_join}
            WHERE listing.shopId = ?
            ORDER BY product.updated DESC, product.id DESC
            LIMIT 200
            """,
            (shop_id,),
        ).fetchall()
    advertising_rates = get_listing_advertising_rates(
        shop_id, (row[7] for row in rows), database=database
    )
    return [
        {
            "productId": int(row[0]),
            "reference": str(row[1] or ""),
            "title": str(row[2] or ""),
            "sourceUrl": str(row[3] or ""),
            "supplierPrice": row[4],
            "supplierQuantity": row[5],
            "updatedAt": row[6],
            "ebayId": str(row[7] or ""),
            "margin": row[8],
            "stockMode": str(row[9] or ""),
            "marketplaceId": str(row[10] or ""),
            "apiModel": str(row[11] or "unknown"),
            "advertisingRate": (
                format(advertising_rates[str(row[7])], "f")
                if str(row[7] or "") in advertising_rates
                else None
            ),
        }
        for row in rows
    ]


def _shop_supplier_availability(shop_id: int, database: str | Path) -> list[dict]:
    """Aggregate supplier availability for the shop's current eBay catalogue."""

    with connect_database(database) as conn:
        if _has_discovered_catalog(conn, shop_id):
            try:
                rows = conn.execute(
                    """
                    SELECT DISTINCT product.id, product.url, product.quantity
                    FROM ebayDiscoveredListings discovered
                    JOIN products product ON product.id = discovered.productId
                    WHERE discovered.shopId = ?
                      AND discovered.remoteState = 'active'
                      AND discovered.linkStatus = 'linked'
                      AND discovered.productId IS NOT NULL
                    """,
                    (shop_id,),
                ).fetchall()
            except sqlite3.OperationalError:
                # A manual import can exist before the legacy products table
                # has been provisioned. Supplier filters are optional there.
                rows = []
        else:
            # Manual/legacy shops may not have performed eBay discovery yet.
            rows = conn.execute(
                """
                SELECT DISTINCT product.id, product.url, product.quantity
                FROM listings listing
                JOIN products product ON product.id = listing.productId
                WHERE listing.shopId = ?
                """,
                (shop_id,),
            ).fetchall()

    suppliers: dict[str, dict[str, int]] = {}
    for _, source_url, quantity in rows:
        host = _supplier_storefront(str(source_url or ""))
        if not host:
            continue
        totals = suppliers.setdefault(host, {"available": 0, "total": 0})
        totals["total"] += 1
        if int(quantity or 0) > 0:
            totals["available"] += 1

    return [
        {
            "supplierHost": host,
            "availableProducts": totals["available"],
            "totalProducts": totals["total"],
            "availabilityRate": round(totals["available"] * 100 / totals["total"], 1),
        }
        for host, totals in sorted(
            suppliers.items(), key=lambda item: (-item[1]["total"], item[0])
        )
    ]


def _listing_attention_counts(shop_id: int, database: str | Path) -> dict[str, int]:
    """Return stable shop-wide badges independently from the active filters."""

    try:
        with connect_database(database) as conn:
            row = conn.execute(
                """
                SELECT
                    SUM(CASE WHEN remoteState='active'
                                  AND (linkStatus='conflict' OR conflictJson IS NOT NULL)
                             THEN 1 ELSE 0 END),
                    SUM(CASE WHEN remoteState='active' AND linkStatus='untracked'
                             THEN 1 ELSE 0 END)
                FROM ebayDiscoveredListings
                WHERE shopId=?
                """,
                (int(shop_id),),
            ).fetchone()
    except sqlite3.OperationalError:
        row = None
    return {
        "conflicts": int((row or (0, 0))[0] or 0),
        "unmonitored": int((row or (0, 0))[1] or 0),
    }


def _has_discovered_catalog(conn: sqlite3.Connection, shop_id: int) -> bool:
    if not _table_exists(conn, "ebayDiscoveredListings"):
        return False
    return conn.execute(
        "SELECT 1 FROM ebayDiscoveredListings WHERE shopId=? LIMIT 1",
        (shop_id,),
    ).fetchone() is not None


def _supplier_storefront(source_url: str) -> str:
    parsed = urlparse(source_url)
    host = (parsed.hostname or "").lower().removeprefix("www.")
    if host in {"w3line.pro", "michevre.chickenkiller.com"} and parsed.path.startswith(
        "/productId/"
    ):
        return "aliexpress.com"
    if host == "aliexpress.com" or host.endswith(".aliexpress.com"):
        return "aliexpress.com"
    return host


def _shop_extension_drafts(shop_id: int, database: str | Path) -> list[dict]:
    with connect_database(database) as conn:
        required = {"ebayProductDraftOwners", "ebayProductDrafts"}
        if not all(_table_exists(conn, table) for table in required):
            return []
        rows = conn.execute(
            """
            SELECT draft.id, draft.status, draft.canonicalPayloadJson, draft.updated
            FROM ebayProductDraftOwners owner
            JOIN ebayProductDrafts draft ON draft.id = owner.productDraftId
            WHERE owner.shopId = ?
            ORDER BY draft.updated DESC, draft.id DESC
            LIMIT 50
            """,
            (shop_id,),
        ).fetchall()
    values = []
    for row in rows:
        try:
            canonical = json.loads(row[2])
        except (TypeError, json.JSONDecodeError):
            canonical = {}
        values.append(
            {
                "productDraftId": int(row[0]),
                "status": str(row[1]),
                "title": str(canonical.get("title") or ""),
                "sourceUrl": str(canonical.get("source_url") or ""),
                "sourceType": str(canonical.get("source_type") or ""),
                "updatedAt": row[3],
            }
        )
    rates = get_product_draft_advertising_rates(
        shop_id, (value["productDraftId"] for value in values), database=database
    )
    for value in values:
        rate = rates.get(value["productDraftId"])
        value["advertisingRate"] = format(rate, "f") if rate is not None else None
    return values


def _shop_listing_drafts_for_review(shop_id: int, database: str | Path) -> list[dict]:
    return list_shop_review_drafts(shop_id, database=database)


def _serialize_discovered_listings(shop_id: int, listings, database: str | Path) -> list[dict]:
    eur_rates = current_app.config.get("EBAY_EUR_REFERENCE_RATES")
    if eur_rates is None and not current_app.testing:
        eur_rates = get_eur_reference_rates()
    candidates = get_custom_label_candidates(
        shop_id,
        (listing.sku for listing in listings if listing.link_status == "untracked"),
        database=database,
    )
    canonical_skus = get_canonical_skus(
        shop_id, (listing.ebay_id for listing in listings), database=database
    )
    protections = get_listing_protections(shop_id, (listing.ebay_id for listing in listings), database=database)
    sync_states = _listing_sync_states(shop_id, (listing.ebay_id for listing in listings), database)
    compliance_states = list_listing_compliance(
        shop_id, (listing.ebay_id for listing in listings), database=database
    )
    regeneration_times = _listing_regeneration_times(
        shop_id, (listing.ebay_id for listing in listings), database
    )
    product_ids = sorted({int(listing.product_id) for listing in listings if listing.product_id is not None})
    try:
        routes = get_listing_routes(shop_id, (listing.ebay_id for listing in listings), database=database)
    except sqlite3.OperationalError:
        routes = {}
    sources = {}
    scrape_requests = get_initial_scrape_requests(shop_id, product_ids, database=database)
    try:
        pricing = get_shop_listing_pricing(shop_id, database=database)
    except ListingContractError:
        pricing = None
    shop_profit_settings = get_shop_profit_settings(shop_id, database=database)
    marketplace_profit_settings = list_marketplace_profit_settings(
        shop_id, database=database
    )
    advertising_settings = get_listing_advertising_settings(
        shop_id, (listing.ebay_id for listing in listings), database=database
    )
    markups = get_listing_markups(shop_id, (listing.ebay_id for listing in listings), database=database)
    stock_modes = _listing_stock_modes(shop_id, (listing.ebay_id for listing in listings), database)
    restock_alerts = get_listing_restock_alerts(
        shop_id, (listing.ebay_id for listing in listings), database=database
    )
    available_states = _availability_states_by_product(product_ids, database)
    unavailable_states = _unavailability_states_by_product(product_ids, database)
    unavailability_history = _unavailability_history_by_product(product_ids, database)
    if product_ids:
        placeholders = ",".join("?" for _ in product_ids)
        source_rows = []
        queries = (
            f"""
            SELECT product.id, product.reference, product.title, product.url,
                   product.price, product.quantity, product.updated,
                   provider.id, provider.label
            FROM products product
            LEFT JOIN providers provider ON provider.id=product.providerId
            WHERE product.id IN ({placeholders})
            """,
            f"""
            SELECT product.id, product.reference, product.title, product.url,
                   product.price, product.quantity, product.updated,
                   NULL, NULL
            FROM products product
            WHERE product.id IN ({placeholders})
            """,
        )
        with connect_database(database) as conn:
            for query in queries:
                try:
                    source_rows = conn.execute(query, product_ids).fetchall()
                    break
                except sqlite3.OperationalError:
                    source_rows = []
        sources = {
            int(row[0]): {
                "productId": int(row[0]),
                "reference": str(row[1] or ""),
                "title": str(row[2] or ""),
                "sourceUrl": str(row[3] or ""),
                "price": str(row[4]) if row[4] is not None else None,
                "quantity": int(row[5]) if row[5] is not None else None,
                "updatedAt": int(row[6]) if row[6] is not None else None,
                "providerId": int(row[7]) if row[7] is not None else None,
                "providerLabel": str(row[8] or ""),
            }
            for row in source_rows
        }
    images_by_ebay_id, images_by_product_id = _listing_fallback_images(
        shop_id,
        (listing.ebay_id for listing in listings),
        product_ids,
        database,
    )
    try:
        default_marketplace_id = get_shop_preferences(shop_id, database=database).default_marketplace_id
    except ListingContractError:
        default_marketplace_id = None
    values = []
    for listing in listings:
        value = listing.to_dict()
        # The workspace exposes one provider-neutral identity.  The historical
        # eBay Custom Label remains an internal routing alias only.
        value["sku"] = canonical_skus.get(listing.ebay_id, value.get("sku") or "")
        sync_state = sync_states.get(listing.ebay_id)
        last_discovered_at = max(listing.last_seen_api_at or 0, listing.last_seen_csv_at or 0)
        if sync_state and sync_state[2] >= last_discovered_at:
            value["availableQuantity"] = sync_state[0]
            value["currentPrice"] = sync_state[1]
            value["commerceStateSource"] = "confirmed_sync"
            value["commerceUpdatedAt"] = sync_state[2]
        else:
            value["commerceStateSource"] = "discovery"
            value["commerceUpdatedAt"] = last_discovered_at or listing.updated_at
        value["lastListingSyncedAt"] = int(sync_state[2]) if sync_state else None
        regenerated_at = regeneration_times.get(listing.ebay_id)
        value["lastRegeneratedAt"] = int(regenerated_at) if regenerated_at else None
        candidate = candidates.get(listing.sku) if listing.link_status == "untracked" else None
        value["associationSuggestion"] = candidate
        value["source"] = sources.get(int(listing.product_id)) if listing.product_id is not None else None
        value["stockMode"] = stock_modes.get(listing.ebay_id) or None
        value["restockAlert"] = restock_alerts.get(
            listing.ebay_id, {"enabled": False, "eligible": False}
        )
        source = value["source"]
        quantity = source.get("quantity") if source else None
        value["supplierAvailable"] = quantity > 0 if quantity is not None else None
        if listing.product_id is not None:
            product_id = int(listing.product_id)
            history = unavailability_history.get(product_id, {})
            value["availableAverageDays"] = history.get("availableAverageDays")
            value["availableConfidenceIndex"] = history.get("confidenceIndex")
            value["availableConfidenceLevel"] = history.get("confidenceLevel", "unknown")
            value["unavailableAverageDays"] = history.get("averageDays")
            value["unavailableConfidenceIndex"] = history.get("confidenceIndex")
            value["unavailableConfidenceLevel"] = history.get("confidenceLevel", "unknown")
            if value["supplierAvailable"] is False:
                unavailable_state = unavailable_states.get(product_id, {})
                value["unavailableDays"] = unavailable_state.get("days", 0)
            else:
                value["unavailableDays"] = None
            if value["supplierAvailable"] is True:
                available_state = available_states.get(product_id, {})
                value["availableDays"] = available_state.get("days", 0)
            else:
                value["availableDays"] = None
        else:
            value["availableDays"] = None
            value["availableAverageDays"] = None
            value["availableConfidenceIndex"] = None
            value["availableConfidenceLevel"] = None
            value["unavailableDays"] = None
            value["unavailableAverageDays"] = None
            value["unavailableConfidenceIndex"] = None
            value["unavailableConfidenceLevel"] = None
        fallback_image = images_by_ebay_id.get(listing.ebay_id) or (
            images_by_product_id.get(int(listing.product_id)) if listing.product_id is not None else ""
        )
        _fill_listing_display_fallbacks(
            value,
            routes.get(listing.ebay_id),
            default_marketplace_id=default_marketplace_id,
            fallback_image=fallback_image,
        )
        value["autoStockPredicted"] = False
        if value["supplierAvailable"] is False and value["stockMode"] == "Auto":
            product_id = int(listing.product_id)
            history = unavailability_history.get(product_id, {})
            unavailable_state = unavailable_states.get(product_id, {})
            settings = get_marketplace_stock_settings(
                shop_id, value.get("marketplaceId") or "", database=database
            )
            value["autoStockPredicted"] = auto_stock_should_be_available(
                unavailable_since=unavailable_state.get("since"),
                average_unavailable_days=history.get("averageDays"),
                confidence_index=history.get("confidenceIndex"),
                settings=settings,
            )
            value["autoStockPrediction"] = {
                "minimumConfidence": settings.minimum_auto_stock_confidence,
                "shippingDelayBusinessDays": settings.shipping_delay_business_days,
            }
        compliance = compliance_states.get(listing.ebay_id) or empty_compliance(
            shop_id, listing.ebay_id, value.get("marketplaceId") or default_marketplace_id or ""
        )
        value["compliance"] = compliance.to_dict(
            managed=(
                is_vevor((value.get("source") or {}).get("providerLabel"))
                or is_vevor(str((value.get("source") or {}).get("sourceUrl") or "").replace(".", " "))
            )
        )
        source_price = value["source"].get("price") if value["source"] else None
        source_currency = infer_source_currency(
            value["source"].get("sourceUrl") if value["source"] else "",
            pricing.currency_code if pricing else "",
        )
        value["sourceCost"] = (
            {"value": source_price, "currency": source_currency}
            if source_price is not None and source_currency
            else None
        )
        if value["sourceCost"] is not None:
            source_eur_equivalent = eur_equivalent(
                source_price, source_currency, eur_rates
            )
            if source_eur_equivalent is not None:
                value["sourceCost"]["eurEquivalent"] = source_eur_equivalent
        markup = markups.get(listing.ebay_id)
        value["markup"] = markup.to_dict() if markup else None
        listing_marketplace_id = str(value.get("marketplaceId") or "")
        profit_settings = (
            marketplace_profit_settings.get(listing_marketplace_id)
            or shop_profit_settings
        )
        advertising_setting = advertising_settings.get(listing.ebay_id) or {}
        advertising_managed = advertising_setting.get("managed", True)
        default_advertising_rate = (
            profit_settings.default_advertising_rate if profit_settings else None
        )
        advertising_source = advertising_setting.get("source")
        advertising_rate = (
            advertising_setting.get("rate")
            if advertising_source == "ads_automation"
            else (
                default_advertising_rate
                if advertising_managed
                else advertising_setting.get("rate")
            )
        )
        if advertising_rate is None:
            advertising_rate = advertising_setting.get("rate")
        value["advertising"] = {
            "mode": (
                "automatic" if advertising_source == "ads_automation"
                else ("managed" if advertising_managed else "custom")
            ),
            "managed": advertising_managed,
            "rate": format(advertising_rate, "f") if advertising_rate is not None else None,
            "defaultRate": (
                format(default_advertising_rate, "f")
                if default_advertising_rate is not None else None
            ),
            "maximumRate": (
                format(profit_settings.maximum_advertising_rate, "f")
                if profit_settings is not None else "4"
            ),
            "editable": listing.remote_state == "active",
        }
        managed_price = calculate_minimum_price(
            source_price,
            profit_settings,
            advertising_rate=advertising_rate,
        )
        if value["markup"] is not None:
            value["markup"]["managedPrice"] = (
                format(managed_price, "f") if managed_price is not None else None
            )
        if markup and markup.target_price is not None:
            value["targetPrice"] = format(markup.target_price, "f")
        else:
            value["targetPrice"] = value.get("currentPrice")
        keeps_listing_sellable = (
            value["autoStockPredicted"] or value["stockMode"] == "Toujours"
        )
        if (
            keeps_listing_sellable
            and (not markup or markup.target_price is None)
            and managed_price is not None
        ):
            # The current eBay price can still be the 9.99 out-of-stock
            # sentinel.  Auto prediction and Toujours both keep the listing
            # sellable, so expose the managed price calculated from the
            # persisted last known supplier cost.
            value["targetPrice"] = format(managed_price, "f")
        if value["supplierAvailable"] is False and not keeps_listing_sellable:
            value["targetPrice"] = format(UNAVAILABLE_LISTING_PRICE, "f")
        profit_price = value.get("targetPrice") or value.get("currentPrice")
        price_eur_equivalent = eur_equivalent(
            profit_price, listing.currency, eur_rates
        )
        if price_eur_equivalent is not None:
            value["priceEurEquivalent"] = price_eur_equivalent
        current_price_eur_equivalent = eur_equivalent(
            value.get("currentPrice"), listing.currency, eur_rates
        )
        if current_price_eur_equivalent is not None:
            value["currentPriceEurEquivalent"] = current_price_eur_equivalent
        # Auto prediction and Toujours deliberately keep the listing sellable
        # while the supplier is temporarily out of stock.  The persisted
        # supplier price remains the basis for managed price/profit.  The 9.99
        # sentinel and hidden economics only apply when the listing is actually
        # kept unavailable.
        if value["supplierAvailable"] is False and not keeps_listing_sellable:
            value["profitEstimate"] = {
                "available": False,
                "reason": "supplier_unavailable",
            }
        elif source_currency and listing.currency and source_currency != listing.currency:
            value["profitEstimate"] = {
                "available": False,
                "reason": "currency_conversion_missing",
                "sourceCurrency": source_currency,
                "listingCurrency": listing.currency,
            }
        else:
            value["profitEstimate"] = estimate_profit(
                source_price,
                profit_price,
                listing.currency or source_currency,
                profit_settings,
                advertising_rate=advertising_rate,
            )
        if value["profitEstimate"].get("available"):
            profit_eur_equivalent = eur_equivalent(
                value["profitEstimate"].get("value"),
                value["profitEstimate"].get("currency"),
                eur_rates,
            )
            if profit_eur_equivalent is not None:
                value["profitEstimate"]["eurEquivalent"] = profit_eur_equivalent
        scrape = scrape_requests.get(int(listing.product_id)) if listing.product_id is not None else None
        value["sourceCheck"] = scrape.to_dict() if scrape else None
        value["waitingValidation"] = value["stockMode"] == "Validation req."
        protection = protections.get(listing.ebay_id)
        value["protection"] = protection.to_dict() if protection else None
        value["updatesBlocked"] = bool(
            protection or listing.remote_state != "active" or listing.link_status in {"conflict", "ignored"}
        )
        value["monitoringState"] = (
            "ignored"
            if listing.link_status == "ignored"
            else (
                "paused"
                if protection and protection.reason == "operator_hold"
                else (
                    "blocked"
                    if value["updatesBlocked"]
                    else "monitored" if listing.link_status == "linked" else "unmonitored"
                )
            )
        )
        values.append(value)
    return values


def _listing_provider_label(shop_id: int, ebay_id: str, database: str | Path) -> str:
    try:
        with connect_database(database) as conn:
            row = conn.execute(
                """SELECT COALESCE(provider.label, ''), COALESCE(product.url, '')
                   FROM listings listing
                   JOIN products product ON product.id=listing.productId
                   LEFT JOIN providers provider ON provider.id=product.providerId
                   WHERE listing.shopId=? AND CAST(listing.ebayId AS TEXT)=?
                   LIMIT 1""",
                (int(shop_id), str(ebay_id)),
            ).fetchone()
    except sqlite3.OperationalError:
        return ""
    return f"{row[0]} {str(row[1]).replace('.', ' ')}" if row else ""


def _fill_listing_display_fallbacks(
    value: dict,
    route,
    *,
    default_marketplace_id: str | None = None,
    fallback_image: str = "",
) -> None:
    """Keep ended or incomplete eBay rows identifiable from the linked source."""

    source = value.get("source") or {}
    if not str(value.get("title") or "").strip():
        value["title"] = str(source.get("title") or "")
    if not str(value.get("sku") or "").strip():
        sku = str(source.get("reference") or "")
        if not sku and route is not None:
            sku = str(route.sku or "")
        value["sku"] = sku
    if not str(value.get("imageUrl") or "").strip() and fallback_image:
        value["imageUrl"] = fallback_image
        if value.get("source") is not None:
            value["source"]["imageUrl"] = fallback_image
    marketplace = str(value.get("marketplaceId") or "")
    if marketplace in {"", "EBAY_UNKNOWN"}:
        route_marketplace = str(getattr(route, "marketplace_id", "") or "")
        if route_marketplace and route_marketplace != "EBAY_UNKNOWN":
            value["marketplaceId"] = route_marketplace
        elif default_marketplace_id and default_marketplace_id != "EBAY_UNKNOWN":
            value["marketplaceId"] = default_marketplace_id
    if str(value.get("apiModel") or "unknown") == "unknown" and route is not None and route.api_model:
        value["apiModel"] = route.api_model


def _https_image_url(value: object) -> str:
    url = str(value or "").strip().replace("&amp;", "&")
    return url if url.startswith("https://") else ""


def _unavailability_states_by_product(product_ids: list[int], database: str | Path) -> dict[int, dict]:
    """Days since the latest unavailable tracking, without materializing LastUnavailableTracking."""

    ids = sorted({int(product_id) for product_id in product_ids})
    if not ids:
        return {}
    placeholders = ",".join("?" for _ in ids)
    now = int(time.time())
    with connect_database(database) as conn:
        try:
            rows = conn.execute(
                f"""
                SELECT t.productId, t.created
                FROM trackings t
                JOIN (
                    SELECT productId, MAX(created) AS last_created
                    FROM trackings
                    WHERE productId IN ({placeholders})
                    GROUP BY productId
                ) last ON last.productId = t.productId AND last.last_created = t.created
                WHERE t.available = 0
                """,
                ids,
            ).fetchall()
        except sqlite3.OperationalError:
            try:
                rows = conn.execute(
                    f"""
                    SELECT productId, max_created
                    FROM LastUnavailableTracking
                    WHERE productId IN ({placeholders})
                    """,
                    ids,
                ).fetchall()
            except sqlite3.OperationalError:
                return {}
    states: dict[int, dict] = {}
    for product_id, created in rows:
        if created is None:
            states[int(product_id)] = {"days": 0, "since": None}
            continue
        states[int(product_id)] = {
            "days": max(0, int((now - int(created)) / 86400)),
            "since": int(created),
        }
    return states


def _availability_states_by_product(product_ids: list[int], database: str | Path) -> dict[int, dict]:
    """Days elapsed since the supplier product most recently became available."""

    ids = sorted({int(product_id) for product_id in product_ids})
    if not ids:
        return {}
    placeholders = ",".join("?" for _ in ids)
    now = int(time.time())
    try:
        with connect_database(database) as conn:
            rows = conn.execute(
                f"""SELECT t.productId, t.created
                    FROM trackings t
                    JOIN (
                        SELECT productId, MAX(created) AS last_created
                        FROM trackings
                        WHERE productId IN ({placeholders})
                        GROUP BY productId
                    ) last ON last.productId=t.productId AND last.last_created=t.created
                    WHERE t.available=1""",
                ids,
            ).fetchall()
    except sqlite3.OperationalError:
        return {}
    return {
        int(product_id): {
            "days": max(0, int((now - int(created)) / 86400)) if created is not None else 0,
            "since": int(created) if created is not None else None,
        }
        for product_id, created in rows
    }


def _unavailability_history_by_product(
    product_ids: list[int], database: str | Path
) -> dict[int, dict[str, int | str | None]]:
    """Return historical unavailable duration and the existing 0-10 cycle index."""

    ids = sorted({int(product_id) for product_id in product_ids})
    if not ids:
        return {}
    placeholders = ",".join("?" for _ in ids)
    try:
        with connect_database(database) as conn:
            object_row = conn.execute(
                "SELECT type FROM sqlite_master WHERE name='products_average_durations'"
            ).fetchone()
            columns = {
                str(row[1])
                for row in conn.execute(
                    "PRAGMA table_info(products_average_durations)"
                ).fetchall()
            }
            available_average = "avg_avail" if "avg_avail" in columns else "NULL"
            if object_row and str(object_row[0]) == "view":
                # The legacy view applies LEAD() to the complete trackings
                # table before its outer id filter.  SQLite therefore
                # materializes every product's history even when the current
                # page contains one listing.  Filter before the window while
                # preserving the view's duration and confidence formulas.
                rows = conn.execute(
                    f"""
                    WITH durations AS (
                        SELECT productId,
                               available,
                               created,
                               LEAD(created) OVER (
                                   PARTITION BY productId ORDER BY created
                               ) AS next_created
                        FROM trackings
                        WHERE productId IN ({placeholders})
                    )
                    SELECT productId,
                           CAST(ROUND((AVG(CASE WHEN available = 1 THEN
                               COALESCE(next_created, strftime('%s', 'now')) - created
                           END) / 86400) + 0.5) AS INTEGER) AS avg_avail,
                           CAST(ROUND((AVG(CASE WHEN available = 0 THEN
                               COALESCE(next_created, strftime('%s', 'now')) - created
                           END) / 86400) + 0.5) AS INTEGER) AS avg_unavail,
                           CASE
                               WHEN SUM(CASE WHEN available = 1 THEN 1 ELSE 0 END) = 0 THEN NULL
                               WHEN SUM(CASE WHEN available = 1 THEN 1 ELSE 0 END) <= 2 THEN 1
                               WHEN SUM(CASE WHEN available = 1 THEN 1 ELSE 0 END) <= 4 THEN 2
                               WHEN SUM(CASE WHEN available = 1 THEN 1 ELSE 0 END) <= 6 THEN 3
                               WHEN SUM(CASE WHEN available = 1 THEN 1 ELSE 0 END) <= 8 THEN 4
                               ELSE 5
                           END AS idx_avail,
                           CASE
                               WHEN SUM(CASE WHEN available = 0 THEN 1 ELSE 0 END) = 0 THEN NULL
                               WHEN SUM(CASE WHEN available = 0 THEN 1 ELSE 0 END) <= 2 THEN 1
                               WHEN SUM(CASE WHEN available = 0 THEN 1 ELSE 0 END) <= 4 THEN 2
                               WHEN SUM(CASE WHEN available = 0 THEN 1 ELSE 0 END) <= 6 THEN 3
                               WHEN SUM(CASE WHEN available = 0 THEN 1 ELSE 0 END) <= 8 THEN 4
                               ELSE 5
                           END AS idx_unavail
                    FROM durations
                    GROUP BY productId
                    """,
                    ids,
                ).fetchall()
            else:
                # Tests and transitional databases may materialize the
                # historical object as a table instead of the legacy view.
                rows = conn.execute(
                    f"""SELECT id, {available_average}, avg_unavail, idx_avail, idx_unavail
                        FROM products_average_durations
                        WHERE id IN ({placeholders})""",
                    ids,
                ).fetchall()
    except sqlite3.OperationalError:
        return {}

    history = {}
    for product_id, available_average_days, average_days, available_index, unavailable_index in rows:
        indexes = (available_index, unavailable_index)
        index = sum(int(value) for value in indexes if value is not None)
        index = index or None
        if index is None:
            level = "unknown"
        elif index <= 2:
            level = "very_low"
        elif index <= 4:
            level = "low"
        elif index <= 6:
            level = "medium"
        elif index <= 8:
            level = "high"
        else:
            level = "very_high"
        history[int(product_id)] = {
            "availableAverageDays": int(available_average_days) if available_average_days is not None else None,
            "averageDays": int(average_days) if average_days is not None else None,
            "confidenceIndex": index,
            "confidenceLevel": level,
        }
    return history


def _listing_fallback_images(
    shop_id: int,
    ebay_ids,
    product_ids: list[int],
    database: str | Path,
) -> tuple[dict[str, str], dict[int, str]]:
    """Load a thumbnail from publication drafts when eBay no longer returns one."""

    by_ebay_id: dict[str, str] = {}
    by_product_id: dict[int, str] = {}
    item_ids = sorted({str(item_id) for item_id in ebay_ids if str(item_id)})
    try:
        with connect_database(database) as conn:
            if item_ids:
                placeholders = ",".join("?" for _ in item_ids)
                try:
                    rows = conn.execute(
                        f"""
                        SELECT workflow.listingId,
                               json_extract(draft.currentSnapshotJson, '$.proposal.images[0]')
                        FROM ebayAssistedPublicationWorkflows workflow
                        JOIN ebayListingDrafts draft ON draft.id = workflow.listingDraftId
                        WHERE draft.shopId = ?
                          AND workflow.listingId IN ({placeholders})
                        """,
                        (int(shop_id), *item_ids),
                    ).fetchall()
                except sqlite3.OperationalError:
                    rows = []
                for ebay_id, image in rows:
                    url = _https_image_url(image)
                    if url:
                        by_ebay_id[str(ebay_id)] = url
                missing = [item_id for item_id in item_ids if item_id not in by_ebay_id]
                if missing:
                    placeholders = ",".join("?" for _ in missing)
                    try:
                        rows = conn.execute(
                            f"""
                            SELECT workflow.listingId,
                                   json_extract(
                                       submission.inventoryPayloadJson,
                                       '$.product.imageUrls[0]'
                                   )
                            FROM ebayAssistedPublicationWorkflows workflow
                            JOIN ebayListingDraftSubmissions submission
                              ON submission.listingDraftId = workflow.listingDraftId
                            WHERE workflow.listingId IN ({placeholders})
                            """,
                            missing,
                        ).fetchall()
                    except sqlite3.OperationalError:
                        rows = []
                    for ebay_id, image in rows:
                        url = _https_image_url(image)
                        if url and str(ebay_id) not in by_ebay_id:
                            by_ebay_id[str(ebay_id)] = url
            if product_ids:
                placeholders = ",".join("?" for _ in product_ids)
                try:
                    rows = conn.execute(
                        f"""
                        SELECT product.id,
                               COALESCE(
                                   json_extract(draft.canonicalPayloadJson, '$.images[0]'),
                                   json_extract(capture.rawPayloadJson, '$.images[0]')
                               )
                        FROM products product
                        JOIN ebaySourceCaptures capture ON capture.sourceUrl = product.url
                        LEFT JOIN ebayProductDrafts draft ON draft.sourceCaptureId = capture.id
                        WHERE product.id IN ({placeholders})
                        ORDER BY draft.id DESC
                        """,
                        product_ids,
                    ).fetchall()
                except sqlite3.OperationalError:
                    rows = []
                for product_id, image in rows:
                    url = _https_image_url(image)
                    if url and int(product_id) not in by_product_id:
                        by_product_id[int(product_id)] = url
    except sqlite3.OperationalError:
        return {}, {}
    return by_ebay_id, by_product_id


def _listing_regeneration_times(shop_id: int, ebay_ids, database: str | Path) -> dict[str, int]:
    """Read the last regeneration stamp without mutating discovery history."""

    item_ids = sorted({str(item_id) for item_id in ebay_ids if str(item_id)})
    if not item_ids:
        return {}
    placeholders = ",".join("?" for _ in item_ids)
    try:
        with connect_database(database) as conn:
            rows = conn.execute(
                f"""
                SELECT ebayId, regeneratedAt
                FROM ebayListingRegenerations
                WHERE shopId=? AND ebayId IN ({placeholders})
                """,
                (int(shop_id), *item_ids),
            ).fetchall()
    except sqlite3.OperationalError:
        return {}
    return {str(row[0]): int(row[1]) for row in rows if row[1] is not None}


def _listing_sync_states(shop_id: int, ebay_ids, database: str | Path) -> dict[str, tuple[int, str, int]]:
    """Read the latest eBay-confirmed price/stock without mutating discovery history."""

    item_ids = sorted({str(item_id) for item_id in ebay_ids if str(item_id)})
    if not item_ids:
        return {}
    placeholders = ",".join("?" for _ in item_ids)
    try:
        with connect_database(database) as conn:
            rows = conn.execute(
                f"""
                SELECT ebayId, quantity, price, lastSyncedAt
                FROM ebayListingSyncState
                WHERE shopId=? AND ebayId IN ({placeholders})
                """,
                (int(shop_id), *item_ids),
            ).fetchall()
    except sqlite3.OperationalError:
        return {}
    return {
        str(row[0]): (int(row[1]), str(row[2]), int(row[3]))
        for row in rows
    }


def _listing_stock_modes(shop_id: int, ebay_ids, database: str | Path) -> dict[str, str]:
    item_ids = sorted({str(item_id) for item_id in ebay_ids if str(item_id)})
    if not item_ids:
        return {}
    placeholders = ",".join("?" for _ in item_ids)
    try:
        with connect_database(database) as conn:
            rows = conn.execute(
                f"""
                SELECT CAST(listing.ebayId AS TEXT), quantity.label
                FROM listings listing
                LEFT JOIN quantities quantity ON quantity.id = listing.quantityId
                WHERE listing.shopId = ?
                  AND CAST(listing.ebayId AS TEXT) IN ({placeholders})
                """,
                (int(shop_id), *item_ids),
            ).fetchall()
    except sqlite3.OperationalError:
        return {}
    return {str(row[0]): str(row[1] or "") for row in rows if row[0]}


def _initialize_editable_shop_settings(database: str | Path) -> None:
    with connect_database(database) as conn:
        conn.executescript(
            SHOP_PUBLICATION_SETTINGS_SCHEMA
            + SHOP_PRICING_SCHEMA
            + MARKETPLACE_ITEM_LOCATION_SCHEMA
            + MARKETPLACE_STOCK_SETTINGS_SCHEMA
        )


def _shop_settings_payload(shop_id: int, database: str | Path) -> dict:
    pricing = get_shop_listing_pricing(shop_id, database=database)
    profit = get_shop_profit_settings(shop_id, database=database)
    marketplace_profits = list_marketplace_profit_settings(shop_id, database=database)
    marketplace_stock = list_marketplace_stock_settings(shop_id, database=database)
    integration = get_shop_integration_settings(shop_id, database=database)
    connection = get_shop_connection(shop_id, database=str(database))
    with connect_database(database) as conn:
        row = conn.execute(
            "SELECT name, defaultQuantity FROM shopParameters WHERE shopId=?",
            (shop_id,),
        ).fetchone()
    enabled_marketplaces = ()
    item_locations = ()
    if connection is not None:
        try:
            enabled_marketplaces = get_enabled_seller_marketplace_configs(connection.account_id, database=database)
            item_locations = list_marketplace_item_locations(
                connection.account_id, database=database
            )
        except sqlite3.OperationalError:
            enabled_marketplaces = ()
            item_locations = ()
    location_by_marketplace = {
        location.marketplace_id: location for location in item_locations
    }
    marketplace_ids = _available_marketplace_ids(shop_id, database)
    marketplace_ids.update(config.marketplace_id for config in enabled_marketplaces)
    marketplace_ids.update(location_by_marketplace)

    def marketplace_profit_payload(marketplace_id: str) -> dict:
        configured = marketplace_profits.get(marketplace_id)
        effective = configured or profit
        payload = effective.to_dict() if effective else {
            "ebayVariableFeeRate": None,
            "ebayFixedFee": None,
            "defaultAdvertisingRate": None,
            "maximumAdvertisingRate": "4",
            "minimumNetMargin": "17",
            "marginCoefficient": "0.5",
            "marginBase": "7",
        }
        payload["marketplaceId"] = marketplace_id
        payload["configured"] = configured is not None
        payload["inheritedFromShop"] = configured is None and profit is not None
        payload["adsAutomation"] = get_ads_automation_settings(
            shop_id, marketplace_id, database=database
        ).to_dict()
        return payload

    return {
        "shopId": shop_id,
        "name": (
            "" if row and str(row[0] or "").strip().upper().endswith("UNDEFINED")
            else str(row[0] or "").strip()
        ) if row else "",
        "connection": {
            "connected": connection is not None,
            "apiEnabled": bool(connection and connection.enabled),
            "marketplaces": [config.marketplace_id for config in enabled_marketplaces],
        },
        "sellingLimit": get_selling_limit_settings(shop_id, database=database),
        "itemLocations": [
            {
                **(
                    location_by_marketplace[marketplace_id].to_dict()
                if marketplace_id in location_by_marketplace
                else {
                    "marketplaceId": marketplace_id,
                    "merchantLocationKey": None,
                    "name": "",
                    "addressLine1": "",
                    "addressLine2": "",
                    "city": "",
                    "stateOrProvince": "",
                    "postalCode": "",
                    "country": marketplace_id.removeprefix("EBAY_")[:2],
                    "lastSyncedAt": None,
                    "lastError": None,
                }),
                "profitCalculation": marketplace_profit_payload(marketplace_id),
                "stockStrategy": (
                    marketplace_stock.get(marketplace_id)
                    or get_marketplace_stock_settings(shop_id, marketplace_id, database=database)
                ).to_dict(),
            }
            for marketplace_id in sorted(marketplace_ids)
        ],
        "defaults": {
            "defaultQuantity": int(row[1]) if row else 1,
            "defaultMargin": format(pricing.default_margin, "f") if pricing else "3",
            "defaultPricingMode": pricing.default_pricing_mode if pricing else "percent",
            "defaultAmount": (
                format(pricing.default_amount, "f")
                if pricing and pricing.default_amount is not None
                else None
            ),
            "currencyCode": pricing.currency_code if pricing else "EUR",
            "ebayVariableFeeRate": (
                format(profit.ebay_variable_fee_rate, "f") if profit else None
            ),
            "ebayFixedFee": format(profit.ebay_fixed_fee, "f") if profit else None,
            "defaultAdvertisingRate": (
                format(profit.default_advertising_rate, "f") if profit else None
            ),
            "maximumAdvertisingRate": (
                format(profit.maximum_advertising_rate, "f") if profit else "4"
            ),
            "minimumNetMargin": (
                format(profit.minimum_net_margin, "f") if profit else None
            ),
            "marginCoefficient": (
                format(profit.margin_coefficient, "f") if profit else None
            ),
            "marginBase": format(profit.margin_base, "f") if profit else None,
            "integrationValidated": integration.integration_validated,
        },
    }


def _table_exists(conn, table: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone() is not None


def _optional_filter(payload: dict, name: str) -> str | None:
    value = payload.get(name)
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise DiscoveredListingError(f"{name} must be a string")
    return value.strip()


def _listing_item_id_filter(payload: dict) -> list[str] | None:
    values = payload.get("itemIds")
    if values is None:
        return None
    if not isinstance(values, list) or len(values) > 200:
        raise DiscoveredListingError("itemIds must be an array of at most 200 values")
    normalized = list(dict.fromkeys(str(value).strip() for value in values))
    if any(not value.isdigit() for value in normalized):
        raise DiscoveredListingError("itemIds must contain numeric eBay IDs")
    return normalized


def _availability_filter(payload: dict) -> str:
    value = payload.get("availability", "all")
    if value in (None, ""):
        return "all"
    if not isinstance(value, str) or value not in {
        "all",
        "available",
        "unavailable",
        "waiting",
    }:
        raise DiscoveredListingError(
            "availability must be all, available, unavailable or waiting"
        )
    return value


def _stock_mode_filter(payload: dict) -> str | None:
    value = payload.get("stockMode")
    if value in (None, ""):
        return None
    if not isinstance(value, str) or value not in {"Suiveur", "Auto", "Toujours"}:
        raise DiscoveredListingError("stockMode must be Suiveur, Auto or Toujours")
    return value


def init_app(app) -> None:
    configure_database_concurrency()
    initialize_selling_limit_schema(app.config.get("EBAY_LISTING_DATABASE", DATABASE))
    app.register_blueprint(shop_overview_api)
    from projects.seller_workspace.services.ebay.listing.optimization_api import (
        init_app as init_listing_optimization_api,
    )
    init_listing_optimization_api(app)
    from projects.seller_workspace.services.supplier_monitor.alerts_api import destination_alerts_api
    app.register_blueprint(destination_alerts_api)
