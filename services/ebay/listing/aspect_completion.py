from __future__ import annotations

import re
from dataclasses import replace

from projects.seller_workspace.services.ebay.listing.models import (
    DEFAULT_ASPECT_VALUE_MAX_LENGTH,
    AspectDefinition,
    AspectProposal,
    ListingContractError,
    ListingPreparationRequest,
    ListingProposal,
    PreparedListingDraft,
)
from projects.seller_workspace.services.ebay.listing.dimension_facts import (
    HEIGHT_FACT_ALIASES,
    LENGTH_FACT_ALIASES,
    WIDTH_FACT_ALIASES,
    dimension_aliases_for,
    infer_dimension_facts,
)
from projects.seller_workspace.services.ebay.listing.images import MAX_LISTING_IMAGES
from projects.seller_workspace.services.ebay.listing.product_identifiers import (
    BRAND_ASPECT_NAMES,
    BRAND_FACT_ALIASES,
    MPN_ASPECT_NAMES,
    MPN_FACT_ALIASES,
    PRODUCT_IDENTIFIER_UNAVAILABLE,
    ascii_fold,
    is_automatic_aspect_evidence,
    is_mpn_aspect_name,
    mpn_operator_hint,
    normalize_aspect_name,
)
from projects.seller_workspace.services.ebay.listing.validator import evidence_in_source

OPERATOR_ASPECT_COMMENT = (
    "Operator supplied required eBay aspects in the Chrome extension."
)

_TAXONOMY_NUMBER_RE = re.compile(r"^[+-]?\d+(?:[.,]\d+)?$")


def normalize_taxonomy_number_aspects(
    proposal: ListingProposal,
    definitions: tuple[AspectDefinition, ...] | list[AspectDefinition],
) -> ListingProposal:
    """Keep NUMBER aspects API-safe and discard unsupported optional prose.

    Taxonomy NUMBER values are sent verbatim by Inventory API. A source phrase
    such as ``8 à 10 ans`` is evidence, not a valid numeric value, and eBay
    rejects the complete inventory item. Unknown/ambiguous optional values are
    represented as null, consistently with the FIELDS contract.
    """

    by_name = {definition.name: definition for definition in definitions}
    normalized: list[AspectProposal] = []
    changed = False
    for aspect in proposal.aspects:
        definition = by_name.get(aspect.name)
        if (
            definition is None
            or str(definition.data_type or "STRING").upper() != "NUMBER"
            or aspect.value is None
        ):
            normalized.append(aspect)
            continue
        raw = str(aspect.value).strip()
        if not _TAXONOMY_NUMBER_RE.fullmatch(raw):
            normalized.append(replace(aspect, value=None, evidence=None))
            changed = True
            continue
        value = raw.replace(",", ".")
        item = aspect if value == aspect.value else replace(aspect, value=value)
        normalized.append(item)
        changed = changed or item != aspect
    return replace(proposal, aspects=tuple(normalized)) if changed else proposal


class MissingRequiredAspectsError(ListingContractError):
    """Raised when publication still needs operator-supplied required aspects."""

    def __init__(self, missing_aspects: list[dict], required_aspects: list[dict] | None = None):
        self.missing_aspects = list(missing_aspects)
        self.required_aspects = list(required_aspects) if required_aspects is not None else list(missing_aspects)
        names = ", ".join(item["name"] for item in self.missing_aspects) or "required aspects"
        super().__init__(f"required_aspect_missing: {names}")

    def to_api_extra(self) -> dict:
        return {
            "code": "required_aspect_missing",
            "missingAspects": self.missing_aspects,
            "requiredAspects": self.required_aspects,
        }


