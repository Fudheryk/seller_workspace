from __future__ import annotations

import re
import unicodedata
from collections import Counter
from types import SimpleNamespace
from typing import Mapping, Sequence

from projects.seller_workspace.services.ebay.listing.heater_listing_policy import (
    HEATER_EBAY_CATEGORY_ID,
    is_heater_product,
    vehicle_reference,
)
from projects.seller_workspace.services.ebay.listing.models import AspectDefinition, CategoryCandidate


ALLOWED_OPTIMIZATION_CHANGE_FIELDS = frozenset({"title", "categoryId", "aspects"})
_BRAND_ASPECT_NAMES = frozenset({"brand", "marque", "marke", "marca"})
_GENERIC_BRANDS = frozenset({
    "", "brandless", "generic", "markenlos", "no brand", "not applicable", "sans marque",
    "unbranded", "unknown", "nicht zutreffend", "non applicable",
})
_TITLE_CONNECTORS = frozenset({
    "and", "aus", "avec", "de", "des", "du", "et", "for", "für", "mit", "pour",
    "the", "und", "with",
})
_PROTECTED_TITLE_FACT_TERMS = frozenset({
    "acier", "aluminium", "beton", "bois", "brique", "ceramique", "concrete",
    "copper", "cuivre", "edelstahl", "fiberglas", "glass", "glas", "holz",
    "iron", "keramik", "kunststoff", "marble", "marmor", "metal", "metall",
    "plastic", "porcelain", "porzellan", "pvc", "stahl", "stein", "stone",
    "tile", "tiles", "verre", "ziegel",
})
_COMMERCE_UNIT_ASPECT_NAMES = frozenset({
    "anzahl der einheiten", "masseinheit", "nombre d'unites", "nombre d’unites",
    "quantite unitaire", "unite de mesure", "unit quantity", "unit type",
})
_COMMERCE_UNIT_TYPE_NAMES = frozenset({
    "masseinheit", "unite de mesure", "unit type",
})
_COUNT_UNIT_VALUES = frozenset({
    "einheit", "einheiten", "piece", "pieces", "stuck", "unit", "units", "unite", "unites",
})
_TITLE_MASS_RE = re.compile(r"(?<![\w])\d+(?:[.,]\d+)?\s*(?:kg|g|lb|lbs)(?![\w])", re.I)
_LOAD_QUALIFIER_RE = re.compile(
    r"\b(?:belastbar(?:keit)?|bis|capacity|charge|max(?:imale|imum)?|"
    r"load|last|tragkraft|up\s+to|jusqu['’]?a)\b",
    re.I,
)
_BOUND_ASPECT_NAME_RE = re.compile(
    r"\b(?:maximal(?:e[rs]?)?|maximum|maximale|minimal(?:e[rs]?)?|minimum|minimale)\b",
    re.I,
)
_NUMERIC_RANGE_RE = re.compile(
    r"\d\s*(?:-|–|—|bis|to|à)\s*\d",
    re.I,
)
_TITLE_MEASUREMENT_RE = re.compile(
    r"(?<![\w.,])\d+(?:[.,]\d+)?"
    r"(?:\s*[x×]\s*\d+(?:[.,]\d+)?)*"
    r"(?:\s*(?:-|–|—)\s*\d+(?:[.,]\d+)?)?\s*"
    r"(?:mm|cm|km|m|kg|mg|g|liter|litre|l|kw|w|kv|v|mah|ah|bar|psi|"
    r"u/min|rpm|zoll|inches?|ft)(?![\w])",
    re.I,
)
_POWERED_TITLE_RE = re.compile(
    r"(?:\b\d+(?:[.,]\d+)?\s*(?:w|kw|v|mah|ah)\b|\b(?:akku|"
    r"battery[- ]powered|batteriebetrieben|electrique|electric|elektrisch|"
    r"motorisiert|pneumatisch|pneumatic|druckluft|heissluft|heißluft)\w*\b)",
    re.I,
)
_POWERED_DESCRIPTION_RE = re.compile(
    r"(?:\b\d+(?:[.,]\d+)?\s*(?:w|kw)\b|\b(?:elektrisch|electrique|electric|"
    r"akku|battery|batterie)\w*\s+(?:angetrieben|betrieben|powered|motor|antrieb)\b|"
    r"\b(?:motorleistung|motor power|puissance moteur)\b)",
    re.I,
)
_HAND_TOOL_PATH_TERMS = (
    "handwerkzeuge", "hand tools", "outils a main", "outillage a main",
)


