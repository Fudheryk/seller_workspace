from __future__ import annotations

import json
from collections.abc import Mapping

from projects.seller_workspace.services.ebay.listing.heater_listing_policy import (
    heater_content_policy,
)
from projects.seller_workspace.services.ebay.listing_audit_export import html_to_audit_text
from projects.seller_workspace.services.ebay.listing.optimization_validation import (
    category_semantic_errors,
)


def build_category_title_prompt(batch: dict, taxonomy, *, candidate_limit: int = 20) -> str:
    """Build the first compact pass: title and leaf-category decision only."""

    items = []
    for item in batch.get("items") or []:
        source = item.get("source") if isinstance(item, dict) else None
        if not isinstance(source, dict):
            continue
        title = str(source.get("title") or "").strip()
        analysis_kind = str(item.get("analysisKind") or "FULL_ANALYSIS")
        marketplace_id = str(source.get("marketplaceId") or "").strip()
        evidence_limit = 1100 if analysis_kind == "COMPACT_REVIEW" else 1800
        description_evidence = html_to_audit_text(source.get("descriptionHtml"))[:evidence_limit]
        supplier_heading = description_evidence.splitlines()[0].strip() if description_evidence else ""
        current_id = str(source.get("categoryId") or "")
        candidates = _local_candidates_for_source(
            source, taxonomy, description_evidence, supplier_heading, candidate_limit
        )
        items.append({
            "ebayId": str(source.get("ebayId") or item.get("ebayId") or ""),
            "title": title,
            "currentCategoryId": current_id,
            "currentCategoryName": str(source.get("categoryName") or ""),
            "descriptionEvidence": description_evidence,
            "currentAspects": source.get("aspects") or {},
            "categoryNavigation": _category_navigation_payload(candidates, current_id),
            "analysisKind": analysis_kind,
            "selectionReason": str(item.get("selectionReason") or "FULL"),
            "changedScopes": list(item.get("changedScopes") or ["all"]),
        })
    contract = {
        "items": [{
            "ebayId": "...",
            "changes": {"title": "70-80 characters", "categoryId": "leaf ID"},
            "validation": {"reason": "...", "evidence": ["..."]},
        }]
    }
    return (
        "Audit an existing eBay batch. Every item belongs to the same current marketplace and "
        "category. Category candidates were retrieved from the complete local marketplace tree; "
        "no per-listing eBay suggestion call was used. Return only one RFC 8259 JSON object, no Markdown.\n\n"
        "PASS 1 - TITLE AND CATEGORY ONLY\n"
        "Use analysisKind to control effort. COMPACT_REVIEW means the listing was optimized during "
        "its recent creation: verify it and change only a clear, evidenced defect; do not rewrite a "
        "good title merely to produce output. TARGETED_ANALYSIS means changedScopes identifies what "
        "changed since the last terminal review: inspect those scopes first while still rejecting an "
        "obvious unsafe title/category. FULL_ANALYSIS performs the complete audit.\n"
        "For every item, improve the title only when the replacement is measurably more useful than "
        "the current title: factual, seller-oriented, important search terms first, target 70-80 "
        "characters, never above 80, no generic filler, repetition, promotional claims, ALL CAPS, "
        "emoji or invented facts. Preserve an evidenced brand already present and preserve valuable "
        "existing facts such as product type, quantity, dimensions, capacity, power, material, "
        "compatibility and distinctive features unless the evidence proves them inaccurate or the "
        "replacement is more precise. Never shorten a current title of 70-80 characters below 70. "
        "Do not add a bare product mass such as `13.6 kg` to a title. A weight may be added only "
        "when it is a useful load/capacity fact and the title explicitly labels it (for example "
        "`13,6 kg Tragkraft`), so it cannot be confused with the product's own weight. "
        "Preserve every useful quantified measurement already present in the title (working width, "
        "dimensions, capacity, power, voltage, speed and load); do not trade one existing measurement "
        "for a different secondary measurement merely to rewrite the title. "
        "Likewise preserve every evidenced material or compatible work surface already named in "
        "the title, such as concrete, brick, tile, steel, wood or their local-language equivalents. "
        "When the current title is below 70, do not make it shorter. A factual 60-69 character title "
        "is acceptable only when the current title is also below 70 and evidence cannot safely "
        "support more. Punctuation, word-order, connector or equivalent-synonym-only rewrites are "
        "not improvements: omit `title` from changes in those cases. If the current title is already "
        "stronger or equally informative, preserve it exactly by omitting `title`. A category change "
        "does not require a title change. Choose the most precise leaf "
        "category by navigating categoryNavigation level by level from a top-level branch to one of "
        "its children, with backtracking when a branch becomes less appropriate. categoryId appears "
        "only on selectable leaf nodes. Keep the current category when no visited leaf is demonstrably "
        "better. localScore is retrieval evidence, not proof of correctness. Never invent an ID and "
        "never choose an ID outside categoryNavigation. Never move a powered, electric, battery, "
        "pneumatic or hot-air product into a Hand tools/Handwerkzeuge/Outils à main branch.\n"
        "Do not return aspects in this pass. Never return description, images, price, quantity, "
        "delivery, returns, ads or policies. Description is read-only evidence.\n"
        f"Server heater policy: {json.dumps(heater_content_policy(), ensure_ascii=False)}\n\n"
        f"EXPECTED SHAPE\n{json.dumps(contract, ensure_ascii=False)}\n\n"
        "Include every ebayId exactly once and in the supplied order. `changes` contains only actual "
        "title/category differences and may be empty. Before returning a changed title, compare it "
        "against the current title and confirm in validation.reason what concrete search term or "
        "corrected fact was gained without losing useful information.\n\n"
        f"BATCH\n{json.dumps(items, ensure_ascii=False, separators=(',', ':'))}"
    )


