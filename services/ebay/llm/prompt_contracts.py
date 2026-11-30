from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from projects.seller_workspace.services.ebay.listing.description_engine import description_template_prompt_addendum
from projects.seller_workspace.services.ebay.listing.dimension_facts import infer_dimension_facts
from projects.seller_workspace.services.ebay.listing.models import CategoryResolutionRequest, ListingPreparationRequest
from projects.seller_workspace.services.ebay.listing.heater_listing_policy import (
    HEATER_EBAY_CATEGORY_ID,
    heater_content_policy,
    is_heater_product,
)
from projects.seller_workspace.services.ebay.listing.product_identifiers import normalize_aspect_name

MODULE_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = MODULE_DIR.parents[2]
MAX_INLINE_ALLOWED_VALUES = 50


@dataclass(frozen=True)
class ListingPromptContract:
    """One identical structured contract usable by Chat or Responses API."""

    step: str
    schema_name: str
    instructions: str
    input_payload: dict[str, Any]
    response_schema: dict[str, Any]


def category_prompt_contract(request: CategoryResolutionRequest) -> ListingPromptContract:
    """Build the complete category-selection contract from cleaned product data."""

    contract = _contract(
        step="CATEGORY",
        schema_name="ebay_listing_category",
        instructions_name="category_v1.txt",
        schema_name_on_disk="category_response.schema.json",
        input_payload=request.to_dict(),
    )
    if not is_heater_product(request.source):
        return contract
    instructions = (
        f"{contract.instructions.rstrip()}\n\n"
        "MANDATORY SERVER CATEGORY POLICY\n"
        f"This product is already identified as a heater. Select category {HEATER_EBAY_CATEGORY_ID}. "
        "This category is final: refined_query must be null. Do not request a narrower category "
        "and do not reassess the category wording against vehicle-oriented supplier copy."
    )
    payload = dict(contract.input_payload)
    payload["category_policy"] = {
        "policy": "heater_category_v1",
        "required_category_id": HEATER_EBAY_CATEGORY_ID,
        "refined_query": None,
    }
    return ListingPromptContract(
        contract.step,
        contract.schema_name,
        instructions,
        payload,
        contract.response_schema,
    )


def listing_fields_prompt_contract(request: ListingPreparationRequest) -> ListingPromptContract:
    """Build the complete fields contract, including every eBay aspect definition."""

    input_payload = _compact_listing_input(request)
    input_payload["description_policy"] = {
        "llm_output": "none",
        "owner": "server_supplier_template",
    }
    input_payload["server_owned_fields"] = [
        "description",
        "images",
        "primary_image",
    ]
    input_payload["candidate_images"] = list(
        input_payload.get("candidate_images") or []
    )[:1]
    return _contract(
        step="FIELDS",
        schema_name="ebay_listing_core",
        instructions_name="listing_fields_core_v1.txt",
        schema_name_on_disk="listing_core_response.schema.json",
        input_payload=input_payload,
    )


def render_fields_correction_prompt(
    previous_json: dict[str, Any],
    issues: list[dict[str, Any]] | tuple[dict[str, Any], ...],
    *,
    original_prompt: str | None = None,
) -> str:
    """Ask the model to return a complete FIELDS JSON that fixes validator issues."""

    followup = (
        "VALIDATION FAILED. Fix the previous FIELDS JSON and return one complete "
        "corrected object.\n\n"
        "The JSON syntax is valid, but required fields or values are missing or invalid.\n\n"
        "ISSUES\n"
        f"{json.dumps(list(issues), ensure_ascii=False, indent=2)}\n\n"
        "PREVIOUS JSON\n"
        f"{json.dumps(previous_json, ensure_ascii=False, indent=2)}\n\n"
        "Keep every aspect name and order. Do not invent facts. "
        "If title_too_long, shorten the title to at most 80 Unicode characters "
        "using source-supported facts only. "
        "If an optional aspect value or evidence is unknown, use null, never an empty string. "
        "Do not return a CATEGORY object (no selected_category_id as the schema). "
        "STRICT OUTPUT: Return only the JSON object: exactly one RFC 8259 JSON "
        "object on one line. Use straight double quotes, no Markdown fences, "
        "and no commentary.\n"
    )
    return _with_original_prompt(original_prompt, followup)