def fill_required_aspects_from_source(
    proposal: ListingProposal,
    request: ListingPreparationRequest,
) -> tuple[ListingProposal, tuple[str, ...]]:
    """Copy source facts into still-null required eBay aspects when they match.

    Existing values are left unchanged so an operator MPN or Härtegrad is never
    replaced by a supplier SKU on Review reload.
    """

    filled_names: list[str] = []
    aspects = []
    seen: set[str] = set()
    definitions = {definition.name: definition for definition in request.aspects}
    for aspect in proposal.aspects:
        seen.add(aspect.name)
        definition = definitions.get(aspect.name)
        if aspect.value or definition is None or not definition.required:
            aspects.append(aspect)
            continue
        raw = _fact_value_for_aspect(definition, request.source)
        value = _usable_aspect_value(raw, definition)
        if value is None:
            aspects.append(aspect)
            continue
        aspects.append(replace(aspect, value=value, evidence=raw))
        filled_names.append(aspect.name)
    for definition in request.aspects:
        if definition.name in seen or not definition.required:
            continue
        raw = _fact_value_for_aspect(definition, request.source)
        value = _usable_aspect_value(raw, definition)
        if value is None:
            continue
        aspects.append(AspectProposal(definition.name, value, raw))
        filled_names.append(definition.name)
    if not filled_names:
        return proposal, ()
    return replace(proposal, aspects=tuple(aspects)), tuple(filled_names)


def fill_draft_required_aspects_from_source(
    draft: PreparedListingDraft,
    request: ListingPreparationRequest,
) -> tuple[PreparedListingDraft, tuple[str, ...]]:
    proposal, names = fill_required_aspects_from_source(draft.proposal, request)
    if not names:
        return draft, ()
    return replace(draft, proposal=proposal), names


def prepare_review_listing_draft(
    draft: PreparedListingDraft,
    request: ListingPreparationRequest,
) -> tuple[PreparedListingDraft, tuple[str, ...]]:
    """Keep stored operator values, then fill remaining nulls from the source."""

    kept = repair_draft_listing_proposal(draft, request, keep_required=True)
    return fill_draft_required_aspects_from_source(kept, request)


def repair_listing_proposal(
    proposal: ListingProposal,
    request: ListingPreparationRequest,
    *,
    keep_required: bool = False,
) -> ListingProposal:
    """Keep ChatGPT values only when source evidence can be recovered.

    Invented excerpts copied from the rewritten listing description are dropped
    so an optional aspect never blocks the operator. Required aspects that still
    lack source evidence become null and surface in the missing-fields form.
    ``keep_required`` preserves operator-supplied required values already stored
    on a review draft (Härtegrad, MPN, etc. are not in the supplier page).
    Aspect names unknown to eBay metadata are remapped (Marke/Brand, MPN) or
    dropped: they must not block the operator form.
    """

    proposal = normalize_taxonomy_number_aspects(proposal, request.aspects)
    definitions = {definition.name: definition for definition in request.aspects}
    aspects, changed = _canonicalize_proposal_aspects(proposal.aspects, definitions)
    repaired = []
    for aspect in aspects:
        if not aspect.value:
            repaired.append(aspect)
            continue
        definition = definitions.get(aspect.name)
        value = aspect.value
        if definition is not None:
            usable = _usable_aspect_value(value, definition)
            if usable is None:
                repaired.append(replace(aspect, value=None, evidence=None))
                changed = True
                continue
            value = usable
            if keep_required and definition.required:
                item = aspect if value == aspect.value else replace(aspect, value=value)
                changed = changed or item != aspect
                repaired.append(item)
                continue
        if definition is not None and is_automatic_aspect_evidence(aspect, definition, request):
            repaired.append(aspect)
            continue
        if aspect.evidence and evidence_in_source(aspect.evidence, request):
            item = aspect if value == aspect.value else replace(aspect, value=value)
            changed = changed or item != aspect
            repaired.append(item)
            continue
        if evidence_in_source(value, request):
            item = replace(aspect, value=value, evidence=value)
            changed = changed or item != aspect
            repaired.append(item)
            continue
        repaired.append(replace(aspect, value=None, evidence=None))
        changed = True
    if not changed:
        return proposal
    return replace(proposal, aspects=tuple(repaired))


