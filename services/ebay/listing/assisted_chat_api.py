from __future__ import annotations
from projects.seller_workspace.core.database import connect_database

import copy
import json
import hashlib
from dataclasses import asdict
from pathlib import Path

from flask import Blueprint, current_app, jsonify, request

from projects.seller_workspace.core.database import DATABASE, sqlite3
from projects.seller_workspace.services.ebay.client import EbayApiError, EbayConfigurationError
from projects.seller_workspace.services.ebay.inventory_client import EbayInventoryRequestError
from projects.seller_workspace.services.ebay.accounts import (
    get_connected_shop_marketplace,
    get_shop_connection,
    get_valid_access_token,
)
from projects.seller_workspace.services.ebay.listing.capture_api import _bearer_token, _shop_token_matches
from projects.seller_workspace.services.ebay.listing.assisted_publication_repository import (
    AssistedPublicationRepository,
    workflow_to_dict,
)
from projects.seller_workspace.services.ebay.listing.assisted_publication_service import (
    PUBLICATION_IMMEDIATE,
    PUBLICATION_REVIEW,
    confirm_assisted_publication,
    normalize_publication_mode,
    prepare_assisted_publication,
)
from projects.seller_workspace.services.ebay.listing.config import require_listing_creation_enabled
from projects.seller_workspace.services.ebay.listing.item_draft import (
    build_item_draft_preparation,
    require_item_draft_scope,
)
from projects.seller_workspace.services.ebay.listing.item_draft_client import EbayItemDraftClient
from projects.seller_workspace.services.ebay.listing.item_draft_repository import ItemDraftSubmissionRepository
from projects.seller_workspace.services.ebay.listing.item_draft_submission import submit_item_draft
from projects.seller_workspace.services.ebay.listing.heater_listing_policy import (
    enforce_heater_category_resolution,
    is_heater_product,
)
from projects.seller_workspace.services.ebay.listing.marketplace_discovery import discover_shop_seller_marketplaces
from projects.seller_workspace.services.ebay.listing.description_engine import coerce_description_template
from projects.seller_workspace.services.ebay.listing.models import (
    SUPPORTED_MARKETPLACES,
    CategoryCandidate,
    CategoryResolutionRequest,
    ListingContractError,
    parse_prepared_listing_draft,
    parse_category_resolution,
)
from projects.seller_workspace.services.ebay.listing.repository import (
    canonical_product_from_stored,
    get_listing_draft,
    get_listing_draft_product_id,
    get_product_source,
    product_draft_belongs_to_shop,
    record_draft_review,
    record_llm_run,
)
from projects.seller_workspace.services.ebay.listing.review import (
    DraftReviewFeedback,
    build_draft_review_feedback,
)
from projects.seller_workspace.services.ebay.listing.aspect_completion import MissingRequiredAspectsError
from projects.seller_workspace.services.ebay.listing.product_identifiers import (
    PRODUCT_IDENTIFIER_UNAVAILABLE,
    is_mpn_aspect_name,
)
from projects.seller_workspace.services.ebay.listing.review_workspace import validate_and_accept_listing_draft
from projects.seller_workspace.services.ebay.listing.shop_pricing import get_shop_listing_pricing
from projects.seller_workspace.services.ebay.listing.shop_settings import get_shop_integration_settings
from projects.seller_workspace.services.ebay.listing.validator import (
    ListingValidationError,
    validate_category_resolution,
)
from projects.seller_workspace.services.ebay.listing.listing_regeneration import (
    build_regeneration_listing_request,
    resolve_listing_for_regeneration,
)
from projects.seller_workspace.services.ebay.listing.workflow import (
    build_persisted_category_request,
    build_persisted_listing_request,
    prepare_persisted_listing_draft,
    prepare_regenerated_listing_draft,
    prepare_title_only_regenerated_listing_draft,
)
from projects.seller_workspace.services.ebay.listing_economics import shop_advertising_rate
from projects.seller_workspace.services.ebay.llm.mock_provider import ManualChatListingLlmProvider
from projects.seller_workspace.services.ebay.llm.base import ListingLlmCallMetadata
from projects.seller_workspace.services.ebay.llm.prompt_contracts import (
    category_prompt_contract,
    listing_fields_prompt_contract,
    primary_listing_image_url,
    render_category_correction_prompt,
    render_chat_prompt,
    render_fields_correction_prompt,
    render_wrong_schema_correction_prompt,
)
from projects.seller_workspace.services.ebay.taxonomy.client import EbayTaxonomyClient
from projects.seller_workspace.services.ebay.taxonomy.browse_category_discovery import (
    BrowseCategoryDiscovery,
    EbayBrowseCategoryDiscovery,
)
from projects.seller_workspace.services.ebay.taxonomy.category_memory import (
    RememberedCategory,
    TaxonomyCategoryMemory,
)
from projects.seller_workspace.services.ebay.taxonomy.repository import TaxonomyRepository
from projects.seller_workspace.services.ebay.taxonomy.rejection_memory import TaxonomyQueryRejectionMemory
from projects.seller_workspace.services.ebay.taxonomy.resolver import LazyTaxonomyResolver, normalize_taxonomy_query

CHATGPT_TEMPORARY_URL = "https://chatgpt.com/?temporary-chat=true"
MAX_CATEGORY_REFINEMENTS = 6
FINAL_CATEGORY_DECISION_AFTER = 5
MAX_CATEGORY_CANDIDATE_HISTORY = 120

assisted_chat_api = Blueprint("ebay_listing_assisted_chat", __name__)


def _database() -> str | Path:
    return current_app.config.get("EBAY_LISTING_DATABASE", DATABASE)


def _cors(response):
    response.headers["Access-Control-Allow-Origin"] = "*"
    response.headers["Access-Control-Allow-Methods"] = "POST, OPTIONS"
    response.headers["Access-Control-Allow-Headers"] = "Authorization, Content-Type"
    response.headers["Access-Control-Max-Age"] = "600"
    return response


def _error(message: str, status: int, extra: dict | None = None):
    payload = {"ok": False, "error": message}
    if extra:
        payload.update(extra)
    return _cors(jsonify(payload)), status


def _inventory_publication_error(exc: EbayInventoryRequestError) -> tuple[str, int, dict]:
    """Keep permanent seller-policy errors out of the automatic retry loop."""
    error_ids = tuple(str(value) for value in exc.error_ids)
    extra = {
        "retryable": exc.transient,
        "ebayErrorIds": list(error_ids),
        "ebayRequestId": exc.request_id or None,
    }
    if "21920443" in error_ids:
        extra.update({
            "code": "seller_return_policy_non_compliant",
            "retryable": False,
            "ebayMessage": str(exc),
            "operatorAction": (
                "Use an eBay UK return policy with a return window of at least 30 days "
                "and return postage paid by the seller, then retry listing preparation."
            ),
        })
        return (
            "Politique de retour eBay UK incompatible (21920443). Pour cette catégorie "
            "Parts & Accessories, sélectionnez une politique d’au moins 30 jours avec "
            "les frais de retour payés par le vendeur, puis cliquez sur « Relancer la "
            "préparation ». Aucun champ produit n’est à modifier.",
            409,
            extra,
        )
    return str(exc), 502, extra


def _taxonomy():
    configured = current_app.config.get("EBAY_LISTING_TAXONOMY")
    if configured is not None:
        return configured
    return LazyTaxonomyResolver(TaxonomyRepository(_database()), EbayTaxonomyClient())


def _taxonomy_rejection_memory() -> TaxonomyQueryRejectionMemory:
    return TaxonomyQueryRejectionMemory(_database())


def _taxonomy_category_memory() -> TaxonomyCategoryMemory:
    return TaxonomyCategoryMemory(_database())


def _browse_category_discovery() -> EbayBrowseCategoryDiscovery | None:
    configured = current_app.config.get("EBAY_LISTING_CATEGORY_DISCOVERY")
    if configured is False:
        return None
    if configured is not None:
        return configured
    # Unit tests opt in with an explicit fake. Production uses the real eBay
    # Browse API through the existing application-token provider.
    if current_app.config.get("TESTING"):
        return None
    return EbayBrowseCategoryDiscovery(_database())