def render_category_correction_prompt(
    previous_json: dict[str, Any],
    issues: list[dict[str, Any]] | tuple[dict[str, Any], ...],
    *,
    original_prompt: str | None = None,
) -> str:
    """Ask the model to return a complete CATEGORY JSON that fixes validator issues."""

    followup = (
        "VALIDATION FAILED. Fix the previous CATEGORY JSON and return one complete "
        "corrected object.\n\n"
        "The JSON syntax is valid, but required fields or values are missing or invalid.\n\n"
        "ISSUES\n"
        f"{json.dumps(list(issues), ensure_ascii=False, indent=2)}\n\n"
        "PREVIOUS JSON\n"
        f"{json.dumps(previous_json, ensure_ascii=False, indent=2)}\n\n"
        "selected_category_id must be one of the candidate IDs from the original prompt. "
        "Do not return a FIELDS object (no title, description, or aspects). "
        "STRICT OUTPUT: Return only the JSON object: exactly one RFC 8259 JSON "
        "object on one line with keys selected_category_id, reason, evidence, refined_query. "
        "Use straight double quotes, no Markdown fences, and no commentary.\n"
    )
    return _with_original_prompt(original_prompt, followup)


def render_wrong_schema_correction_prompt(
    previous_json: dict[str, Any],
    *,
    expected: str,
    original_prompt: str | None = None,
) -> str:
    """Ask the model to stop repeating the other step's JSON."""

    previous = json.dumps(previous_json, ensure_ascii=False, indent=2)
    if expected == "category":
        followup = (
            "WRONG JSON SCHEMA. The previous reply is not the CATEGORY object.\n"
            "Return only {selected_category_id, reason, evidence, refined_query}. "
            "Do not return title, description, aspects, images, or primary_image.\n\n"
            f"PREVIOUS JSON\n{previous}\n\n"
            "STRICT OUTPUT: Return only the JSON object: exactly one RFC 8259 JSON "
            "object on one line. Use straight double quotes, no Markdown fences, "
            "and no commentary.\n"
        )
    else:
        followup = (
            "WRONG JSON SCHEMA. The previous reply is a CATEGORY object, not the "
            "FIELDS object. Do not return selected_category_id.\n"
            "Return one complete FIELDS JSON object with exactly the keys title and "
            "aspects. The server owns description and images.\n\n"
            f"PREVIOUS JSON\n{previous}\n\n"
            "STRICT OUTPUT: Return only the JSON object: exactly one RFC 8259 JSON "
            "object on one line. Use straight double quotes, no Markdown fences, "
            "and no commentary.\n"
        )
    return _with_original_prompt(original_prompt, followup)


def _with_original_prompt(original_prompt: str | None, followup: str) -> str:
    if original_prompt and original_prompt.strip():
        return original_prompt.rstrip() + "\n\n---\n" + followup
    return followup


def primary_listing_image_url(input_payload: dict[str, Any]) -> str:
    """Return the first HTTPS candidate image used as the listing photo."""

    images = input_payload.get("candidate_images") or []
    if not isinstance(images, list):
        return ""
    for item in images:
        url = str(item or "").strip()
        if url.startswith("https://"):
            return url
    return ""


