import hashlib
import json
from dataclasses import asdict
from pathlib import Path

from projects.seller_workspace.core.database import DATABASE
from projects.seller_workspace.services.ebay.listing.aspect_completion import (
    complete_listing_images,
    fill_required_aspects_from_source,
    complete_required_aspects_automatically,
    repair_listing_proposal,
)
from projects.seller_workspace.services.ebay.listing.description_engine import (
    NONE_DESCRIPTION_TEMPLATE,
    coerce_description_template,
    supplier_description_template_for_source,
)
from projects.seller_workspace.services.ebay.listing.compliance import apply_vevor_warranty
from projects.seller_workspace.services.ebay.listing.heater_listing_policy import (
    HEATER_EBAY_CATEGORY_ID,
    enforce_heater_category_resolution,
    is_heater_product,
)
from projects.seller_workspace.services.ebay.listing.models import (
    CategoryResolution,
    CategoryResolutionRequest,
    DevelopmentListingInput,
    ListingContractError,
    ListingPreparationRequest,
    PreparedListingDraft,
    ListingProposal,
    parse_category_resolution,
    parse_development_input,
    parse_prepared_listing_draft,
)
from projects.seller_workspace.services.ebay.listing.listing_regeneration import (
    build_regeneration_listing_request,
)
from projects.seller_workspace.services.ebay.listing.repository import (
    StoredListingDraft,
    canonical_product_from_stored,
    create_listing_draft,
    get_latest_validated_llm_run,
    get_listing_draft,
    get_listing_draft_for_product,
    get_listing_draft_product_id,
    get_product_source,
    link_listing_draft_source,
    record_llm_run,
)
from projects.seller_workspace.services.ebay.listing.validator import (
    ListingValidationError,
    validate_category_resolution,
    validate_listing_proposal,
    validate_listing_proposal_for_review,
)
from projects.seller_workspace.services.ebay.llm.base import ListingLlmCallMetadata, ListingLlmProvider
from projects.seller_workspace.services.ebay.taxonomy.resolver import LazyTaxonomyResolver

MAX_CATEGORY_CANDIDATES = 20