def _authenticated_request_payload():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        raise ListingContractError("a JSON object is required")
    shop_id = payload.get("shopId")
    product_draft_id = payload.get("productDraftId")
    marketplace_id = payload.get("marketplaceId")
    if isinstance(shop_id, bool) or not isinstance(shop_id, int) or shop_id <= 0:
        raise ListingContractError("shopId must be a positive integer")
    if isinstance(product_draft_id, bool) or not isinstance(product_draft_id, int) or product_draft_id <= 0:
        raise ListingContractError("productDraftId must be a positive integer")
    if marketplace_id not in SUPPORTED_MARKETPLACES:
        raise ListingContractError(f"unsupported marketplaceId: {marketplace_id}")
    token = _bearer_token()
    if token is None or not _shop_token_matches(shop_id, token, _database()):
        raise PermissionError("invalid shop credentials")
    if not product_draft_belongs_to_shop(product_draft_id, shop_id, database=_database()):
        raise PermissionError("product draft does not belong to this shop")
    taxonomy_query = payload.get("taxonomyQuery")
    if taxonomy_query is not None and (not isinstance(taxonomy_query, str) or not taxonomy_query.strip()):
        raise ListingContractError("taxonomyQuery must be a non-empty string when supplied")
    return payload, shop_id, product_draft_id, marketplace_id, taxonomy_query


@assisted_chat_api.route(
    "/api/ebay/listing-assistant/marketplaces",
    methods=["POST"],
    provide_automatic_options=False,
)
def seller_marketplaces():
    try:
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            raise ListingContractError("a JSON object is required")
        shop_id = payload.get("shopId")
        if isinstance(shop_id, bool) or not isinstance(shop_id, int) or shop_id <= 0:
            raise ListingContractError("shopId must be a positive integer")
        token = _bearer_token()
        if token is None or not _shop_token_matches(shop_id, token, _database()):
            raise PermissionError("invalid shop credentials")
        marketplaces = discover_shop_seller_marketplaces(
            shop_id,
            database=_database(),
            refresh=payload.get("refresh") is True,
        )
        return _cors(
            jsonify(
                {
                    "ok": True,
                    "marketplaces": [value.to_dict() for value in marketplaces],
                    "availableMarketplaces": [value.to_dict() for value in marketplaces if value.ready],
                }
            )
        )
    except PermissionError as exc:
        return _error(str(exc), 401)
    except (ListingContractError, ValueError) as exc:
        return _error(str(exc), 422)
    except (EbayApiError, EbayConfigurationError) as exc:
        return _error(str(exc), 502)


def _taxonomy_query_history(payload: dict) -> tuple[str, ...]:
    raw = payload.get("taxonomyQueryHistory")
    if raw is None:
        return ()
    if not isinstance(raw, list) or len(raw) > MAX_CATEGORY_REFINEMENTS:
        raise ListingContractError(f"taxonomyQueryHistory must contain at most {MAX_CATEGORY_REFINEMENTS} strings")
    history = []
    for value in raw:
        if not isinstance(value, str) or not value.strip():
            raise ListingContractError("taxonomyQueryHistory must contain non-empty strings")
        normalized = value.strip()[:350]
        if normalize_taxonomy_query(normalized) not in {normalize_taxonomy_query(item) for item in history}:
            history.append(normalized)
    return tuple(history)


def _category_response_count(payload: dict) -> int:
    raw = payload.get("categoryResponseCount", 0)
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 0:
        raise ListingContractError("categoryResponseCount must be a non-negative integer")
    return min(raw, FINAL_CATEGORY_DECISION_AFTER + 1)


def _category_candidate_history(payload: dict) -> tuple[CategoryCandidate, ...]:
    raw = payload.get("categoryCandidateHistory")
    if raw is None:
        return ()
    if not isinstance(raw, list) or len(raw) > MAX_CATEGORY_CANDIDATE_HISTORY:
        raise ListingContractError(
            f"categoryCandidateHistory must contain at most {MAX_CATEGORY_CANDIDATE_HISTORY} candidates"
        )
    candidates = []
    seen = set()
    for item in raw:
        if not isinstance(item, dict):
            raise ListingContractError("categoryCandidateHistory entries must be objects")
        category_id = str(item.get("category_id") or "").strip()
        name = str(item.get("name") or "").strip()
        path = item.get("path")
        if not category_id or not name or not isinstance(path, list):
            raise ListingContractError("categoryCandidateHistory entries require category_id, name and path")
        if category_id in seen:
            continue
        normalized_path = tuple(str(value).strip() for value in path if str(value).strip())
        candidates.append(CategoryCandidate(category_id, name[:350], normalized_path, True))
        seen.add(category_id)
    return tuple(candidates)


def _candidate_payload(candidates) -> list[dict]:
    return [
        {
            "category_id": candidate.category_id,
            "name": candidate.name,
            "path": list(candidate.path),
        }
        for candidate in candidates
    ]


def _with_candidate_history(
    request: CategoryResolutionRequest,
    history: tuple[CategoryCandidate, ...],
) -> CategoryResolutionRequest:
    if not history:
        return request
    merged = []
    seen = set()
    for candidate in (*history, *request.candidates):
        if candidate.category_id in seen:
            continue
        merged.append(candidate)
        seen.add(candidate.category_id)
    return CategoryResolutionRequest(request.marketplace_id, request.source, tuple(merged))


def _prefer_unseen_candidates(
    request: CategoryResolutionRequest,
    history: tuple[CategoryCandidate, ...],
) -> CategoryResolutionRequest:
    seen = {candidate.category_id for candidate in history}
    unseen = tuple(candidate for candidate in request.candidates if candidate.category_id not in seen)
    if not unseen:
        return request
    return CategoryResolutionRequest(request.marketplace_id, request.source, unseen)


def _closest_fallback_enabled(payload: dict, response_count: int) -> bool:
    return (
        payload.get("categoryDecisionMode") == "closest_fallback"
        and response_count >= FINAL_CATEGORY_DECISION_AFTER + 1
    )


def _normalize_closest_fallback(raw_category: dict, enabled: bool) -> dict:
    if not enabled:
        return raw_category
    return {
        **raw_category,
        "reason": "Closest available category selected after exhaustive taxonomy search.",
        "refined_query": None,
    }


def _category_request(
    product_draft_id: int,
    marketplace_id: str,
    taxonomy_query: str | None,
    taxonomy_query_history: tuple[str, ...] = (),
    pinned_category: CategoryCandidate | None = None,
):
    # History prevents repeated searches; it must not cause extra eBay calls.
    # The current query already exposes up to 20 ranked suggestions.
    del taxonomy_query_history
    category_request = build_persisted_category_request(
        product_draft_id,
        marketplace_id,
        _taxonomy(),
        taxonomy_query=taxonomy_query,
        database=_database(),
    )
    if pinned_category is None or is_heater_product(category_request.source):
        return category_request
    candidates = (pinned_category,) + tuple(
        candidate for candidate in category_request.candidates if candidate.category_id != pinned_category.category_id
    )
    return CategoryResolutionRequest(
        category_request.marketplace_id,
        category_request.source,
        candidates[:20],
    )


def _category_request_with_memory(
    product_draft_id: int,
    marketplace_id: str,
    taxonomy_query: str | None,
    taxonomy_query_history: tuple[str, ...] = (),
) -> tuple[
    CategoryResolutionRequest,
    CategoryCandidate | None,
    RememberedCategory | None,
    BrowseCategoryDiscovery | None,
]:
    """Pin a proven category on the first cycle while keeping eBay validation."""

    stored = get_product_source(product_draft_id, database=_database())
    if stored is None:
        raise ListingContractError(f"product draft does not exist: {product_draft_id}")
    source = canonical_product_from_stored(stored)
    if is_heater_product(source):
        return (
            _category_request(
                product_draft_id,
                marketplace_id,
                taxonomy_query,
                taxonomy_query_history,
            ),
            None,
            None,
            None,
        )
    rejected_category_ids = set(
        _taxonomy_rejection_memory().list_source_category_ids(
            marketplace_id,
            source_type=source.source_type,
            source_id=source.source_id,
        )
    )
    # Positive memory may also recover an in-flight workflow after refinement.
    # It is safe to reuse while its category has not itself been rejected for
    # this exact supplier product.
    remembered = _taxonomy_category_memory().recommend(
        marketplace_id,
        taxonomy_query or source.title,
        source_title=source.title,
    )
    if remembered is not None and remembered.category_id in rejected_category_ids:
        remembered = None
    if remembered is not None:
        try:
            candidate = _taxonomy().confirm_category_leaf(marketplace_id, remembered.category_id)
        except (EbayApiError, EbayConfigurationError, ListingContractError, ValueError):
            # A stale recommendation must never prevent the normal category flow.
            remembered = None
        else:
            # The accepted leaf is sufficient for the first prompt. If it is not
            # a fit, GPT requests one refined query and normal search resumes.
            return (
                CategoryResolutionRequest(marketplace_id, source, (candidate,)),
                candidate,
                remembered,
                None,
            )

    discovery_service = _browse_category_discovery()
    discovery = None
    if discovery_service is not None:
        try:
            discovery = discovery_service.discover(marketplace_id, source)
        except (EbayApiError, EbayConfigurationError, ListingContractError, ValueError) as exc:
            # Browse is evidence enrichment, never a hard dependency.
            current_app.logger.warning(
                "eBay Browse category discovery failed marketplace=%s source=%s:%s error=%s",
                marketplace_id,
                source.source_type,
                source.source_id,
                str(exc)[:500],
            )
            discovery = None
    if discovery is not None:
        candidates = []
        for item in discovery.categories[:10]:
            if item.category_id in rejected_category_ids:
                continue
            try:
                candidate = _taxonomy().confirm_category_leaf(marketplace_id, item.category_id)
            except (EbayApiError, EbayConfigurationError, ListingContractError, ValueError):
                continue
            if candidate.category_id not in {existing.category_id for existing in candidates}:
                candidates.append(candidate)
        if candidates:
            return (
                CategoryResolutionRequest(marketplace_id, source, tuple(candidates)),
                None,
                None,
                discovery,
            )

    return (
        _category_request(
            product_draft_id,
            marketplace_id,
            taxonomy_query,
            taxonomy_query_history,
        ),
        None,
        None,
        None,
    )