def build_aspect_prompt(batch: dict, preliminary: Mapping, taxonomy) -> str:
    """Build pass two only for the target categories selected during pass one."""

    raw_items = preliminary.get("items") if isinstance(preliminary, Mapping) else None
    if not isinstance(raw_items, list):
        raise ValueError("first-pass response must contain an items array")
    by_id = {
        str(item.get("ebayId") or "").strip(): item
        for item in raw_items if isinstance(item, Mapping)
    }
    expected = [str(item.get("ebayId") or "") for item in batch.get("items") or []]
    if set(by_id) != set(expected) or "" in by_id:
        raise ValueError("first-pass response must cover every claimed ebayId exactly once")
    prompt_items = []
    category_references: dict[str, dict] = {}
    for claimed in batch.get("items") or []:
        source = claimed["source"]
        ebay_id = str(claimed["ebayId"])
        first = by_id[ebay_id]
        changes = first.get("changes") or {}
        if not isinstance(changes, Mapping):
            raise ValueError("first-pass changes must be an object")
        forbidden = set(changes) - {"title", "categoryId"}
        if forbidden:
            raise ValueError("first pass contains forbidden fields: " + ", ".join(sorted(forbidden)))
        marketplace_id = str(source.get("marketplaceId") or "")
        changes = dict(changes)
        category_id = str(changes.get("categoryId", source.get("categoryId", "")) or "")
        description_evidence = html_to_audit_text(source.get("descriptionHtml"))[:2500]
        supplier_heading = description_evidence.splitlines()[0].strip() if description_evidence else ""
        allowed = _local_candidates_for_source(
            source, taxonomy, description_evidence, supplier_heading, 20
        )
        by_category_id = {match.category.category_id: match.category for match in allowed}
        category = by_category_id.get(category_id)
        if category is None:
            raise ValueError(
                f"first-pass category {category_id} was not in the server candidate set for {ebay_id}"
            )
        category_guard = category_semantic_errors(source, category)
        if category_guard and category_id != str(source.get("categoryId") or ""):
            # Do not stop a long campaign because of one unsafe AI category.
            # Preserve the current category before requesting its aspects; the
            # final server validator applies the same rule as defence in depth.
            changes.pop("categoryId", None)
            category_id = str(source.get("categoryId") or "")
            category = by_category_id.get(category_id)
            if category is None:
                raise ValueError(
                    f"current category {category_id} was not in the server candidate set for {ebay_id}"
                )
        definitions = taxonomy.get_or_refresh_category_aspects(marketplace_id, category_id)
        category_references.setdefault(category_id, {
            "targetCategory": {
                "categoryId": category.category_id,
                "name": category.name,
                "path": list(category.path),
            },
            "aspectDefinitions": [_aspect_payload(definition, {}) for definition in definitions],
        })
        prompt_items.append({
            "ebayId": ebay_id,
            "firstPassChanges": dict(changes),
            "targetCategoryId": category.category_id,
            "currentAspects": source.get("aspects") or {},
            "descriptionEvidence": html_to_audit_text(source.get("descriptionHtml"))[:3000],
            "analysisKind": str(claimed.get("analysisKind") or "FULL_ANALYSIS"),
            "selectionReason": str(claimed.get("selectionReason") or "FULL"),
            "changedScopes": list(claimed.get("changedScopes") or ["all"]),
            **({"serverCategoryGuard": category_guard} if category_guard else {}),
        })
    return (
        "Complete pass 2 of an existing eBay listing audit. Return only one RFC 8259 JSON object, "
        "no Markdown.\n\n"
        "For every item, preserve the server-sanitized firstPassChanges exactly, then add an "
        "`aspects` object containing "
        "only actual aspect changes needed for the target category. Fill every evidenced required "
        "aspect and as many evidenced optional aspects as possible. Preserve correct current values. "
        "For COMPACT_REVIEW, prefer no aspect change unless a required value is missing or a current "
        "value is demonstrably wrong. For TARGETED_ANALYSIS, prioritize changedScopes; do not churn "
        "unrelated correct values. "
        "Read the applicable definitions once from categoryReferences[targetCategoryId]. "
        "IMPORTANT: an aspect present in `changes.aspects` replaces that aspect on eBay; it is not "
        "an append operation. Therefore return its complete final value array, including every "
        "correct current value plus any evidenced additions. Omit the aspect entirely when its final "
        "values are unchanged. For cardinality MULTI, return one atomic value per array entry; never "
        "join several values with commas or semicolons. If a current MULTI value is a combined text, "
        "split its evidenced parts into separate final entries. Every entry must respect maxLength. "
        "For SELECTION_ONLY use an exact allowed value. Never guess.\n"
        "Never add or modify commerce unit metadata such as `Anzahl der Einheiten`/`Maßeinheit`, "
        "`Nombre d'unités`/`Unité de mesure`, or `Unit Quantity`/`Unit Type`. These fields describe "
        "the commercial selling unit, not physical weight, volume, capacity, dimensions, pack "
        "components or the number of parts in one product. Preserve an existing value unchanged "
        "and omit these fields from changes.\n"
        "A maximum/minimum aspect contains one boundary, not the whole operating range. For example, "
        "keep `Maximale Betriebstemperatur: 50 °C`; never replace it with `0-50 °C`. Put no range "
        "inside an aspect whose name means maximum or minimum.\n"
        "Do not copy an apparent supplier typo into a new aspect. In particular, `ASB` is not an "
        "acceptable normalization of the standard material `ABS`; omit the uncertain addition.\n"
        "A material aspect describes the main product or its structural body. Do not infer the "
        "product material from a valve ball, screw, fastener, cable, coating or another isolated "
        "component. A product's own model number is not model compatibility: populate an aspect "
        "such as `Modellkompatibilität`/`Model Compatibility` only when the evidence names external "
        "models with which the product is compatible.\n"
        "When no aspect needs a change, omit `aspects` from changes; do not emit an empty aspects "
        "object merely to satisfy the output example. `changes` may therefore be empty or may "
        "contain only the preserved title/category decision from pass 1.\n"
        "The only keys allowed in changes are title, categoryId and aspects. Never return or modify "
        "description, images, price, quantity, delivery, returns, ads or policies. Description is "
        "read-only evidence. Never nest another `changes` object inside `changes`, including an "
        "empty one. Include every ebayId once and in order.\n"
        "OUTPUT: {\"items\":[{\"ebayId\":\"...\",\"changes\":{\"title\":\"...\","
        "\"categoryId\":\"...\",\"aspects\":{\"Name\":[\"Value\"]}},"
        "\"validation\":{\"reason\":\"...\",\"evidence\":[\"...\"]}}]}\n\n"
        f"BATCH\n{json.dumps({'categoryReferences': category_references, 'items': prompt_items}, ensure_ascii=False, separators=(',', ':'))}"
    )