def complete_listing_images(
    proposal: ListingProposal,
    request: ListingPreparationRequest,
) -> ListingProposal:
    """Keep ChatGPT order, then append every source photo the model omitted."""

    candidates = [url for url in request.source.images if url]
    if not candidates:
        return proposal
    allowed = set(candidates)
    selected = [url for url in proposal.images if url in allowed]
    if not selected:
        selected = [candidates[0]]
    seen = set(selected)
    for url in candidates:
        if url in seen:
            continue
        selected.append(url)
        seen.add(url)
        if len(selected) >= MAX_LISTING_IMAGES:
            break
    selected = selected[:MAX_LISTING_IMAGES]
    primary = selected[0]
    if proposal.images == tuple(selected) and proposal.primary_image == primary:
        return proposal
    return replace(proposal, images=tuple(selected), primary_image=primary)


def repair_draft_listing_proposal(
    draft: PreparedListingDraft,
    request: ListingPreparationRequest,
    *,
    keep_required: bool = False,
) -> PreparedListingDraft:
    proposal = repair_listing_proposal(draft.proposal, request, keep_required=keep_required)
    if proposal == draft.proposal:
        return draft
    return replace(draft, proposal=proposal)


def missing_required_aspects(
    proposal: ListingProposal,
    request: ListingPreparationRequest,
) -> list[dict]:
    """Describe required aspects that remain empty after source-backed filling."""

    proposed = {aspect.name: aspect for aspect in proposal.aspects}
    missing = []
    for definition in _unique_required_definitions(request, proposal):
        if _group_has_value(proposed, definition):
            continue
        missing.append(_required_aspect_field(definition, request))
    return missing


def review_required_aspect_fields(
    proposal: ListingProposal,
    request: ListingPreparationRequest,
) -> list[dict]:
    """Every required eBay Taxonomy aspect, one field per alias group."""

    proposed = {aspect.name: aspect for aspect in proposal.aspects}
    return [
        _required_aspect_field(definition, request, _group_value(proposed, definition))
        for definition in _unique_required_definitions(request, proposal)
    ]


def attested_aspect_names(
    proposal: ListingProposal,
    request: ListingPreparationRequest,
) -> set[str]:
    """Names whose values the operator is attesting without supplier evidence."""

    return {
        aspect.name
        for aspect in proposal.aspects
        if aspect.value and not _aspect_has_source_evidence(aspect, request)
    }


def _required_aspect_field(
    definition: AspectDefinition,
    request: ListingPreparationRequest,
    current_value: str | None = None,
) -> dict:
    item = {
        "name": definition.name,
        "mode": definition.mode,
        "cardinality": definition.cardinality,
        "allowedValues": list(definition.allowed_values),
        "maxLength": definition.max_length or DEFAULT_ASPECT_VALUE_MAX_LENGTH,
        "sourceHint": _fact_value_for_aspect(definition, request.source),
        "currentValue": current_value,
    }
    if is_mpn_aspect_name(definition.name):
        item["operatorHint"] = mpn_operator_hint(request.marketplace_id)
    return item


def _operator_group_key(name: str) -> str:
    wanted = normalize_aspect_name(name)
    if wanted in BRAND_ASPECT_NAMES:
        return "brand"
    if wanted in MPN_ASPECT_NAMES or wanted in MPN_FACT_ALIASES:
        return "mpn"
    if wanted in LENGTH_FACT_ALIASES:
        return "length"
    if wanted in WIDTH_FACT_ALIASES:
        return "width"
    if wanted in HEIGHT_FACT_ALIASES:
        return "height"
    return wanted


def _unique_required_definitions(
    request: ListingPreparationRequest,
    proposal: ListingProposal,
) -> list[AspectDefinition]:
    proposed = {aspect.name for aspect in proposal.aspects}
    chosen: dict[str, AspectDefinition] = {}
    order: list[str] = []
    for definition in request.aspects:
        if not definition.required:
            continue
        key = _operator_group_key(definition.name)
        existing = chosen.get(key)
        if existing is None:
            chosen[key] = definition
            order.append(key)
            continue
        if definition.name in proposed and existing.name not in proposed:
            chosen[key] = definition
    return [chosen[key] for key in order]