def _apply_server_category_policy(raw_category: dict, category_request: CategoryResolutionRequest) -> dict:
    """Finalize server-owned category policies before refinement handling."""

    if not is_heater_product(category_request.source):
        return raw_category
    return asdict(
        enforce_heater_category_resolution(
            category_request.source,
            parse_category_resolution(raw_category),
        )
    )


def _product_draft_is_heater(product_draft_id: int) -> bool:
    stored = get_product_source(product_draft_id, database=_database())
    return bool(stored is not None and is_heater_product(canonical_product_from_stored(stored)))


def _category_request_for_continuation(
    product_draft_id: int,
    marketplace_id: str,
    taxonomy_query: str | None,
    taxonomy_query_history: tuple[str, ...],
) -> tuple[CategoryResolutionRequest, BrowseCategoryDiscovery | None]:
    """Rebuild the candidate set that produced the accepted category.

    Browse evidence is useful on the first category cycle. Once GPT requested a
    refined Taxonomy query, however, returning to the initial Browse candidates
    would reject a valid refined category during FIELDS or DRAFT validation.
    """

    if taxonomy_query_history:
        return (
            _category_request(
                product_draft_id,
                marketplace_id,
                taxonomy_query,
                taxonomy_query_history,
            ),
            None,
        )
    category_request, _, _, browse_discovery = _category_request_with_memory(
        product_draft_id,
        marketplace_id,
        taxonomy_query,
        taxonomy_query_history,
    )
    return category_request, browse_discovery


def _remember_category_acceptance(
    category_request: CategoryResolutionRequest,
    selected_category_id: str,
    taxonomy_query: str | None,
) -> None:
    source = category_request.source
    winning_query = taxonomy_query or source.title
    # A category selected only after this exact query had already been rejected
    # is not reliable enough to teach other products. It can still complete the
    # current workflow, but only a live-listing backfill or a clean selection
    # promotes it into positive memory.
    if _taxonomy_rejection_memory().get_rejection(category_request.marketplace_id, winning_query) is not None:
        return
    _taxonomy_category_memory().remember(
        category_request.marketplace_id,
        selected_category_id,
        winning_query,
        source_type=source.source_type,
        source_id=source.source_id,
        source_title=source.title,
    )


def _current_regeneration_category(regenerable) -> CategoryCandidate:
    name = str(regenerable.category_name or "").strip()
    label = name or f"Current eBay category {regenerable.category_id}"
    return CategoryCandidate(
        str(regenerable.category_id),
        label,
        (label,),
        True,
    )


def _render_category_prompt(
    category_request,
    pinned_category=None,
    *,
    current_query: str | None = None,
    remembered_category: RememberedCategory | None = None,
    browse_discovery: BrowseCategoryDiscovery | None = None,
) -> str:
    prompt = render_chat_prompt(category_prompt_contract(category_request))
    rejected_queries = _taxonomy_rejection_memory().list_source_queries(
        category_request.marketplace_id,
        source_type=category_request.source.source_type,
        source_id=category_request.source.source_id,
    )
    if rejected_queries:
        normalized_current = normalize_taxonomy_query(current_query or category_request.source.title)
        current_rejected = normalized_current in rejected_queries
        prompt = (
            "PERSISTED TAXONOMY MEMORY. The queries below already returned eBay "
            "candidates that were rejected for this exact supplier product. Never "
            "return any of these refined_query values again. "
            + (
                "The candidates in this prompt come from an already rejected query; "
                "use one candidate ID only as the required temporary placeholder and "
                "immediately return a different refined_query.\n"
                if current_rejected
                else "\n"
            )
            + f"REJECTED QUERIES: {json.dumps(list(rejected_queries), ensure_ascii=False)}\n\n"
            + prompt
        )
    if pinned_category is not None:
        return (
            "REGENERATION CONTEXT. The first candidate is the category currently used "
            "by the live eBay listing. Keep it with refined_query=null when it is "
            "compatible with the supplier product. Request refinement only when that "
            "current category is genuinely wrong.\n"
            f"CURRENT LIVE CATEGORY: {pinned_category.category_id} - "
            f"{pinned_category.name}\n\n{prompt}"
        )
    if remembered_category is not None:
        return (
            "ACCEPTED CATEGORY MEMORY. The first candidate is an eBay leaf category "
            "previously accepted for this product family on this marketplace and "
            "taxonomy version. Keep it with refined_query=null when compatible; "
            "request refinement only when this product is genuinely different.\n"
            f"REMEMBERED CATEGORY: {remembered_category.category_id}\n"
            f"WINNING QUERY: {remembered_category.winning_query}\n"
            f"ACCEPTED SOURCES: {remembered_category.distinct_source_count}\n\n{prompt}"
        )
    if browse_discovery is not None:
        return (
            "EBAY MARKET EVIDENCE. The candidate categories below come from active "
            "comparable listings returned by the eBay Browse API for this exact "
            "marketplace. Prefer a candidate when it accurately describes the "
            "supplier product. Request refined_query only if all are semantically "
            "wrong.\n"
            f"EBAY SEARCH KIND: {browse_discovery.query_kind}\n"
            f"EBAY SEARCH: {browse_discovery.query}\n"
            f"MATCHING EBAY ITEMS: {browse_discovery.result_count}\n\n{prompt}"
        )
    return prompt