def canonicalize_optimization_changes(source: Mapping, changes: Mapping) -> dict:
    """Remove no-op mutations while preserving real replacements and deletions."""

    canonical = dict(changes)
    if "title" in canonical and str(canonical.get("title") or "").strip() == str(
        source.get("title") or ""
    ).strip():
        canonical.pop("title", None)
    if "categoryId" in canonical and str(canonical.get("categoryId") or "").strip() == str(
        source.get("categoryId") or ""
    ).strip():
        canonical.pop("categoryId", None)
    proposed_aspects = canonical.get("aspects")
    if isinstance(proposed_aspects, Mapping):
        source_aspects = _aspect_values(source.get("aspects"))
        source_by_fold = {name.casefold(): values for name, values in source_aspects.items()}
        actual_aspects = {
            str(name): value
            for name, value in proposed_aspects.items()
            if _values(value) != source_by_fold.get(str(name).casefold(), [])
        }
        if actual_aspects:
            canonical["aspects"] = actual_aspects
        else:
            canonical.pop("aspects", None)
    return canonical


def validate_optimization_changes(
    source: Mapping,
    changes: Mapping,
    category: CategoryCandidate | None,
    definitions: Sequence[AspectDefinition] | None,
) -> dict:
    """Deterministic validation for an AI proposal; no LLM assertion is trusted."""

    blocking: list[str] = []
    warnings: list[str] = []
    forbidden_fields = sorted(
        str(name) for name in changes if str(name) not in ALLOWED_OPTIMIZATION_CHANGE_FIELDS
    )
    blocking.extend(f"field_update_forbidden:{name}" for name in forbidden_fields)
    proposed_title = str(changes.get("title", source.get("title", "")) or "").strip()
    if "title" in changes:
        current_title = str(source.get("title") or "").strip()
        length = len(proposed_title)
        if length > 80:
            blocking.append("title_exceeds_80_characters")
        elif length < 60:
            blocking.append("title_below_60_characters")
        elif length < 70:
            warnings.append("title_below_70_character_target")
        if len(current_title) >= 70 and length < 70:
            blocking.append("title_regresses_below_70_characters")
        elif len(current_title) < 70 and length < len(current_title):
            blocking.append("title_shortens_subtarget_title")
        if (
            _informative_title_tokens(current_title)
            and _informative_title_tokens(current_title) == _informative_title_tokens(proposed_title)
        ):
            blocking.append("title_change_is_cosmetic_only")
        new_mass_tokens = {
            _fold_text(match.group(0)) for match in _TITLE_MASS_RE.finditer(proposed_title)
        } - {
            _fold_text(match.group(0)) for match in _TITLE_MASS_RE.finditer(current_title)
        }
        if new_mass_tokens and not _LOAD_QUALIFIER_RE.search(_fold_text(proposed_title)):
            blocking.append("title_adds_unqualified_mass_value")
        removed_measurements = (
            {_normalize_measurement(match.group(0)) for match in _TITLE_MEASUREMENT_RE.finditer(current_title)}
            - {_normalize_measurement(match.group(0)) for match in _TITLE_MEASUREMENT_RE.finditer(proposed_title)}
        )
        if removed_measurements:
            blocking.append(
                "title_removes_existing_measurement:" + ",".join(sorted(removed_measurements))
            )
        current_folded_title = _fold_text(current_title)
        proposed_folded_title = _fold_text(proposed_title)
        for term in sorted(_PROTECTED_TITLE_FACT_TERMS):
            if (
                re.search(rf"\b{re.escape(term)}\b", current_folded_title)
                and term not in proposed_folded_title
            ):
                blocking.append(f"title_removes_material_or_compatibility:{term}")
        for brand in _source_brands(source.get("aspects")):
            if _contains_title_phrase(current_title, brand) and not _contains_title_phrase(
                proposed_title, brand
            ):
                blocking.append(f"title_removes_existing_brand:{brand}")
    category_id = str(changes.get("categoryId", source.get("categoryId", "")) or "").strip()
    if category is None or category.category_id != category_id:
        blocking.append("category_not_in_current_taxonomy")
    elif not category.leaf:
        blocking.append("category_is_not_a_leaf")
    elif category_id != str(source.get("categoryId") or "").strip():
        blocking.extend(category_semantic_errors(source, category))

    source_aspects = _aspect_values(source.get("aspects"))
    for name, values in source_aspects.items():
        if _fold_text(name) not in _COMMERCE_UNIT_TYPE_NAMES:
            continue
        for value in values:
            if _fold_text(value) not in _COUNT_UNIT_VALUES:
                warnings.append(f"commerce_unit_existing_requires_review:{name}:{value}")
    final_aspects = dict(source_aspects)
    changed_aspects = changes.get("aspects", {})
    if changed_aspects is not None and not isinstance(changed_aspects, Mapping):
        blocking.append("aspects_must_be_an_object")
        changed_aspects = {}
    for name, value in changed_aspects.items():
        if _fold_text(name) in _COMMERCE_UNIT_ASPECT_NAMES:
            blocking.append(f"commerce_unit_aspect_change_forbidden:{name}")
        normalized = _values(value)
        for entry in normalized:
            if _fold_text(entry) == "asb":
                blocking.append(f"aspect_value_suspected_typo:{name}:{entry}")
        if (
            _BOUND_ASPECT_NAME_RE.search(_fold_text(name))
            and any(_NUMERIC_RANGE_RE.search(_fold_text(entry)) for entry in normalized)
        ):
            blocking.append(f"bounded_aspect_contains_range:{name}")
        if normalized:
            final_aspects[str(name)] = normalized
        else:
            final_aspects.pop(str(name), None)

    if definitions is None:
        blocking.append("category_aspect_reference_missing")
    else:
        by_name = {definition.name.casefold(): definition for definition in definitions}
        final_by_fold = {name.casefold(): values for name, values in final_aspects.items()}
        for definition in definitions:
            values = final_by_fold.get(definition.name.casefold(), [])
            if definition.required and not values:
                blocking.append(f"required_aspect_missing:{definition.name}")
            if definition.cardinality == "SINGLE" and len(values) > 1:
                blocking.append(f"single_aspect_has_multiple_values:{definition.name}")
            for value in values:
                if len(value) > definition.max_length:
                    blocking.append(f"aspect_value_too_long:{definition.name}")
                if definition.mode == "SELECTION_ONLY" and value not in definition.allowed_values:
                    blocking.append(f"aspect_value_not_allowed:{definition.name}:{value}")
        for name in changed_aspects:
            if str(name).casefold() not in by_name:
                warnings.append(f"aspect_not_in_taxonomy:{name}")

    heater_source = SimpleNamespace(
        title=str(source.get("title") or ""),
        description=str(source.get("descriptionHtml") or ""),
        facts=source_aspects,
    )
    if is_heater_product(heater_source):
        if category_id != HEATER_EBAY_CATEGORY_ID:
            blocking.append(f"heater_category_required:{HEATER_EBAY_CATEGORY_ID}")
        reference = vehicle_reference(proposed_title)
        if reference:
            blocking.append(f"heater_vehicle_reference_forbidden:title:{reference}")
        for name, values in final_aspects.items():
            for value in values:
                reference = vehicle_reference(value)
                if reference:
                    blocking.append(
                        f"heater_vehicle_reference_forbidden:aspect:{name}:{reference}"
                    )
    return {
        "blockingErrors": list(dict.fromkeys(blocking)),
        "warnings": list(dict.fromkeys(warnings)),
        "valid": not blocking,
    }