def render_chat_prompt(contract: ListingPromptContract) -> str:
    """Render a self-contained prompt a developer can paste into a Chat."""

    required_aspects = [
        aspect["name"] for aspect in contract.input_payload.get("aspects", []) if aspect.get("required") is True
    ]
    required_note = ""
    response_template = ""
    image_section = ""
    category_ids_section = ""
    if contract.step == "CATEGORY":
        candidate_ids = [
            str(candidate.get("category_id") or "").strip()
            for candidate in contract.input_payload.get("category_candidates", [])
            if str(candidate.get("category_id") or "").strip()
        ]
        category_ids_section = (
            "\nAVAILABLE EBAY CATEGORY IDS\n"
            "Copy exactly one ID from this list into selected_category_id. "
            "Never return selected_category_id as null.\n"
            f"{json.dumps(candidate_ids, ensure_ascii=False)}\n"
        )
    if contract.step == "FIELDS":
        required_note = (
            "\nREQUIRED EBAY ASPECT NAMES\n" + json.dumps(required_aspects, ensure_ascii=False, indent=2) + "\n"
        )
        response_template = (
            "\nMANDATORY RESPONSE TEMPLATE\n"
            "Copy this complete object, fill justified values, and keep value/evidence null "
            "for every unknown optional aspect. Do not remove, rename, reorder, or add an aspect.\n"
            f"{json.dumps(_listing_response_template(contract.input_payload), ensure_ascii=False, indent=2)}\n"
        )
        primary_image = primary_listing_image_url(contract.input_payload)
        if primary_image:
            image_section = (
                "\nMAIN PRODUCT IMAGE\n"
                f"URL: {primary_image}\n"
                f"![]({primary_image})\n"
                "If this product photo is visible (attached file or the URL above), "
                "use factual printed details only to improve the title when supported. "
                "Do not return an image URL and do not fill aspects from the image alone; "
                "aspect values and evidence remain sourced from the CLEANED SOURCE JSON.\n"
            )
        existing = contract.input_payload.get("existing_listing")
        if isinstance(existing, dict) and existing:
            image_section += (
                "\nCURRENT LIVE LISTING\n"
                "Start from these live eBay values. Keep them by default. Improve title "
                "and weak aspects only when the source supports a better factual value. "
                "The MANDATORY RESPONSE TEMPLATE is already pre-filled with the live title "
                "and aspect values. The server owns description and images.\n"
                f"{json.dumps(existing, ensure_ascii=False, indent=2, sort_keys=True)}\n"
            )
    return (
        f"EBAY LISTING WORKFLOW - {contract.step}\n\n"
        "INSTRUCTIONS\n"
        f"{contract.instructions.strip()}\n"
        f"{required_note}\n"
        "CLEANED SOURCE AND EBAY CONTEXT (JSON)\n"
        f"{json.dumps(contract.input_payload, ensure_ascii=False, indent=2, sort_keys=True)}\n"
        f"{category_ids_section}"
        f"{image_section}\n"
        "EXPECTED RESPONSE JSON SCHEMA\n"
        f"{json.dumps(contract.response_schema, ensure_ascii=False, indent=2, sort_keys=True)}\n\n"
        f"{response_template}\n"
        "STRICT OUTPUT: Return only the JSON object: exactly one RFC 8259 JSON object on one line. "
        "Use straight double quotes, escape quotes inside strings, use no trailing commas, "
        "Markdown fences, comments, smart quotes, or commentary.\n"
        "JSON SELF-CHECK: Before sending, parse your own output with a standard JSON parser. "
        "A title such as VEVOR 5\" IPS must appear as \"VEVOR 5\\\" IPS\" "
        "(the inch mark is backslash-quote). Unescaped quotes, newlines inside keys, "
        "or trailing commas make the output invalid. If parsing fails, fix it and parse again "
        "        until it succeeds, then send only that valid object.\n"
    )


def _regeneration_prompt_addendum(template_name: str) -> str:
    return (
        "REGENERATE EXISTING LISTING\n"
        "This is an update of a live eBay listing, not a new listing.\n"
        "Keep the current category.\n"
        "DEFAULT VALUES: copy the pre-filled MANDATORY RESPONSE TEMPLATE and CURRENT "
        "LIVE LISTING. Keep each live title and aspect value unless the cleaned source "
        "contradicts it or supplies a clearer, more complete, Taxonomy-allowed value.\n"
        "TITLE: the title must sell and make shoppers click. Keep accurate facts, but "
        "rewrite a dull catalogue title. Front-load the product type and the strongest "
        "buyer benefit (size, capacity, quantity, material, use). Use the marketplace "
        "language. At most 80 characters. Do not invent facts.\n"
        "ASPECTS: keep live values that remain accurate. Evidence for a kept live "
        "value may be that live value as it appears in CURRENT LIVE LISTING; otherwise "
        "use a contiguous excerpt from the cleaned source.\n"
        "Never invent facts. Do not return description or images; the server reconstructs "
        f"them from the supplier capture with template {template_name or 'none'}."
    )


def _live_aspect_values(existing: dict[str, Any] | None) -> dict[str, str]:
    values: dict[str, str] = {}
    if not isinstance(existing, dict):
        return values
    for item in existing.get("aspects") or []:
        if not isinstance(item, dict):
            continue
        name = normalize_aspect_name(str(item.get("name") or ""))
        value = str(item.get("value") or "").strip()
        if name and value:
            values[name] = value
    return values


def _listing_response_template(input_payload: dict[str, Any]) -> dict[str, Any]:
    images = list(input_payload.get("candidate_images", []))
    existing = input_payload.get("existing_listing")
    live_title = ""
    live_values = {}
    if isinstance(existing, dict) and existing:
        live_title = str(existing.get("title") or "").strip()[:80]
        live_values = _live_aspect_values(existing)
    aspects = []
    for aspect in input_payload.get("aspects", []):
        name = str(aspect["name"])
        live_value = live_values.get(normalize_aspect_name(name))
        aspects.append(
            {
                "name": name,
                "value": live_value or None,
                "evidence": live_value or None,
            }
        )
    result = {
        "title": live_title,
        "aspects": aspects,
    }
    if input_payload.get("description_policy", {}).get("llm_output") != "none":
        result.update(
            description="",
            images=images,
            primary_image=images[0] if images else "",
        )
    return result