def _category_refinement_response(
    raw_category: object,
    product_draft_id: int,
    marketplace_id: str,
    taxonomy_query: str | None = None,
    taxonomy_query_history: tuple[str, ...] = (),
    pinned_category: CategoryCandidate | None = None,
    category_request: CategoryResolutionRequest | None = None,
    category_response_count: int = 0,
    candidate_history: tuple[CategoryCandidate, ...] = (),
    closest_fallback: bool = False,
):
    if not isinstance(raw_category, dict):
        return None
    memory = _taxonomy_rejection_memory()
    refined_query = raw_category.get("refined_query")
    explicit_refinement = refined_query is not None
    original = category_request
    if refined_query is None:
        original = original or _category_request(
            product_draft_id,
            marketplace_id,
            taxonomy_query,
            taxonomy_query_history,
            pinned_category,
        )
        original = _with_candidate_history(original, candidate_history)
        current_query = (taxonomy_query or original.source.title).strip()
        selected = raw_category.get("selected_category_id")
        candidate_ids = {candidate.category_id for candidate in original.candidates}
        if isinstance(selected, str) and selected.strip() in candidate_ids:
            if not closest_fallback and memory.get_rejection(marketplace_id, current_query) is None:
                memory.record_acceptance(marketplace_id, current_query)
            return None
        # Recover automatically when the model refuses to copy a candidate ID.
        # The same recovery handles an invented/non-candidate ID. Its evidence
        # is usually a better Taxonomy query than another JSON correction.
        evidence = raw_category.get("evidence")
        if isinstance(evidence, str) and len(evidence.strip()) >= 2:
            refined_query = evidence.strip()[:120]
        else:
            refined_query = original.source.title.strip()[:120]
    if not isinstance(refined_query, str) or not refined_query.strip():
        raise ListingContractError("refined_query must be null or a non-empty string")
    refined_query = refined_query.strip()
    if len(refined_query) > 120:
        raise ListingContractError("refined_query accepts at most 120 characters")
    attempted_queries = tuple(
        dict.fromkeys(
            normalize_taxonomy_query(query)
            for query in (*taxonomy_query_history, taxonomy_query or "")
            if str(query or "").strip()
        )
    )
    normalized_refined_query = normalize_taxonomy_query(refined_query)
    repeated_query = normalized_refined_query in attempted_queries
    if (
        not repeated_query
        and len(taxonomy_query_history) >= MAX_CATEGORY_REFINEMENTS
        and category_response_count < FINAL_CATEGORY_DECISION_AFTER
    ):
        return _error(
            "eBay category refinement limit reached; select a candidate manually",
            422,
            {
                "code": "category_refinement_exhausted",
                "correctionKind": "category",
                "attemptedQueries": list(attempted_queries),
                "retryable": False,
            },
        )
    original = original or _category_request(
        product_draft_id,
        marketplace_id,
        taxonomy_query,
        taxonomy_query_history,
        pinned_category,
    )
    original = _with_candidate_history(original, candidate_history)
    current_query = (taxonomy_query or original.source.title).strip()
    if explicit_refinement:
        memory.record_rejection(
            marketplace_id,
            current_query,
            tuple(candidate.category_id for candidate in original.candidates),
            source_type=original.source.source_type,
            source_id=original.source.source_id,
            product_draft_id=product_draft_id,
        )
    if category_response_count >= FINAL_CATEGORY_DECISION_AFTER:
        final_request = _with_candidate_history(original, candidate_history)
        prompt = (
            "FINAL CATEGORY DECISION. Five category responses have already explored "
            "the eBay taxonomy. The exploration is finished: do not request another "
            "taxonomy search. Select the closest semantically relevant leaf from the "
            "deduplicated candidates below, even when none is perfect. Set refined_query "
            "to null. Prefer the candidate whose meaning and path best match the actual "
            "product family. Return strict RFC 8259 JSON only. Keep reason concise and "
            "avoid nonessential quotes, backslashes, line breaks, control characters, "
            "or decorative symbols inside strings. Evidence must remain a short verbatim "
            "source excerpt and any required JSON-sensitive character must be escaped.\n\n"
            + render_chat_prompt(category_prompt_contract(final_request))
        )
        return _error(
            "eBay taxonomy exploration complete; select the closest category",
            422,
            {
                "code": "category_final_selection_required",
                "correctionKind": "category",
                "correctionPrompt": prompt,
                "replaceOriginalPrompt": True,
                "categoryDecisionMode": "closest_fallback",
                "categoryCandidates": _candidate_payload(final_request.candidates),
                "attemptedQueries": list(attempted_queries),
            },
        )
    historical_rejection = memory.get_rejection(marketplace_id, refined_query)
    if historical_rejection is not None:
        candidate_ids = tuple(candidate.category_id for candidate in original.candidates)
        selected = str(raw_category.get("selected_category_id") or "").strip()
        placeholder_id = selected if selected in candidate_ids else candidate_ids[0]
        rejected_queries = memory.list_source_queries(
            marketplace_id,
            source_type=original.source.source_type,
            source_id=original.source.source_id,
        )
        prompt = (
            "CATEGORY QUERY ALREADY TRIED. TAXONOMY QUERY ALREADY REJECTED. "
            "Do not search, evaluate, or return "
            f"the refined_query {json.dumps(refined_query, ensure_ascii=False)} again. "
            "For this eBay marketplace and category-tree version it already returned "
            "the same unsuitable candidates. Return one corrected CATEGORY JSON now. "
            f"Keep selected_category_id={json.dumps(placeholder_id)} only as the "
            "required temporary placeholder, preserve a short verbatim evidence "
            "excerpt from the supplied source, and set refined_query to a DIFFERENT "
            "short 1-4 word product-family noun in the marketplace language. Do not "
            "repeat any rejected term below.\n\n"
            f"REJECTED FOR THIS PRODUCT: {json.dumps(list(rejected_queries), ensure_ascii=False)}\n"
            f"CURRENT REJECTED QUERY: {json.dumps(refined_query, ensure_ascii=False)}\n"
            "STRICT OUTPUT: Return exactly one RFC 8259 JSON object on one line with "
            "keys selected_category_id, reason, evidence, refined_query. No Markdown "
            "and no commentary."
        )
        current_app.logger.info(
            "eBay taxonomy refinement bypassed persisted rejection "
            "product_draft_id=%s marketplace_id=%s query=%s rejection_count=%s",
            product_draft_id,
            marketplace_id,
            historical_rejection.normalized_query,
            historical_rejection.rejection_count,
        )
        return _error(
            "eBay taxonomy query was already rejected; request another product-family term",
            422,
            {
                "code": "category_refinement_required",
                "correctionKind": "category",
                "correctionPrompt": prompt,
                "replaceOriginalPrompt": True,
                "refinedQuery": (taxonomy_query if repeated_query and taxonomy_query else refined_query),
                "candidateCount": 0,
                "repeatedQuery": True,
                "historicallyRejectedQuery": True,
                "attemptedQueries": list(dict.fromkeys((*attempted_queries, normalized_refined_query))),
            },
        )
    effective_query = taxonomy_query if repeated_query and taxonomy_query else refined_query
    category_request = _category_request(
        product_draft_id,
        marketplace_id,
        effective_query,
        taxonomy_query_history,
        pinned_category,
    )
    prompt_request = _prefer_unseen_candidates(category_request, candidate_history)
    prompt = _render_category_prompt(
        prompt_request,
        pinned_category,
        current_query=effective_query,
    )
    if repeated_query:
        prompt = (
            "CATEGORY QUERY ALREADY TRIED. Do not return the same refined_query again. "
            "Select the best category from the expanded candidates below, or return a "
            "different short 1-4 word refined_query using the exact product noun.\n\n"
            f"ALREADY TRIED: {json.dumps(list(attempted_queries), ensure_ascii=False)}\n\n"
            f"{prompt}"
        )
    return _error(
        "eBay category candidates were refined from the model's taxonomy query",
        422,
        {
            "code": "category_refinement_required",
            "correctionKind": "category",
            "correctionPrompt": prompt,
            "replaceOriginalPrompt": True,
            "refinedQuery": effective_query,
            "candidateCount": len(prompt_request.candidates),
            "categoryCandidates": _candidate_payload(prompt_request.candidates),
            "repeatedQuery": repeated_query,
            "attemptedQueries": list(attempted_queries),
        },
    )


@assisted_chat_api.route("/api/ebay/listing-assistant/<step>", methods=["OPTIONS"])
def assisted_chat_preflight(step):
    del step
    return _cors(current_app.response_class(status=204))


@assisted_chat_api.route(
    "/api/ebay/listing-assistant/category-prompt",
    methods=["POST"],
    provide_automatic_options=False,
)
def category_prompt():
    try:
        payload, shop_id, product_draft_id, marketplace_id, taxonomy_query = _authenticated_request_payload()
        query_history = _taxonomy_query_history(payload)
        pinned_category = None
        remembered_category = None
        browse_discovery = None
        regenerate_ebay_id = str(payload.get("regenerateEbayId") or "").strip()
        if regenerate_ebay_id:
            regenerable = resolve_listing_for_regeneration(shop_id, regenerate_ebay_id, database=_database())
            marketplace_id = regenerable.marketplace_id
            pinned_category = _current_regeneration_category(regenerable)
        if pinned_category is not None:
            category_request = _category_request(
                product_draft_id,
                marketplace_id,
                taxonomy_query,
                query_history,
                pinned_category,
            )
            if is_heater_product(category_request.source):
                pinned_category = None
        else:
            (
                category_request,
                _,
                remembered_category,
                browse_discovery,
            ) = _category_request_with_memory(product_draft_id, marketplace_id, taxonomy_query, query_history)
        prompt = _render_category_prompt(
            category_request,
            pinned_category,
            current_query=taxonomy_query or category_request.source.title,
            remembered_category=remembered_category,
            browse_discovery=browse_discovery,
        )
        return _cors(
            jsonify(
                {
                    "ok": True,
                    "stage": "CATEGORY",
                    "prompt": prompt,
                    "chatUrl": CHATGPT_TEMPORARY_URL,
                    "candidateCount": len(category_request.candidates),
                    "categoryCandidates": _candidate_payload(category_request.candidates),
                    "pinnedCurrentCategoryId": (pinned_category.category_id if pinned_category else None),
                    "rememberedCategoryId": (remembered_category.category_id if remembered_category else None),
                    "browseCategoryQuery": (browse_discovery.query if browse_discovery else None),
                    "browseCategoryIds": (
                        [item.category_id for item in browse_discovery.categories] if browse_discovery else []
                    ),
                    "categoryCandidateSource": (
                        "live_listing"
                        if pinned_category
                        else (
                            "accepted_memory"
                            if remembered_category
                            else "ebay_browse" if browse_discovery else "ebay_taxonomy"
                        )
                    ),
                    "nextStep": "CATEGORY_RESPONSE",
                }
            )
        )
    except PermissionError as exc:
        return _error(str(exc), 401)
    except (ListingContractError, ListingValidationError, ValueError) as exc:
        return _error(str(exc), 422)
    except (EbayApiError, EbayConfigurationError) as exc:
        return _error(str(exc), 502)