def category_semantic_errors(
    source: Mapping,
    category: CategoryCandidate,
) -> list[str]:
    """Return deterministic category regressions independent of the LLM."""

    title = _fold_text(source.get("title"))
    description = _fold_text(source.get("descriptionHtml"))
    folded_path = _fold_text(" > ".join(category.path))
    if (
        (_POWERED_TITLE_RE.search(title) or _POWERED_DESCRIPTION_RE.search(description))
        and any(term in folded_path for term in _HAND_TOOL_PATH_TERMS)
    ):
        return ["powered_product_cannot_move_to_hand_tools"]
    return []


def _aspect_values(value: object) -> dict[str, list[str]]:
    if not isinstance(value, Mapping):
        return {}
    return {
        str(name): normalized
        for name, raw in value.items()
        if str(name).strip() and (normalized := _values(raw))
    }


def _values(value: object) -> list[str]:
    raw_values = value if isinstance(value, (list, tuple)) else [value]
    return [str(item).strip() for item in raw_values if item is not None and str(item).strip()]


def _fold_text(value: object) -> str:
    normalized = unicodedata.normalize("NFKD", str(value or "").casefold())
    return "".join(character for character in normalized if not unicodedata.combining(character))


def _normalize_measurement(value: object) -> str:
    return re.sub(r"\s+", "", _fold_text(value)).replace(",", ".")


def _informative_title_tokens(value: object) -> Counter[str]:
    tokens = re.findall(r"[a-z0-9]+", _fold_text(value))
    return Counter(
        token for token in tokens
        if (len(token) > 2 or token.isdigit()) and token not in _TITLE_CONNECTORS
    )


def _source_brands(value: object) -> tuple[str, ...]:
    if not isinstance(value, Mapping):
        return ()
    brands = []
    for name, raw in value.items():
        if _fold_text(name) not in _BRAND_ASPECT_NAMES:
            continue
        for brand in _values(raw):
            if _fold_text(brand) not in _GENERIC_BRANDS and brand not in brands:
                brands.append(brand)
    return tuple(brands)


def _contains_title_phrase(title: str, phrase: str) -> bool:
    title_tokens = re.findall(r"[a-z0-9]+", _fold_text(title))
    phrase_tokens = re.findall(r"[a-z0-9]+", _fold_text(phrase))
    if not phrase_tokens:
        return False
    width = len(phrase_tokens)
    return any(title_tokens[index:index + width] == phrase_tokens for index in range(len(title_tokens)))