def _group_value(proposed: dict[str, AspectProposal], definition: AspectDefinition) -> str | None:
    aspect = proposed.get(definition.name)
    if aspect is not None and aspect.value:
        return aspect.value
    key = _operator_group_key(definition.name)
    for item in proposed.values():
        if item.value and _operator_group_key(item.name) == key:
            return item.value
    return None


def _group_has_value(proposed: dict[str, AspectProposal], definition: AspectDefinition) -> bool:
    return bool(_group_value(proposed, definition))


def _expand_operator_aliases(
    submitted: dict[str, str],
    request: ListingPreparationRequest,
) -> dict[str, str]:
    expanded: dict[str, str] = {}
    required = [definition for definition in request.aspects if definition.required]
    for name, value in submitted.items():
        key = _operator_group_key(name)
        matched = False
        for definition in required:
            if definition.name == name or _operator_group_key(definition.name) == key:
                expanded[definition.name] = value
                matched = True
        if not matched:
            expanded[name] = value
    return expanded


def _aspect_has_source_evidence(aspect: AspectProposal, request: ListingPreparationRequest) -> bool:
    if aspect.evidence and evidence_in_source(aspect.evidence, request):
        return True
    return bool(aspect.value) and evidence_in_source(aspect.value, request)


def apply_operator_aspect_values(
    draft: PreparedListingDraft,
    request: ListingPreparationRequest,
    values: object,
    *,
    require_complete: bool = True,
) -> tuple[PreparedListingDraft, set[str]]:
    """Fill currently missing required aspects with operator-chosen eBay values."""

    if not isinstance(values, list) or not values:
        raise ListingContractError("aspects must be a non-empty array")
    submitted: dict[str, str] = {}
    for index, item in enumerate(values):
        field = f"aspects[{index}]"
        if not isinstance(item, dict):
            raise ListingContractError(f"{field} must be an object")
        name = item.get("name")
        value = item.get("value")
        if not isinstance(name, str) or not name.strip():
            raise ListingContractError(f"{field}.name must be a non-empty string")
        if not isinstance(value, str) or not value.strip():
            raise ListingContractError(f"{field}.value must be a non-empty string")
        name = name.strip()
        submitted[name] = value.strip()

    submitted = _expand_operator_aliases(submitted, request)
    missing = {item["name"] for item in missing_required_aspects(draft.proposal, request)}
    required_names = {definition.name for definition in request.aspects if definition.required}
    required_groups = {_operator_group_key(name) for name in required_names}
    unexpected = sorted(
        name
        for name in submitted
        if name not in required_names and _operator_group_key(name) not in required_groups
    )
    if unexpected:
        raise ListingContractError(
            "operator aspects are not missing required fields: " + ", ".join(unexpected)
        )
    leftover = sorted(
        name for name in missing if _operator_group_key(name) not in {_operator_group_key(item) for item in submitted}
    )
    if leftover and require_complete:
        raise ListingContractError("missing operator values for: " + ", ".join(leftover))

    definitions = {definition.name: definition for definition in request.aspects}
    aspects = []
    corrected: set[str] = set()
    for aspect in draft.proposal.aspects:
        if aspect.name not in submitted:
            aspects.append(aspect)
            continue
        definition = definitions[aspect.name]
        value = _usable_aspect_value(submitted[aspect.name], definition)
        if value is None:
            raise ListingContractError(
                f"{aspect.name!r} must use an allowed eBay value"
                if definition.mode == "SELECTION_ONLY"
                else f"{aspect.name!r} is not a usable eBay aspect value"
            )
        aspects.append(replace(aspect, value=value, evidence=value))
        corrected.add(aspect.name)
    present = {aspect.name for aspect in aspects}
    for name, raw in submitted.items():
        if name in present:
            continue
        definition = definitions[name]
        value = _usable_aspect_value(raw, definition)
        if value is None:
            raise ListingContractError(f"{name!r} is not a usable eBay aspect value")
        aspects.append(AspectProposal(name, value, value))
        corrected.add(name)
    return replace(draft, proposal=replace(draft.proposal, aspects=tuple(aspects))), corrected