def validate_proposal_category_choices(
    batch: dict,
    proposals: list[Mapping],
    taxonomy,
    *,
    candidate_limit: int = 20,
) -> None:
    """Reject a final category that was not offered by the local retriever."""

    proposal_by_id = {
        str(value.get("ebayId") or ""): value
        for value in proposals if isinstance(value, Mapping)
    }
    for claimed in batch.get("items") or []:
        source = claimed.get("source") if isinstance(claimed, Mapping) else None
        if not isinstance(source, Mapping):
            continue
        ebay_id = str(claimed.get("ebayId") or source.get("ebayId") or "")
        proposal = proposal_by_id.get(ebay_id)
        if proposal is None:
            continue
        changes = proposal.get("changes") or {}
        if not isinstance(changes, Mapping):
            continue
        category_id = str(changes.get("categoryId", source.get("categoryId", "")) or "")
        description_evidence = html_to_audit_text(source.get("descriptionHtml"))[:2500]
        supplier_heading = description_evidence.splitlines()[0].strip() if description_evidence else ""
        allowed = _local_candidates_for_source(
            source, taxonomy, description_evidence, supplier_heading, candidate_limit
        )
        allowed_ids = {match.category.category_id for match in allowed}
        if category_id not in allowed_ids:
            raise ValueError(
                f"proposal category {category_id} was not in the server candidate set for {ebay_id}"
            )