@assisted_chat_api.route(
    "/api/ebay/listing-assistant/listing-prompt",
    methods=["POST"],
    provide_automatic_options=False,
)
def listing_prompt():
    payload = {}
    try:
        payload, _, product_draft_id, marketplace_id, taxonomy_query = _authenticated_request_payload()
        query_history = _taxonomy_query_history(payload)
        response_count = _category_response_count(payload)
        candidate_history = _category_candidate_history(payload)
        closest_fallback = _closest_fallback_enabled(payload, response_count)
        regenerate_ebay_id = str(payload.get("regenerateEbayId") or "").strip()
        if regenerate_ebay_id:
            regenerable = resolve_listing_for_regeneration(payload["shopId"], regenerate_ebay_id, database=_database())
            raw_category = payload.get("categoryResponse")
            if not isinstance(raw_category, dict):
                raise ListingContractError("categoryResponse must be a JSON object")
            pinned_category = _current_regeneration_category(regenerable)
            category_request = _category_request(
                product_draft_id,
                regenerable.marketplace_id,
                taxonomy_query,
                query_history,
                pinned_category,
            )
            category_request = _with_candidate_history(category_request, candidate_history)
            if is_heater_product(category_request.source):
                pinned_category = None
            raw_category = _apply_server_category_policy(raw_category, category_request)
            raw_category = _normalize_closest_fallback(raw_category, closest_fallback)
            refinement = _category_refinement_response(
                raw_category,
                product_draft_id,
                regenerable.marketplace_id,
                taxonomy_query,
                query_history,
                pinned_category,
                category_request,
                response_count,
                candidate_history,
                closest_fallback,
            )
            if refinement is not None:
                return refinement
            category = parse_category_resolution(raw_category)
            validate_category_resolution(category_request, category)
            if not closest_fallback:
                _remember_category_acceptance(
                    category_request,
                    category.selected_category_id,
                    taxonomy_query,
                )
            listing_request = build_regeneration_listing_request(
                product_draft_id,
                regenerable,
                _taxonomy(),
                selected_category_id=category.selected_category_id,
                description_template=coerce_description_template(payload.get("descriptionTemplate")),
                database=_database(),
            )
            contract = listing_fields_prompt_contract(listing_request)
            prompt = render_chat_prompt(contract)
            return _cors(
                jsonify(
                    {
                        "ok": True,
                        "stage": "FIELDS",
                        "purpose": "regenerate",
                        "regenerateEbayId": regenerable.ebay_id,
                        "selectedCategoryId": category.selected_category_id,
                        "categoryResponse": raw_category,
                        "prompt": prompt,
                        "primaryImageUrl": primary_listing_image_url(contract.input_payload) or None,
                        "chatUrl": CHATGPT_TEMPORARY_URL,
                        "aspectCount": len(listing_request.aspects),
                        "requiredAspects": [
                            {"name": aspect.name, "mode": aspect.mode, "allowedValues": list(aspect.allowed_values)}
                            for aspect in listing_request.aspects
                            if aspect.required
                        ],
                        "nextStep": "LISTING_RESPONSE",
                    }
                )
            )
        raw_category = payload.get("categoryResponse")
        if not isinstance(raw_category, dict):
            raise ListingContractError("categoryResponse must be a JSON object")
        raw_category = _normalize_closest_fallback(raw_category, closest_fallback)
        category_request = None
        browse_discovery = None
        # A refinement response is bounded before doing another Taxonomy lookup.
        # Build the memory-enriched request only when GPT actually selected a
        # category from the current candidate set.
        if raw_category.get("refined_query") is None or _product_draft_is_heater(product_draft_id):
            category_request, browse_discovery = _category_request_for_continuation(
                product_draft_id,
                marketplace_id,
                taxonomy_query,
                query_history,
            )
        if category_request is not None:
            category_request = _with_candidate_history(category_request, candidate_history)
            raw_category = _apply_server_category_policy(raw_category, category_request)
            raw_category = _normalize_closest_fallback(raw_category, closest_fallback)
        refinement = _category_refinement_response(
            raw_category,
            product_draft_id,
            marketplace_id,
            taxonomy_query,
            query_history,
            category_request=category_request,
            category_response_count=response_count,
            candidate_history=candidate_history,
            closest_fallback=closest_fallback,
        )
        if refinement is not None:
            return refinement
        if category_request is None:
            category_request, browse_discovery = _category_request_for_continuation(
                product_draft_id,
                marketplace_id,
                taxonomy_query,
                query_history,
            )
            category_request = _with_candidate_history(category_request, candidate_history)
            raw_category = _normalize_closest_fallback(raw_category, closest_fallback)
        category = parse_category_resolution(raw_category)
        validate_category_resolution(category_request, category)
        if not closest_fallback:
            _remember_category_acceptance(
                category_request,
                category.selected_category_id,
                taxonomy_query or (browse_discovery.query if browse_discovery else None),
            )
        listing_request = build_persisted_listing_request(
            category_request,
            category,
            _taxonomy(),
            description_template=coerce_description_template(payload.get("descriptionTemplate")),
        )
        contract = listing_fields_prompt_contract(listing_request)
        prompt = render_chat_prompt(contract)
        return _cors(
            jsonify(
                {
                    "ok": True,
                    "stage": "FIELDS",
                    "selectedCategoryId": category.selected_category_id,
                    "prompt": prompt,
                    "primaryImageUrl": primary_listing_image_url(contract.input_payload) or None,
                    "chatUrl": CHATGPT_TEMPORARY_URL,
                    "aspectCount": len(listing_request.aspects),
                    "requiredAspects": [
                        {"name": aspect.name, "mode": aspect.mode, "allowedValues": list(aspect.allowed_values)}
                        for aspect in listing_request.aspects
                        if aspect.required
                    ],
                    "nextStep": "LISTING_RESPONSE",
                }
            )
        )
    except PermissionError as exc:
        return _error(str(exc), 401)
    except ListingValidationError as exc:
        return _validation_error_response(exc, payload.get("categoryResponse"), kind="category")
    except ListingContractError as exc:
        return _contract_error_response(exc, payload.get("categoryResponse"), "category")
    except ValueError as exc:
        return _error(str(exc), 422)
    except (EbayApiError, EbayConfigurationError) as exc:
        return _error(str(exc), 502)


def _title_only_regeneration(payload: dict) -> bool:
    options = payload.get("regenerationOptions")
    return bool(
        isinstance(options, dict)
        and options.get("optimizeTitle") is True
        and options.get("reevaluateCategory") is not True
        and options.get("regenerateDescription") is not True
    )


def _title_only_contract_error(exc: ListingContractError, previous_json: object):
    previous = previous_json if isinstance(previous_json, dict) else {}
    prompt = (
        "The title-only JSON was rejected. Fix it without changing the product facts.\n"
        f"Issue: {exc}\n"
        f"Previous JSON: {json.dumps(previous, ensure_ascii=False)}\n"
        'Return exactly one RFC 8259 JSON object on one line: {"title":"..."}. '
        "The title must be non-empty and contain at most 80 characters."
    )
    return _error(
        str(exc),
        422,
        {
            "issues": [{"code": "contract_error", "field": "title", "message": str(exc)}],
            "correctionKind": "listing",
            "correctionPrompt": prompt,
        },
    )


def _accept_title_only_extension_draft(draft_id: int, shop_id: int):
    """Accept the minimal title contract without parsing full listing content."""

    stored = get_listing_draft(draft_id, database=_database())
    if stored is None or stored.shop_id != shop_id:
        raise PermissionError("listing draft does not belong to this shop")
    if stored.status == "VALIDATED_DRAFT":
        return stored
    if stored.status not in {"NEEDS_REVIEW", "NEEDS_REVALIDATION"}:
        raise ListingContractError(
            f"listing draft {draft_id} cannot be submitted from status {stored.status}"
        )
    if not stored.target_ebay_id:
        raise ListingContractError("title-only validation requires a target eBay listing")
    snapshot = copy.deepcopy(stored.current_snapshot)
    proposal = snapshot.get("proposal") if isinstance(snapshot.get("proposal"), dict) else {}
    title = str(proposal.get("title") or "").strip()
    if not title or len(title) > 80:
        raise ListingContractError("title must contain between 1 and 80 characters")
    feedback = DraftReviewFeedback(
        decision="ACCEPT",
        reviewer=f"extension-shop-{shop_id}",
        comment="Title-only regeneration; current category, aspects, description and media preserved",
        resulting_status="VALIDATED_DRAFT",
        proposed_snapshot=snapshot,
        final_snapshot=snapshot,
        changes=(),
    )
    record_draft_review(draft_id, feedback, database=_database())
    accepted = get_listing_draft(draft_id, database=_database())
    if accepted is None or accepted.status != "VALIDATED_DRAFT":
        raise ListingContractError("unable to validate the title-only draft")
    return accepted