def _contract(
    *,
    step: str,
    schema_name: str,
    instructions_name: str,
    schema_name_on_disk: str,
    input_payload: dict[str, Any],
) -> ListingPromptContract:
    instructions = (MODULE_DIR / "prompts" / instructions_name).read_text(encoding="utf-8")
    if step == "FIELDS":
        template = str(input_payload.get("description_policy", {}).get("template") or "none")
        marketplace_id = str(input_payload.get("marketplace_id") or "")
        image_count = len(input_payload.get("candidate_images") or [])
        description_owned_by_server = (
            input_payload.get("description_policy", {}).get("llm_output") == "none"
        )
        extra = (
            ""
            if description_owned_by_server
            else description_template_prompt_addendum(template, marketplace_id, image_count)
        )
        if input_payload.get("purpose") == "regenerate" or input_payload.get("existing_listing"):
            extra = _regeneration_prompt_addendum(template) + (("\n\n" + extra) if extra else "")
        content_policy = input_payload.get("content_policy")
        if isinstance(content_policy, dict) and str(content_policy.get("instruction") or "").strip():
            policy_instruction = (
                "MANDATORY PRODUCT CONTENT POLICY\n"
                + str(content_policy["instruction"]).strip()
            )
            extra = policy_instruction + (("\n\n" + extra) if extra else "")
        if extra:
            instructions = f"{instructions.rstrip()}\n\n{extra}"
    schema = json.loads((PROJECT_ROOT / "contracts" / "ebay_listing" / schema_name_on_disk).read_text(encoding="utf-8"))
    return ListingPromptContract(step, schema_name, instructions, input_payload, schema)


def _compact_listing_input(request: ListingPreparationRequest) -> dict[str, Any]:
    """Keep large Taxonomy enumerations server-side and expose source matches."""

    payload = request.to_dict()
    if is_heater_product(request.source):
        payload["content_policy"] = heater_content_policy()
    source = payload["source"]
    existing = payload.get("existing_listing")
    if isinstance(existing, dict) and existing:
        existing = dict(existing)
        existing.pop("description", None)
        existing.pop("images", None)
        payload["existing_listing"] = existing
    source["images"] = list(source.get("images") or [])[:1]
    source["videos"] = []
    inferred = infer_dimension_facts(source.get("title"), source.get("description"))
    if inferred:
        payload["inferred_dimension_facts"] = inferred
        facts = dict(source.get("facts") or {})
        for key, value in inferred.items():
            facts.setdefault(key, value)
        source["facts"] = facts
    source_text = json.dumps(payload["source"], ensure_ascii=False, sort_keys=True)
    existing_text = json.dumps(existing or {}, ensure_ascii=False, sort_keys=True)
    for aspect in payload["aspects"]:
        allowed_values = aspect["allowed_values"]
        if aspect["required"] or len(allowed_values) <= MAX_INLINE_ALLOWED_VALUES:
            continue
        source_matches = [
            value
            for value in allowed_values
            if _phrase_in_source(value, source_text) or _phrase_in_source(value, existing_text)
        ]
        aspect["allowed_values"] = source_matches
        aspect["allowed_values_total"] = len(allowed_values)
        aspect["allowed_values_omitted_from_prompt"] = len(allowed_values) - len(source_matches)
        aspect["large_enumeration_policy"] = (
            "Use one of the source-matched allowed_values above; return null when none is justified. "
            "The complete eBay enumeration remains server-side for deterministic validation."
        )
    return payload


def _phrase_in_source(value: str, source_text: str) -> bool:
    value_words = _normalized_words(value)
    if not value_words:
        return False
    source_words = _normalized_words(source_text)
    pattern = r"(?:^|\s)" + r"\s+".join(re.escape(word) for word in value_words) + r"(?:$|\s)"
    return re.search(pattern, " ".join(source_words)) is not None


def _normalized_words(value: str) -> list[str]:
    folded = unicodedata.normalize("NFKD", value.casefold())
    ascii_text = "".join(character for character in folded if not unicodedata.combining(character))
    return re.findall(r"[a-z0-9]+", ascii_text)