def _canonical_aspect_name(name: str, definitions: dict[str, AspectDefinition]) -> str | None:
    if name in definitions:
        return name
    wanted = normalize_aspect_name(name)
    for definition in definitions.values():
        if normalize_aspect_name(definition.name) == wanted:
            return definition.name
    aliases = None
    if wanted in BRAND_ASPECT_NAMES:
        aliases = BRAND_ASPECT_NAMES
    elif wanted in MPN_ASPECT_NAMES or wanted in MPN_FACT_ALIASES:
        aliases = MPN_ASPECT_NAMES
    if aliases is None:
        return None
    for definition in definitions.values():
        if normalize_aspect_name(definition.name) in aliases:
            return definition.name
    return None


def _canonicalize_proposal_aspects(
    aspects: tuple[AspectProposal, ...],
    definitions: dict[str, AspectDefinition],
) -> tuple[tuple[AspectProposal, ...], bool]:
    merged: dict[str, AspectProposal] = {}
    order: list[str] = []
    changed = False
    for aspect in aspects:
        canonical = _canonical_aspect_name(aspect.name, definitions)
        if canonical is None:
            changed = True
            continue
        item = aspect if aspect.name == canonical else replace(aspect, name=canonical)
        changed = changed or item.name != aspect.name
        existing = merged.get(canonical)
        if existing is None:
            merged[canonical] = item
            order.append(canonical)
            continue
        changed = True
        if item.value and not existing.value:
            merged[canonical] = item
    return tuple(merged[name] for name in order), changed


def _fact_value_for_aspect(definition: AspectDefinition, source) -> str | None:
    wanted = normalize_aspect_name(definition.name)
    aliases = {wanted}
    if wanted in MPN_FACT_ALIASES or is_mpn_aspect_name(definition.name):
        aliases |= MPN_FACT_ALIASES
    if wanted in BRAND_ASPECT_NAMES:
        aliases |= BRAND_FACT_ALIASES
    aliases |= dimension_aliases_for(definition.name)
    facts = dict(source.facts)
    for key, value in infer_dimension_facts(source.title, source.description).items():
        facts.setdefault(key, value)
    for key, value in facts.items():
        if normalize_aspect_name(str(key)) not in aliases:
            continue
        text = str(value or "").strip()
        if text:
            return text
    return None


def _usable_aspect_value(raw: str | None, definition: AspectDefinition) -> str | None:
    if not raw:
        return None
    value = raw.strip()
    if not value:
        return None
    if definition.mode == "SELECTION_ONLY":
        value = _canonical_allowed_value(value, definition.allowed_values)
        if value is None:
            return None
    max_length = definition.max_length or DEFAULT_ASPECT_VALUE_MAX_LENGTH
    if len(value) > max_length:
        return None
    return value


def _canonical_allowed_value(value: str, allowed_values: tuple[str, ...]) -> str | None:
    folded = ascii_fold(value).strip()
    for allowed in allowed_values:
        if ascii_fold(allowed).strip() == folded:
            return allowed
    return None


def complete_required_aspects_automatically(
    proposal: ListingProposal,
    request: ListingPreparationRequest,
) -> ListingProposal:
    """Complete source-backed fields and free-text unknowns without an operator."""
    proposal, _ = fill_required_aspects_from_source(proposal, request)
    by_name = {aspect.name: aspect for aspect in proposal.aspects}
    fallback = PRODUCT_IDENTIFIER_UNAVAILABLE.get(request.marketplace_id, "Does not apply")
    for definition in request.aspects:
        existing = by_name.get(definition.name)
        if not definition.required or (existing is not None and existing.value):
            continue
        # eBay selection fields must use a choice from its own list. The model
        # receives that list and is retried when it cannot make a choice.
        if definition.mode == "SELECTION_ONLY":
            continue
        value = _usable_aspect_value(fallback, definition)
        if value:
            by_name[definition.name] = AspectProposal(
                definition.name, value, "AUTO_NOT_APPLICABLE"
            )
    return replace(proposal, aspects=tuple(by_name.values()))