def _aspect_payload(definition, source: Mapping) -> dict:
    allowed = list(definition.allowed_values)
    current = source.get("aspects") if isinstance(source.get("aspects"), Mapping) else {}
    current_value = next(
        (value for name, value in current.items() if str(name).casefold() == definition.name.casefold()),
        None,
    )
    payload = {
        "name": definition.name,
        "required": definition.required,
        "mode": definition.mode,
        "cardinality": definition.cardinality,
        "dataType": definition.data_type,
        "maxLength": definition.max_length,
    }
    if _is_commerce_unit_aspect(definition.name):
        payload["optimizationPolicy"] = "PRESERVE_ONLY_DO_NOT_ADD_OR_CHANGE"
    if len(allowed) <= 100:
        payload["allowedValues"] = allowed
    else:
        payload["allowedValuesOmitted"] = len(allowed)
        payload["instruction"] = "Preserve the current value; do not propose a new value from memory."
        if current_value is not None:
            payload["currentValue"] = current_value
    return payload


def _is_commerce_unit_aspect(name: object) -> bool:
    folded = str(name or "").casefold().strip()
    return folded in {
        "anzahl der einheiten", "maßeinheit", "masseinheit", "nombre d'unités", "nombre d’unites",
        "nombre d’unités", "quantité unitaire", "unité de mesure", "unite de mesure",
        "unit quantity", "unit type",
    }


def _category_navigation_payload(candidates, current_category_id: str) -> list[dict]:
    """Factor ranked leaf paths into a compact level-by-level navigation tree."""

    roots: list[dict] = []
    for rank, match in enumerate(candidates, start=1):
        path = [str(value).strip() for value in match.category.path if str(value).strip()]
        if path and path[0].casefold() == "root":
            path = path[1:]
        if not path:
            path = [match.category.name]
        children = roots
        node = None
        for level, name in enumerate(path, start=1):
            node = next((value for value in children if value["name"] == name), None)
            if node is None:
                node = {"level": level, "name": name, "children": []}
                children.append(node)
            children = node["children"]
        if node is None:
            continue
        node.update({
            "categoryId": match.category.category_id,
            "rank": rank,
            "localScore": match.score,
            "matchedTerms": list(match.matched_terms[:6]),
            "current": match.category.category_id == current_category_id,
        })
        node.pop("children", None)
    return roots


def _local_candidates_for_source(
    source: Mapping,
    taxonomy,
    description_evidence: str,
    supplier_heading: str,
    candidate_limit: int,
):
    raw_aspects = source.get("aspects")
    aspect_values = []
    if isinstance(raw_aspects, Mapping):
        for value in raw_aspects.values():
            values = value if isinstance(value, (list, tuple)) else (value,)
            aspect_values.extend(str(item) for item in values if item is not None)
    return taxonomy.get_local_category_candidates(
        str(source.get("marketplaceId") or ""),
        title=str(source.get("title") or ""),
        supplier_heading=supplier_heading,
        description=description_evidence[:1800],
        aspect_values=tuple(aspect_values),
        current_category_id=str(source.get("categoryId") or ""),
        limit=candidate_limit,
    )