@assisted_chat_api.route(
    "/api/ebay/listing-assistant/title-prompt",
    methods=["POST"],
    provide_automatic_options=False,
)
def title_prompt():
    """Return the lightweight title contract without Taxonomy or aspect work."""

    try:
        payload, shop_id, product_draft_id, _, _ = _authenticated_request_payload()
        regenerate_ebay_id = str(payload.get("regenerateEbayId") or "").strip()
        if not regenerate_ebay_id or not _title_only_regeneration(payload):
            raise ListingContractError("title-prompt is reserved for title-only regeneration")
        regenerable = resolve_listing_for_regeneration(
            shop_id,
            regenerate_ebay_id,
            database=_database(),
        )
        stored = get_product_source(product_draft_id, database=_database())
        if stored is None:
            raise ListingContractError(f"product draft does not exist: {product_draft_id}")
        source = canonical_product_from_stored(stored)
        language = {
            "EBAY_DE": "German",
            "EBAY_FR": "French",
            "EBAY_GB": "English (UK)",
            "EBAY_US": "English (US)",
        }.get(regenerable.marketplace_id, "the marketplace language")
        facts = json.dumps(source.facts, ensure_ascii=False, separators=(",", ":"))
        prompt = (
            "Improve one eBay listing title. Return no category, aspects, description, images, or commentary.\n"
            f"Marketplace language: {language}. Maximum length: 80 characters. Aim for 70-80 characters "
            "only when the factual product data supports it.\n"
            "Use a specific product type, brand, important capacity/dimensions/material and the strongest "
            "factual buyer keywords. Avoid generic filler, repetition, invented claims, promotional wording, "
            "ALL CAPS and special decorative characters.\n"
            f"Current eBay title: {regenerable.current.get('title') or regenerable.listing_title}\n"
            f"Supplier title: {source.title}\n"
            f"Supplier description: {source.description[:2000]}\n"
            f"Supplier facts: {facts[:5000]}\n"
            'STRICT OUTPUT: exactly one RFC 8259 JSON object on one line: {"title":"..."}'
        )
        return _cors(
            jsonify(
                {
                    "ok": True,
                    "stage": "TITLE",
                    "purpose": "regenerate",
                    "regenerateEbayId": regenerable.ebay_id,
                    "prompt": prompt,
                    "chatUrl": CHATGPT_TEMPORARY_URL,
                    "requiredAspects": [],
                    "primaryImageUrl": None,
                    "nextStep": "TITLE_RESPONSE",
                }
            )
        )
    except PermissionError as exc:
        return _error(str(exc), 401)
    except ListingContractError as exc:
        return _contract_error_response(exc, None, "fields")
    except (EbayApiError, EbayConfigurationError) as exc:
        return _error(str(exc), 502)


@assisted_chat_api.route(
    "/api/ebay/listing-assistant/complete",
    methods=["POST"],
    provide_automatic_options=False,
)
def complete_assisted_chat():
    product_draft_id = None
    category_response = None
    listing_response = None
    regenerate_ebay_id = ""
    try:
        payload, shop_id, product_draft_id, marketplace_id, taxonomy_query = _authenticated_request_payload()
        query_history = _taxonomy_query_history(payload)
        response_count = _category_response_count(payload)
        candidate_history = _category_candidate_history(payload)
        closest_fallback = _closest_fallback_enabled(payload, response_count)
        category_response = payload.get("categoryResponse")
        listing_response = payload.get("listingResponse")
        regenerate_ebay_id = str(payload.get("regenerateEbayId") or "").strip()
        if regenerate_ebay_id:
            if not isinstance(category_response, dict) or not isinstance(listing_response, dict):
                raise ListingContractError("categoryResponse and listingResponse must be JSON objects")
            regenerable = resolve_listing_for_regeneration(shop_id, regenerate_ebay_id, database=_database())
            if _title_only_regeneration(payload):
                stored = prepare_title_only_regenerated_listing_draft(
                    product_draft_id,
                    shop_id,
                    regenerable,
                    listing_response,
                    database=_database(),
                )
            else:
                pinned_category = _current_regeneration_category(regenerable)
                regeneration_category_request = _category_request(
                    product_draft_id,
                    regenerable.marketplace_id,
                    taxonomy_query,
                    query_history,
                    pinned_category,
                )
                regeneration_category_request = _with_candidate_history(
                    regeneration_category_request,
                    candidate_history,
                )
                if is_heater_product(regeneration_category_request.source):
                    pinned_category = None
                category_response = _apply_server_category_policy(
                    category_response,
                    regeneration_category_request,
                )
                category_response = _normalize_closest_fallback(category_response, closest_fallback)
                refinement = _category_refinement_response(
                    category_response,
                    product_draft_id,
                    regenerable.marketplace_id,
                    taxonomy_query,
                    query_history,
                    pinned_category,
                    regeneration_category_request,
                    response_count,
                    candidate_history,
                    closest_fallback,
                )
                if refinement is not None:
                    return refinement
                stored = prepare_regenerated_listing_draft(
                    product_draft_id,
                    shop_id,
                    regenerable,
                    ManualChatListingLlmProvider(
                        category_response,
                        listing_response,
                    ),
                    _taxonomy(),
                    category_request=regeneration_category_request,
                    taxonomy_query=taxonomy_query,
                    description_template=coerce_description_template(payload.get("descriptionTemplate")),
                    database=_database(),
                )
        else:
            if not isinstance(category_response, dict) or not isinstance(listing_response, dict):
                raise ListingContractError("categoryResponse and listingResponse must be JSON objects")
            category_request, _ = _category_request_for_continuation(
                product_draft_id,
                marketplace_id,
                taxonomy_query,
                query_history,
            )
            category_request = _with_candidate_history(category_request, candidate_history)
            category_response = _apply_server_category_policy(category_response, category_request)
            category_response = _normalize_closest_fallback(category_response, closest_fallback)
            refinement = _category_refinement_response(
                category_response,
                product_draft_id,
                marketplace_id,
                taxonomy_query,
                query_history,
                category_request=category_request,
                category_response_count=response_count,
                candidate_history=candidate_history,
                closest_fallback=closest_fallback,
            )
            if refinement is not None:
                return refinement
            stored = prepare_persisted_listing_draft(
                product_draft_id,
                shop_id,
                marketplace_id,
                ManualChatListingLlmProvider(category_response, listing_response),
                _taxonomy(),
                category_request=category_request,
                taxonomy_query=taxonomy_query,
                reuse_validated_category=False,
                description_template=coerce_description_template(payload.get("descriptionTemplate")),
                database=_database(),
            )
        advertising_rate = shop_advertising_rate(shop_id, stored.marketplace_id, database=_database())
        return (
            _cors(
                jsonify(
                    {
                        "ok": True,
                        "stage": "DRAFT",
                        "completedAspects": stored.current_snapshot.get("proposal", {}).get("aspects", []),
                        "productDraftId": product_draft_id,
                        "draftId": stored.draft_id,
                        "shopId": stored.shop_id,
                        "marketplaceId": stored.marketplace_id,
                        "status": stored.status,
                        "purpose": "regenerate" if stored.target_ebay_id else "create",
                        "regenerateEbayId": stored.target_ebay_id,
                        "advertisingRate": (format(advertising_rate, "f") if advertising_rate is not None else None),
                        "nextStep": "HUMAN_REVIEW",
                    }
                )
            ),
            201,
        )
    except PermissionError as exc:
        return _error(str(exc), 401)
    except ListingValidationError as exc:
        kind = _validation_error_kind(exc)
        rejected_response = category_response if kind == "category" else listing_response
        _audit_rejected_response(product_draft_id, rejected_response, exc, kind=kind)
        current_app.logger.warning(
            "eBay listing assistant rejected product_draft_id=%s regenerate_ebay_id=%s " "kind=%s issue_codes=%s",
            product_draft_id,
            regenerate_ebay_id or "-",
            kind,
            ",".join(issue.code for issue in exc.issues),
        )
        return _validation_error_response(exc, rejected_response, kind=kind)
    except ListingContractError as exc:
        if regenerate_ebay_id and _title_only_regeneration(payload):
            return _title_only_contract_error(exc, listing_response)
        _audit_rejected_response(product_draft_id, listing_response, exc, kind="fields")
        return _contract_error_response(exc, listing_response, "fields")
    except ValueError as exc:
        return _error(str(exc), 422)
    except (EbayApiError, EbayConfigurationError) as exc:
        return _error(str(exc), 502)