def load_development_input(path: str | Path) -> DevelopmentListingInput:
    """Load a developer-authored source payload and enforce the domain contract."""

    input_path = Path(path)
    try:
        payload = json.loads(input_path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ListingContractError(f"development input file does not exist: {input_path}") from exc
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ListingContractError(f"unable to read development input JSON: {input_path}") from exc
    if not isinstance(payload, dict):
        raise ListingContractError("development input JSON root must be an object")
    return parse_development_input(payload)


def prepare_development_draft(
    source: DevelopmentListingInput,
    provider: ListingLlmProvider,
) -> PreparedListingDraft:
    """Execute both LLM contracts without SQLite or an eBay write call."""

    category_request = CategoryResolutionRequest(
        marketplace_id=source.marketplace_id,
        source=source.source,
        candidates=source.category_candidates,
    )
    category = enforce_heater_category_resolution(
        category_request.source,
        provider.resolve_category(category_request),
    )
    validate_category_resolution(category_request, category)

    selected_candidate = next(
        candidate for candidate in source.category_candidates if candidate.category_id == category.selected_category_id
    )
    aspects = source.aspects_by_category.get(category.selected_category_id)
    if aspects is None:
        raise ListingContractError(
            f"development input has no aspects for selected category {category.selected_category_id}"
        )
    listing_request = ListingPreparationRequest(
        marketplace_id=source.marketplace_id,
        source=source.source,
        category=selected_candidate,
        aspects=aspects,
    )
    proposal = provider.prepare_listing(listing_request)
    validate_listing_proposal(listing_request, proposal)
    return PreparedListingDraft(
        marketplace_id=source.marketplace_id,
        source_id=source.source.source_id,
        category=category,
        proposal=proposal,
    )


def build_persisted_category_request(
    product_draft_id: int,
    marketplace_id: str,
    taxonomy: LazyTaxonomyResolver,
    *,
    taxonomy_query: str | None = None,
    database: str | Path = DATABASE,
) -> CategoryResolutionRequest:
    """Load one canonical product and resolve only its top local/lazy candidates."""

    stored = get_product_source(product_draft_id, database=database)
    if stored is None:
        raise ListingContractError(f"product draft does not exist: {product_draft_id}")
    product = canonical_product_from_stored(stored)
    if is_heater_product(product):
        forced = taxonomy.confirm_category_leaf(marketplace_id, HEATER_EBAY_CATEGORY_ID)
        if forced.category_id != HEATER_EBAY_CATEGORY_ID:
            raise ListingContractError(
                f"eBay Taxonomy did not confirm required heater category {HEATER_EBAY_CATEGORY_ID}"
            )
        return CategoryResolutionRequest(marketplace_id, product, (forced,))
    query = (taxonomy_query or product.title).strip()
    if not query:
        raise ListingContractError("taxonomy query must not be empty")
    mapping_lookup = getattr(taxonomy, "get_validated_category_mapping", None)
    mapped = (
        mapping_lookup(product.source_type, query, marketplace_id)
        if callable(mapping_lookup)
        else None
    )
    candidates = (
        (mapped,)
        if mapped is not None
        else taxonomy.get_category_candidates(marketplace_id, query[:350])[:MAX_CATEGORY_CANDIDATES]
    )
    if not candidates:
        raise ListingContractError("eBay Taxonomy returned no category candidate for this product")
    return CategoryResolutionRequest(marketplace_id, product, candidates)


def build_persisted_listing_request(
    category_request: CategoryResolutionRequest,
    category,
    taxonomy: LazyTaxonomyResolver,
    *,
    description_template: str = "none",
) -> ListingPreparationRequest:
    """Load aspects only for the category already selected and validated."""

    validate_category_resolution(category_request, category)
    candidate = next(item for item in category_request.candidates if item.category_id == category.selected_category_id)
    aspects = taxonomy.get_or_refresh_category_aspects(
        category_request.marketplace_id,
        candidate.category_id,
    )
    template = coerce_description_template(description_template)
    supplier_template = supplier_description_template_for_source(category_request.source.source_type)
    if template == NONE_DESCRIPTION_TEMPLATE and supplier_template:
        template = supplier_template
    return ListingPreparationRequest(
        category_request.marketplace_id,
        category_request.source,
        candidate,
        aspects,
        description_template=template,
    )


def build_persisted_listing_review_request(
    draft_id: int,
    taxonomy: LazyTaxonomyResolver,
    *,
    database: str | Path = DATABASE,
) -> tuple[StoredListingDraft, PreparedListingDraft, ListingPreparationRequest]:
    """Rebuild the deterministic validation context for one internal draft."""

    stored = get_listing_draft(draft_id, database=database)
    if stored is None:
        raise ListingContractError(f"listing draft does not exist: {draft_id}")
    draft = parse_prepared_listing_draft(stored.current_snapshot)
    product_draft_id = get_listing_draft_product_id(draft_id, database=database)
    product_source = get_product_source(product_draft_id, database=database)
    if product_source is None:
        raise ListingContractError(f"product draft does not exist: {product_draft_id}")
    source = canonical_product_from_stored(product_source)
    if source.source_id != draft.source_id:
        raise ListingContractError("listing draft source identity no longer matches its canonical product")
    category = taxonomy.confirm_category_leaf(draft.marketplace_id, draft.category.selected_category_id)
    aspects = taxonomy.get_or_refresh_category_aspects(draft.marketplace_id, category.category_id)
    return (
        stored,
        draft,
        ListingPreparationRequest(
            draft.marketplace_id,
            source,
            category,
            aspects,
            description_template=coerce_description_template(draft.description_template),
        ),
    )


def prepare_persisted_listing_draft(
    product_draft_id: int,
    shop_id: int,
    marketplace_id: str,
    provider: ListingLlmProvider,
    taxonomy: LazyTaxonomyResolver,
    *,
    category_request: CategoryResolutionRequest | None = None,
    taxonomy_query: str | None = None,
    reuse_validated_category: bool = True,
    description_template: str = "none",
    database: str | Path = DATABASE,
) -> StoredListingDraft:
    """Run the lazy two-call pipeline and persist NEEDS_REVIEW, never eBay.

    ``reuse_validated_category`` keeps automated API retries economical. Manual
    workflows must disable it so the category response submitted alongside the
    fields response remains authoritative.
    """

    # A browser retry after the server has committed the draft must return that
    # draft. Product-to-listing lineage is intentionally one-to-one.
    existing = get_listing_draft_for_product(product_draft_id, shop_id, database=database)
    if existing is not None:
        return existing

    if category_request is None:
        category_request = build_persisted_category_request(
            product_draft_id,
            marketplace_id,
            taxonomy,
            taxonomy_query=taxonomy_query,
            database=database,
        )
    elif category_request.marketplace_id != marketplace_id:
        raise ListingContractError(
            "category request marketplace does not match the listing draft"
        )
    category_hash = _request_hash(category_request.to_dict())
    previous_category_run = get_latest_validated_llm_run(
        product_draft_id,
        "CATEGORY",
        category_hash,
        database=database,
    )
    if previous_category_run is not None and reuse_validated_category:
        category = enforce_heater_category_resolution(
            category_request.source,
            parse_category_resolution(previous_category_run.response),
        )
        validate_category_resolution(category_request, category)
    else:
        category = enforce_heater_category_resolution(
            category_request.source,
            provider.resolve_category(category_request),
        )
        validate_category_resolution(category_request, category)
        category_metadata = _latest_call_metadata(provider, "CATEGORY")
        record_llm_run(
            product_draft_id,
            None,
            category_metadata,
            category_hash,
            asdict(category),
            database=database,
        )

    listing_request = build_persisted_listing_request(
        category_request,
        category,
        taxonomy,
        description_template=description_template,
    )
    original_proposal, proposal = _prepare_listing_fields(provider, listing_request)
    draft = PreparedListingDraft(
        marketplace_id=marketplace_id,
        source_id=category_request.source.source_id,
        category=category,
        proposal=proposal,
        description_template=listing_request.description_template,
    )
    stored = create_listing_draft(shop_id, draft, database=database)
    link_listing_draft_source(stored.draft_id, product_draft_id, database=database)
    fields_metadata = _latest_call_metadata(provider, "FIELDS")
    record_llm_run(
        product_draft_id,
        stored.draft_id,
        fields_metadata,
        _request_hash(listing_request.to_dict()),
        {
            "title": original_proposal.title,
            "description": original_proposal.description,
            "aspects": [asdict(item) for item in original_proposal.aspects],
            "images": list(original_proposal.images),
            "primary_image": original_proposal.primary_image,
        },
        database=database,
    )
    return stored


def prepare_regenerated_listing_draft(
    product_draft_id: int,
    shop_id: int,
    regenerable,
    provider: ListingLlmProvider,
    taxonomy: LazyTaxonomyResolver,
    *,
    category_request: CategoryResolutionRequest | None = None,
    taxonomy_query: str | None = None,
    description_template: str = "none",
    database: str | Path = DATABASE,
) -> StoredListingDraft:
    """Resolve the category again, compare with live content, and persist a revision draft."""

    if category_request is None:
        category_request = build_persisted_category_request(
            product_draft_id,
            regenerable.marketplace_id,
            taxonomy,
            taxonomy_query=taxonomy_query,
            database=database,
        )
    elif category_request.marketplace_id != regenerable.marketplace_id:
        raise ListingContractError(
            "regeneration category request marketplace does not match the live listing"
        )
    category = enforce_heater_category_resolution(
        category_request.source,
        provider.resolve_category(category_request),
    )
    validate_category_resolution(category_request, category)
    listing_request = build_regeneration_listing_request(
        product_draft_id,
        regenerable,
        taxonomy,
        selected_category_id=category.selected_category_id,
        description_template=description_template,
        database=database,
    )
    record_llm_run(
        product_draft_id,
        None,
        ListingLlmCallMetadata("CATEGORY", "manual-chat", "browser", "mock"),
        _request_hash(category_request.to_dict()),
        asdict(category),
        database=database,
    )
    original_proposal, proposal = _prepare_listing_fields(provider, listing_request)
    draft = PreparedListingDraft(
        marketplace_id=regenerable.marketplace_id,
        source_id=listing_request.source.source_id,
        category=category,
        proposal=proposal,
        description_template=listing_request.description_template,
    )
    existing = get_listing_draft_for_product(
        product_draft_id,
        shop_id,
        database=database,
    )
    if (
        existing is not None
        and existing.status in {"NEEDS_REVIEW", "NEEDS_REVALIDATION", "VALIDATED_DRAFT"}
        and existing.target_ebay_id == regenerable.ebay_id
        and parse_prepared_listing_draft(existing.current_snapshot).to_dict() == draft.to_dict()
    ):
        return existing
    stored = create_listing_draft(
        shop_id,
        draft,
        target_ebay_id=regenerable.ebay_id,
        database=database,
    )
    link_listing_draft_source(
        stored.draft_id,
        product_draft_id,
        replace_product=True,
        database=database,
    )
    fields_metadata = _latest_call_metadata(provider, "FIELDS")
    record_llm_run(
        product_draft_id,
        stored.draft_id,
        fields_metadata,
        _request_hash(listing_request.to_dict()),
        {
            "title": original_proposal.title,
            "description": original_proposal.description,
            "aspects": [asdict(item) for item in original_proposal.aspects],
            "images": list(original_proposal.images),
            "primary_image": original_proposal.primary_image,
        },
        database=database,
    )
    return stored


def prepare_title_only_regenerated_listing_draft(
    product_draft_id: int,
    shop_id: int,
    regenerable,
    title_response: dict,
    *,
    database: str | Path = DATABASE,
) -> StoredListingDraft:
    """Persist a regeneration draft from a strict title-only LLM response."""

    if not isinstance(title_response, dict) or set(title_response) != {"title"}:
        raise ListingContractError('title-only response must contain exactly {"title"}')
    title = str(title_response.get("title") or "").strip()
    if not title:
        raise ListingContractError("title must be a non-empty string")
    if len(title) > 80:
        raise ListingContractError("title must contain at most 80 characters")
    source = get_product_source(product_draft_id, database=database)
    if source is None:
        raise ListingContractError(f"product draft does not exist: {product_draft_id}")
    current = regenerable.current if isinstance(regenerable.current, dict) else {}
    # A title-only regeneration must not duplicate the complete live listing in
    # SQLite.  The live listing remains eBay's source of truth; one image is
    # retained only so the persisted review snapshot remains schema-compatible.
    images = tuple(
        str(value).strip()
        for value in (current.get("images") or ())[:1]
        if str(value).strip()
    )
    draft = PreparedListingDraft(
        marketplace_id=regenerable.marketplace_id,
        source_id=source.source_id,
        category=CategoryResolution(
            selected_category_id=regenerable.category_id,
            reason="Keep the current eBay category during title-only regeneration.",
            evidence=str(current.get("category_name") or regenerable.category_name or regenerable.category_id),
            refined_query=None,
        ),
        proposal=ListingProposal(
            title=title,
            description="",
            aspects=(),
            images=images,
            primary_image=images[0] if images else "",
        ),
        description_template="none",
    )
    existing = get_listing_draft_for_product(product_draft_id, shop_id, database=database)
    existing_snapshot = (
        existing.current_snapshot
        if existing is not None and isinstance(existing.current_snapshot, dict)
        else {}
    )
    existing_proposal = (
        existing_snapshot.get("proposal")
        if isinstance(existing_snapshot.get("proposal"), dict)
        else {}
    )
    if (
        existing is not None
        and existing.status in {"NEEDS_REVIEW", "NEEDS_REVALIDATION", "VALIDATED_DRAFT"}
        and existing.target_ebay_id == regenerable.ebay_id
        and str(existing_proposal.get("title") or "").strip() == title
    ):
        return existing
    stored = create_listing_draft(
        shop_id,
        draft,
        target_ebay_id=regenerable.ebay_id,
        database=database,
    )
    link_listing_draft_source(stored.draft_id, product_draft_id, database=database)
    record_llm_run(
        product_draft_id,
        stored.draft_id,
        ListingLlmCallMetadata("FIELDS", "manual-chat", "browser", "mock"),
        _request_hash({"purpose": "title_only", "ebay_id": regenerable.ebay_id}),
        {"title": title},
        database=database,
    )
    return stored


def _repaired_listing_proposal(proposal, listing_request):
    filled, _ = fill_required_aspects_from_source(proposal, listing_request)
    repaired = repair_listing_proposal(filled, listing_request)
    filled, _ = fill_required_aspects_from_source(repaired, listing_request)
    completed = complete_required_aspects_automatically(filled, listing_request)
    return complete_listing_images(completed, listing_request)


def _prepare_listing_fields(provider: ListingLlmProvider, listing_request: ListingPreparationRequest):
    """Run FIELDS once, then optionally retry with validator issues when the provider supports it."""

    proposal = provider.prepare_listing(listing_request)
    working = _repaired_listing_proposal(proposal, listing_request)
    try:
        validate_listing_proposal_for_review(listing_request, working)
        return proposal, apply_vevor_warranty(working, listing_request)
    except ListingValidationError as exc:
        retry = getattr(provider, "retry_prepare_listing", None)
        if not callable(retry):
            raise
        proposal = retry(listing_request, proposal, exc.issues)
        working = _repaired_listing_proposal(proposal, listing_request)
        validate_listing_proposal_for_review(listing_request, working)
        return proposal, apply_vevor_warranty(working, listing_request)


def _latest_call_metadata(provider: ListingLlmProvider, expected_step: str):
    history = getattr(provider, "call_history", None)
    if not history or history[-1].step != expected_step:
        raise ListingContractError(f"LLM provider did not expose {expected_step} call metadata")
    return history[-1]


def _request_hash(payload: dict) -> str:
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()
