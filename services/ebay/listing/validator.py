from __future__ import annotations

import re
from dataclasses import dataclass

from projects.seller_workspace.services.ebay.listing.description_engine import IMAGE_SLOT_TOKEN_RE, uses_description_image_slots
from projects.seller_workspace.services.ebay.listing.models import (
    CategoryResolution,
    CategoryResolutionRequest,
    DEFAULT_ASPECT_VALUE_MAX_LENGTH,
    ListingPreparationRequest,
    ListingProposal,
)
from projects.seller_workspace.services.ebay.listing.heater_listing_policy import (
    HEATER_EBAY_CATEGORY_ID,
    is_heater_product,
    vehicle_reference,
)
from projects.seller_workspace.services.ebay.listing.product_identifiers import ascii_fold, is_automatic_aspect_evidence

MAX_TITLE_LENGTH = 80
MAX_DESCRIPTION_LENGTH = 500_000
_HTML_TAG_PATTERN = re.compile(r"</?[a-z][^>]*>", re.IGNORECASE)
_MARKDOWN_BLOCK_PATTERN = re.compile(r"^\s*(?:#{1,6}\s|```|~~~)", re.MULTILINE)
_HYPHEN_PATTERN = re.compile(r"[\u00ad\u2010-\u2015\-]+")
_SPACE_PATTERN = re.compile(r"\s+")
_MEASUREMENT_EVIDENCE = re.compile(
    r"^(\d+(?:[.,]\d+)?)\s*(mm|cm|m|in|inch|zoll)$",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ValidationIssue:
    code: str
    field: str
    message: str


class ListingValidationError(ValueError):
    """Raised with every deterministic validation issue found in a proposal."""

    def __init__(self, issues: list[ValidationIssue] | tuple[ValidationIssue, ...]):
        self.issues = tuple(issues)
        summary = "; ".join(f"{issue.code} ({issue.field}): {issue.message}" for issue in self.issues)
        super().__init__(summary or "listing validation failed")


def _existing_listing_text(request: CategoryResolutionRequest | ListingPreparationRequest) -> str:
    existing = getattr(request, "existing_listing", None)
    if not isinstance(existing, dict) or not existing:
        return ""
    parts = [str(existing.get("title") or ""), str(existing.get("description") or "")]
    for item in existing.get("aspects") or []:
        if isinstance(item, dict):
            parts.append(str(item.get("name") or ""))
            parts.append(str(item.get("value") or ""))
    return "\n".join(parts)


def _source_text(request: CategoryResolutionRequest | ListingPreparationRequest) -> str:
    facts = "\n".join(f"{key}: {value}" for key, value in request.source.facts.items())
    return f"{request.source.title}\n{request.source.description}\n{facts}\n{_existing_listing_text(request)}"


def fold_evidence_text(value: str) -> str:
    """Treat hyphen/space variants of a German compound as the same excerpt."""

    return _SPACE_PATTERN.sub(" ", _HYPHEN_PATTERN.sub(" ", value.casefold())).strip()


def evidence_in_source(
    excerpt: str,
    request: CategoryResolutionRequest | ListingPreparationRequest,
) -> bool:
    folded = fold_evidence_text(excerpt)
    if not folded:
        return False
    source = fold_evidence_text(_source_text(request))
    if folded in source:
        return True
    return _measurement_supported_by_source(folded, source)


def _measurement_supported_by_source(folded: str, source: str) -> bool:
    """Accept ``1372 mm`` when the title has ``2032 x 1372 x 89 mm``."""

    match = _MEASUREMENT_EVIDENCE.fullmatch(folded)
    if match is None:
        return False
    number, unit = match.group(1), match.group(2).casefold()
    if unit in {"in", "inch", "zoll"}:
        unit_ok = any(token in source for token in ("in", "inch", "zoll"))
    else:
        unit_ok = unit in source
    if not unit_ok:
        return False
    return re.search(rf"(?<![0-9.,]){re.escape(number)}(?![0-9])", source) is not None


def validate_category_resolution(request: CategoryResolutionRequest, result: CategoryResolution) -> None:
    """Validate that the LLM selected a leaf candidate and supplied source evidence."""

    issues = []
    normalized_reason = ascii_fold(result.reason).casefold()
    admits_mismatch = any(
        phrase in normalized_reason
        for phrase in (
            "ne correspond pas",
            "correspondance limitee",
            "seul candidat disponible",
            "seule candidate fournie",
            "aucun candidat",
            "does not match",
            "none of the candidates",
            "only available candidate",
            "least wrong",
            "least-wrong",
            "nicht passend",
            "nicht uberein",
            "keine passende",
            "keine angebotene kategorie",
            "semantisch unpassend",
            "nur als platzhalter",
            "nachstliegende kandidat",
            "einzige verfugbare kategorie",
        )
    )
    if admits_mismatch and not result.refined_query:
        issues.append(
            ValidationIssue(
                "category_refinement_missing",
                "refined_query",
                "the reason says the candidates do not match; provide a short, precise "
                "taxonomy query instead of accepting an unrelated category",
            )
        )
    if result.refined_query:
        issues.append(
            ValidationIssue(
                "category_refinement_required",
                "refined_query",
                "query eBay Taxonomy again before accepting a category",
            )
        )
    candidates = {candidate.category_id: candidate for candidate in request.candidates}
    selected = candidates.get(result.selected_category_id)
    if selected is None:
        issues.append(
            ValidationIssue(
                "category_not_candidate",
                "selected_category_id",
                "the selected category was not supplied as a candidate",
            )
        )
    elif not selected.leaf:
        issues.append(
            ValidationIssue("category_not_leaf", "selected_category_id", "the selected category is not a leaf")
        )
    if not result.reason.strip():
        issues.append(ValidationIssue("category_reason_missing", "reason", "a reason is required"))
    if not result.evidence.strip():
        issues.append(ValidationIssue("category_evidence_missing", "evidence", "source evidence is required"))
    elif not evidence_in_source(result.evidence, request):
        issues.append(
            ValidationIssue(
                "category_evidence_not_found",
                "evidence",
                "the evidence is not present in the canonical source",
            )
        )
    if issues:
        raise ListingValidationError(issues)


def validate_listing_proposal(request: ListingPreparationRequest, proposal: ListingProposal) -> None:
    """Validate LLM fields, eBay aspect constraints, and image provenance."""

    issues = []
    if is_heater_product(request.source):
        if request.category.category_id != HEATER_EBAY_CATEGORY_ID:
            issues.append(
                ValidationIssue(
                    "heater_category_required",
                    "category.category_id",
                    f"heater listings must use eBay category {HEATER_EBAY_CATEGORY_ID}",
                )
            )
        published_values = (("title", proposal.title), ("description", proposal.description)) + tuple(
            (f"aspects[{index}].value", aspect.value)
            for index, aspect in enumerate(proposal.aspects)
            if aspect.value is not None
        )
        for field, value in published_values:
            reference = vehicle_reference(value)
            if reference is not None:
                issues.append(
                    ValidationIssue(
                        "heater_vehicle_reference_forbidden",
                        field,
                        f"heater listings must not reference a vehicle ({reference})",
                    )
                )
    if len(proposal.title) > MAX_TITLE_LENGTH:
        issues.append(
            ValidationIssue(
                "title_too_long",
                "title",
                (
                    f"the title is {len(proposal.title)} characters; "
                    f"eBay allows at most {MAX_TITLE_LENGTH}"
                ),
            )
        )
    if len(proposal.description) > MAX_DESCRIPTION_LENGTH:
        issues.append(
            ValidationIssue(
                "description_too_long",
                "description",
                f"the description exceeds {MAX_DESCRIPTION_LENGTH} characters",
            )
        )
    if _HTML_TAG_PATTERN.search(proposal.description) or _MARKDOWN_BLOCK_PATTERN.search(proposal.description):
        issues.append(
            ValidationIssue(
                "description_formatting_forbidden",
                "description",
                "the LLM description must be plain text; the listing engine owns formatting",
            )
        )
    if not uses_description_image_slots(request.description_template) and IMAGE_SLOT_TOKEN_RE.search(
        proposal.description
    ):
        issues.append(
            ValidationIssue(
                "description_image_slots_forbidden",
                "description",
                "image placement tokens are only allowed when a description template is selected",
            )
        )

    if not proposal.images:
        issues.append(ValidationIssue("images_missing", "images", "at least one image is required"))
    elif proposal.primary_image != proposal.images[0]:
        issues.append(
            ValidationIssue(
                "primary_image_not_first",
                "primary_image",
                "the primary image must be the first image",
            )
        )
    if len(proposal.images) != len(set(proposal.images)):
        issues.append(ValidationIssue("duplicate_images", "images", "images must not contain duplicates"))
    candidate_images = set(request.source.images)
    for index, image in enumerate(proposal.images):
        if image not in candidate_images:
            issues.append(
                ValidationIssue(
                    "image_not_from_source",
                    f"images[{index}]",
                    "the image was not supplied in the canonical source",
                )
            )

    definitions = {definition.name: definition for definition in request.aspects}
    proposed_by_name = {}
    for index, aspect in enumerate(proposal.aspects):
        if aspect.name in proposed_by_name:
            issues.append(
                ValidationIssue(
                    "duplicate_aspect",
                    f"aspects[{index}].name",
                    f"aspect {aspect.name!r} appears more than once",
                )
            )
            continue
        proposed_by_name[aspect.name] = aspect
        definition = definitions.get(aspect.name)
        if definition is None:
            issues.append(
                ValidationIssue(
                    "unknown_aspect",
                    f"aspects[{index}].name",
                    f"aspect {aspect.name!r} was not supplied by eBay metadata",
                )
            )
            continue
        if aspect.value is None:
            if aspect.evidence is not None:
                issues.append(
                    ValidationIssue(
                        "null_value_with_evidence",
                        f"aspects[{index}].evidence",
                        "evidence must be null when value is null",
                    )
                )
        else:
            if not aspect.evidence:
                issues.append(
                    ValidationIssue(
                        "aspect_evidence_missing",
                        f"aspects[{index}].evidence",
                        "a non-null value requires evidence",
                    )
                )
            elif (
                not evidence_in_source(aspect.evidence, request)
                and not is_automatic_aspect_evidence(aspect, definition, request)
            ):
                issues.append(
                    ValidationIssue(
                        "aspect_evidence_not_found",
                        f"aspects[{index}].evidence",
                        "the evidence is not present in the canonical source; copy a contiguous "
                        "excerpt from the title, description, or a source fact value only, "
                        "without its fact key or surrounding JSON syntax",
                    )
                )
            if definition.mode == "SELECTION_ONLY" and aspect.value not in definition.allowed_values:
                issues.append(
                    ValidationIssue(
                        "aspect_value_not_allowed",
                        f"aspects[{index}].value",
                        f"{aspect.value!r} is not an allowed value for {aspect.name!r}",
                    )
                )
            max_length = definition.max_length or DEFAULT_ASPECT_VALUE_MAX_LENGTH
            if len(aspect.value) > max_length:
                issues.append(
                    ValidationIssue(
                        "aspect_value_too_long",
                        f"aspects[{index}].value",
                        f"{aspect.name!r} accepts at most {max_length} characters; "
                        f"received {len(aspect.value)}",
                    )
                )

    for definition in request.aspects:
        proposal_aspect = proposed_by_name.get(definition.name)
        if proposal_aspect is None:
            issues.append(
                ValidationIssue(
                    "aspect_missing",
                    f"aspects.{definition.name}",
                    "every supplied eBay aspect must be represented, using null when unknown",
                )
            )
        elif definition.required and proposal_aspect.value is None:
            issues.append(
                ValidationIssue(
                    "required_aspect_missing",
                    f"aspects.{definition.name}",
                    "a required eBay aspect must have a value",
                )
            )

    if issues:
        raise ListingValidationError(issues)


def validate_listing_proposal_for_review(
    request: ListingPreparationRequest,
    proposal: ListingProposal,
) -> tuple[ValidationIssue, ...]:
    """Validate a review draft while preserving source-unknown required fields.

    Required aspects may remain null in NEEDS_REVIEW so a human can supply or
    reject them. Every other structural, evidence and Taxonomy constraint stays
    blocking. Strict ``validate_listing_proposal`` remains mandatory before any
    future publication.
    """

    try:
        validate_listing_proposal(request, proposal)
        return ()
    except ListingValidationError as exc:
        missing_required = tuple(issue for issue in exc.issues if issue.code == "required_aspect_missing")
        blocking = tuple(issue for issue in exc.issues if issue.code != "required_aspect_missing")
        if blocking:
            raise ListingValidationError(blocking) from exc
        return missing_required


def validate_human_corrected_listing_proposal(
    request: ListingPreparationRequest,
    proposal: ListingProposal,
    *,
    corrected_aspect_names: set[str] | frozenset[str],
) -> None:
    """Validate a correction while allowing explicit audited human evidence."""

    try:
        validate_listing_proposal(request, proposal)
    except ListingValidationError as exc:
        corrected_evidence_fields = {
            f"aspects[{index}].evidence"
            for index, aspect in enumerate(proposal.aspects)
            if aspect.name in corrected_aspect_names
        }
        blocking = tuple(
            issue
            for issue in exc.issues
            if not (issue.code == "aspect_evidence_not_found" and issue.field in corrected_evidence_fields)
        )
        if blocking:
            raise ListingValidationError(blocking) from exc