def _validation_error_kind(exc: ListingValidationError) -> str:
    """Route category validation failures back to the category conversation."""

    return (
        "category"
        if any(
            issue.code.startswith("category_") or issue.field in {"selected_category_id", "refined_query"}
            for issue in exc.issues
        )
        else "fields"
    )


def _audit_rejected_response(product_draft_id, response, exc, *, kind: str) -> None:
    """Keep rejected structured responses so browser retries remain diagnosable."""

    if not isinstance(product_draft_id, int) or not isinstance(response, dict):
        return
    issues = (
        [{"code": issue.code, "field": issue.field, "message": issue.message} for issue in exc.issues]
        if isinstance(exc, ListingValidationError)
        else [{"code": "contract_error", "field": "", "message": str(exc)}]
    )
    audited = {
        **response,
        "_validation_issues": issues,
    }
    request_hash = hashlib.sha256(json.dumps(response, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
    try:
        record_llm_run(
            product_draft_id,
            None,
            ListingLlmCallMetadata(
                "CATEGORY" if kind == "category" else "FIELDS",
                "manual-chat",
                "browser",
                "mock",
            ),
            request_hash,
            audited,
            status="REJECTED",
            database=_database(),
        )
    except Exception:
        current_app.logger.exception("Unable to audit rejected eBay %s response", kind.upper())


def _validation_error_response(exc: ListingValidationError, previous_json, *, kind: str = "fields"):
    issues = [{"code": issue.code, "field": issue.field, "message": issue.message} for issue in exc.issues]
    previous = previous_json if isinstance(previous_json, dict) else {}
    prompt = (
        render_category_correction_prompt(previous, issues)
        if kind == "category"
        else render_fields_correction_prompt(previous, issues)
    )
    return _error(
        str(exc),
        422,
        {
            "issues": issues,
            "correctionKind": "category" if kind == "category" else "listing",
            "correctionPrompt": prompt,
        },
    )


def _contract_error_response(exc: ListingContractError, previous_json, expected: str):
    # These failures concern persisted server state, not the model's JSON.
    # Returning a correction prompt would make the extension send the same
    # FIELDS prompt repeatedly even though GPT cannot repair the lineage.
    if "draft lineage" in str(exc):
        return _error(str(exc), 409, {"code": "draft_lineage_conflict"})
    if not isinstance(previous_json, dict) or not previous_json:
        return _error(str(exc), 422)
    looks_category = (
        isinstance(previous_json.get("selected_category_id"), str)
        and str(previous_json.get("selected_category_id") or "").strip()
    )
    looks_fields = isinstance(previous_json.get("title"), str) and str(previous_json.get("title") or "").strip()
    wrong_schema = (expected == "fields" and looks_category and not looks_fields) or (
        expected == "category" and looks_fields and not looks_category
    )
    kind = "category" if expected == "category" else "listing"
    if wrong_schema:
        prompt = render_wrong_schema_correction_prompt(previous_json, expected=expected)
    else:
        issues = [{"code": "contract_error", "field": "", "message": str(exc)}]
        prompt = (
            render_category_correction_prompt(previous_json, issues)
            if expected == "category"
            else render_fields_correction_prompt(previous_json, issues)
        )
    return _error(
        str(exc),
        422,
        {
            "issues": [{"code": "contract_error", "field": "", "message": str(exc)}],
            "correctionKind": kind,
            "correctionPrompt": prompt,
        },
    )


def _validate_and_accept_extension_draft(
    draft_id: int,
    shop_id: int,
    operator_aspects: object | None = None,
    *,
    allow_mpn_fallback: bool = False,
):
    resolved = _resolve_extension_draft(draft_id, shop_id)
    options = {
        "operator_aspects": operator_aspects,
        "database": _database(),
    }
    try:
        return validate_and_accept_listing_draft(
            resolved.draft_id,
            shop_id,
            _taxonomy(),
            **options,
        )
    except MissingRequiredAspectsError as exc:
        # A supplier page legitimately has no manufacturer part number. GPT
        # must not invent one, and asking it the same question again cannot
        # resolve the field. Apply only eBay's localized unavailable value;
        # every other missing aspect remains an operator-visible blocker.
        if not allow_mpn_fallback or operator_aspects is not None or not exc.missing_aspects:
            raise
        if not all(
            isinstance(item, dict) and isinstance(item.get("name"), str) and is_mpn_aspect_name(item["name"])
            for item in exc.missing_aspects
        ):
            raise
        unavailable = PRODUCT_IDENTIFIER_UNAVAILABLE.get(resolved.marketplace_id)
        if not unavailable:
            raise
        return validate_and_accept_listing_draft(
            resolved.draft_id,
            shop_id,
            _taxonomy(),
            operator_aspects=[{"name": item["name"], "value": unavailable} for item in exc.missing_aspects],
            database=_database(),
        )


def _resolve_extension_draft(draft_id: int, shop_id: int):
    """Recover an exact newer draft when an old retry lost its one-to-one lineage."""

    requested = get_listing_draft(draft_id, database=_database())
    if requested is None or requested.shop_id != shop_id:
        raise PermissionError("listing draft does not belong to this shop")
    try:
        get_listing_draft_product_id(draft_id, database=_database())
        return requested
    except ListingContractError as exc:
        if "has no canonical product lineage" not in str(exc):
            raise
    with connect_database(_database()) as conn:
        audited = conn.execute(
            """
            SELECT d.id
            FROM ebayLlmRuns run
            JOIN ebayListingDraftSources link ON link.productDraftId = run.productDraftId
            JOIN ebayListingDrafts d ON d.id = link.listingDraftId
            WHERE run.listingDraftId = ? AND run.status = 'VALIDATED'
              AND d.shopId = ? AND d.marketplaceId = ? AND d.sourceId = ?
              AND COALESCE(d.targetEbayId, '') = COALESCE(?, '')
              AND d.status IN ('NEEDS_REVIEW', 'NEEDS_REVALIDATION', 'VALIDATED_DRAFT')
            ORDER BY d.id DESC
            LIMIT 1
            """,
            (
                draft_id,
                shop_id,
                requested.marketplace_id,
                requested.source_id,
                requested.target_ebay_id,
            ),
        ).fetchone()
        if audited:
            candidate = get_listing_draft(int(audited[0]), database=_database())
            if candidate is not None:
                return candidate
        rows = conn.execute(
            """
            SELECT d.id, d.currentSnapshotJson
            FROM ebayListingDrafts d
            JOIN ebayListingDraftSources link ON link.listingDraftId = d.id
            WHERE d.shopId = ? AND d.marketplaceId = ? AND d.sourceId = ?
              AND COALESCE(d.targetEbayId, '') = COALESCE(?, '')
              AND d.status IN ('NEEDS_REVIEW', 'NEEDS_REVALIDATION', 'VALIDATED_DRAFT')
            ORDER BY d.id DESC
            """,
            (
                shop_id,
                requested.marketplace_id,
                requested.source_id,
                requested.target_ebay_id,
            ),
        ).fetchall()
    for candidate_id, snapshot_json in rows:
        if json.loads(snapshot_json) == requested.current_snapshot:
            candidate = get_listing_draft(int(candidate_id), database=_database())
            if candidate is not None:
                return candidate
    raise ListingContractError(f"listing draft {draft_id} has no canonical product lineage")


def _submit_seller_item_draft(stored):
    require_listing_creation_enabled()
    shop_marketplace = get_connected_shop_marketplace(stored.shop_id, database=str(_database()))
    if stored.marketplace_id != shop_marketplace:
        raise ListingContractError(
            f"listing draft marketplace {stored.marketplace_id} does not match shop " f"marketplace {shop_marketplace}"
        )
    settings = get_shop_integration_settings(stored.shop_id, database=_database())
    if not settings.integration_validated:
        raise ListingContractError("shop eBay integration is not validated")
    connection = get_shop_connection(stored.shop_id, database=str(_database()))
    if connection is None:
        raise EbayConfigurationError(f"No connected eBay account for shop {stored.shop_id}")
    require_item_draft_scope(connection.scopes)
    product_draft_id = get_listing_draft_product_id(stored.draft_id, database=_database())
    source = get_product_source(product_draft_id, database=_database())
    pricing = get_shop_listing_pricing(stored.shop_id, database=_database())
    if source is None:
        raise ListingContractError("canonical product source is missing")
    if pricing is None:
        raise ListingContractError("shop pricing is missing; run RefreshProductsSheet")
    from projects.seller_workspace.services.ebay.listing.models import parse_prepared_listing_draft

    preparation = build_item_draft_preparation(
        stored,
        parse_prepared_listing_draft(stored.current_snapshot),
        source,
        pricing,
        database=_database(),
    )

    def token_provider(force_refresh: bool = False) -> str:
        return get_valid_access_token(
            stored.shop_id,
            force_refresh=force_refresh,
            database=str(_database()),
        )

    return submit_item_draft(
        stored.draft_id,
        connection.account_id,
        stored.marketplace_id,
        preparation,
        EbayItemDraftClient(token_provider),
        ItemDraftSubmissionRepository(_database()),
    )


@assisted_chat_api.route(
    "/api/ebay/listing-assistant/item-draft",
    methods=["POST"],
    provide_automatic_options=False,
)
def create_seller_item_draft():
    try:
        payload, shop_id, _, _, _ = _authenticated_request_payload()
        draft_id = payload.get("draftId")
        if isinstance(draft_id, bool) or not isinstance(draft_id, int) or draft_id <= 0:
            raise ListingContractError("draftId must be a positive integer")
        if payload.get("confirmImageRights") is not True:
            raise ListingContractError("confirmImageRights must be true")
        stored = _validate_and_accept_extension_draft(draft_id, shop_id)
        result = _submit_seller_item_draft(stored)
        return (
            _cors(
                jsonify(
                    {
                        "ok": True,
                        "stage": "EBAY_ITEM_DRAFT",
                        "draftId": stored.draft_id,
                        "status": result.submission.status,
                        "itemDraftId": result.submission.item_draft_id,
                        "sellFlowUrl": result.submission.sell_flow_url,
                        "created": result.created,
                        "reused": result.reused,
                        "published": False,
                        "nextStep": "SELLER_REVIEW_IN_EBAY",
                    }
                )
            ),
            201,
        )
    except PermissionError as exc:
        return _error(str(exc), 401)
    except MissingRequiredAspectsError as exc:
        return _error(str(exc), 409, exc.to_api_extra())
    except (ListingContractError, ListingValidationError, ValueError) as exc:
        return _error(str(exc), 422)
    except (EbayApiError, EbayConfigurationError) as exc:
        return _error(str(exc), 502)


def _draft_id(payload) -> int:
    draft_id = payload.get("draftId")
    if isinstance(draft_id, bool) or not isinstance(draft_id, int) or draft_id <= 0:
        raise ListingContractError("draftId must be a positive integer")
    return draft_id


@assisted_chat_api.route(
    "/api/ebay/listing-assistant/prepare-publication",
    methods=["POST"],
    provide_automatic_options=False,
)
def prepare_extension_publication():
    """Create an unpublished offer and estimate fees; never publishes a listing."""

    try:
        payload, shop_id, product_draft_id, _, _ = _authenticated_request_payload()
        draft_id = _draft_id(payload)
        if payload.get("confirmImageRights") is not True:
            raise ListingContractError("confirmImageRights must be true")
        publication_mode = normalize_publication_mode(payload.get("publicationMode", PUBLICATION_REVIEW))
        stored = (
            _accept_title_only_extension_draft(draft_id, shop_id)
            if _title_only_regeneration(payload)
            else _validate_and_accept_extension_draft(
                draft_id,
                shop_id,
                allow_mpn_fallback=True,
            )
        )
        preparation_kwargs = {
            "publication_mode": publication_mode,
            "database": _database(),
        }
        if "regenerationOptions" in payload:
            preparation_kwargs["regeneration_options"] = payload.get("regenerationOptions")
        result = prepare_assisted_publication(stored, **preparation_kwargs)
        return _cors(jsonify({"ok": True, **result, "draftId": stored.draft_id}))
    except PermissionError as exc:
        return _error(str(exc), 401)
    except MissingRequiredAspectsError as exc:
        return _error(str(exc), 409, exc.to_api_extra())
    except (ListingContractError, ListingValidationError, ValueError) as exc:
        return _error(str(exc), 422)
    except EbayInventoryRequestError as exc:
        message, status, extra = _inventory_publication_error(exc)
        return _error(message, status, extra)
    except (EbayApiError, EbayConfigurationError) as exc:
        return _error(str(exc), 502)


def _require_regeneration_human_confirmation(payload: dict, draft_id: int) -> None:
    """Enforce human review from persisted preparation, not browser state."""

    workflow = AssistedPublicationRepository(_database()).get(draft_id)
    fee_estimate = workflow.fee_estimate if workflow else None
    if not isinstance(fee_estimate, dict) or fee_estimate.get("source") != "listing_regeneration":
        return
    options = fee_estimate.get("regenerationOptions")
    if not isinstance(options, dict) or options.get("humanReview") is not True:
        return
    expected = f"CONFIRM-HUMAN-REGENERATION-{draft_id}"
    if payload.get("humanReviewConfirmation") != expected:
        raise ListingContractError(
            "explicit human confirmation is required for this listing regeneration"
        )


@assisted_chat_api.route(
    "/api/ebay/listing-assistant/correct-aspects",
    methods=["POST"],
    provide_automatic_options=False,
)
def correct_extension_aspects():
    """Apply operator-supplied required aspects, then the draft can be published."""

    try:
        payload, shop_id, _, _, _ = _authenticated_request_payload()
        draft_id = _draft_id(payload)
        stored = _validate_and_accept_extension_draft(
            draft_id,
            shop_id,
            operator_aspects=payload.get("aspects"),
        )
        return _cors(
            jsonify(
                {
                    "ok": True,
                    "draftId": stored.draft_id,
                    "status": stored.status,
                    "nextStep": "PREPARE_PUBLICATION",
                }
            )
        )
    except PermissionError as exc:
        return _error(str(exc), 401)
    except MissingRequiredAspectsError as exc:
        return _error(str(exc), 409, exc.to_api_extra())
    except (ListingContractError, ListingValidationError, ValueError) as exc:
        return _error(str(exc), 422)


@assisted_chat_api.route(
    "/api/ebay/listing-assistant/publication-status",
    methods=["POST"],
    provide_automatic_options=False,
)
def extension_publication_status():
    try:
        payload, shop_id, _, _, _ = _authenticated_request_payload()
        draft_id = _draft_id(payload)
        stored = get_listing_draft(draft_id, database=_database())
        if stored is None or stored.shop_id != shop_id:
            raise PermissionError("listing draft does not belong to this shop")
        workflow = AssistedPublicationRepository(_database()).get(draft_id)
        if workflow is None:
            raise ListingContractError("publication workflow has not started")
        return _cors(jsonify({"ok": True, **workflow_to_dict(workflow)}))
    except PermissionError as exc:
        return _error(str(exc), 401)
    except (ListingContractError, ValueError) as exc:
        return _error(str(exc), 422)


@assisted_chat_api.route(
    "/api/ebay/listing-assistant/confirm-publication",
    methods=["POST"],
    provide_automatic_options=False,
)
def confirm_extension_publication():
    """Publish with the persisted review/live mode after exact confirmation."""

    try:
        payload, shop_id, _, _, _ = _authenticated_request_payload()
        draft_id = _draft_id(payload)
        publication_mode = normalize_publication_mode(payload.get("publicationMode", PUBLICATION_REVIEW))
        expected = (
            f"PUBLISH-LIVE-{draft_id}"
            if publication_mode == PUBLICATION_IMMEDIATE
            else f"PUBLISH-OUT-OF-STOCK-{draft_id}"
        )
        if payload.get("confirmation") != expected or payload.get("confirmEstimatedFees") is not True:
            raise ListingContractError(f"confirmation must equal {expected} and confirmEstimatedFees must be true")
        stored = get_listing_draft(draft_id, database=_database())
        if stored is None or stored.shop_id != shop_id:
            raise PermissionError("listing draft does not belong to this shop")
        _require_regeneration_human_confirmation(payload, draft_id)
        result = confirm_assisted_publication(
            stored,
            publication_mode=publication_mode,
            database=_database(),
        )
        return _cors(jsonify({"ok": True, **result})), 201
    except PermissionError as exc:
        return _error(str(exc), 401)
    except (ListingContractError, ListingValidationError, ValueError) as exc:
        if getattr(exc, "guard", None) is not None:
            return _error(
                str(exc), 409,
                {"code": getattr(exc, "code", "supplier_product_guard_rejected"),
                 "guard": exc.guard},
            )
        return _error(str(exc), 422)
    except (EbayApiError, EbayConfigurationError) as exc:
        return _error(str(exc), 502)


def init_app(app) -> None:
    app.register_blueprint(assisted_chat_api)
