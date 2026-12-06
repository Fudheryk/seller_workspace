from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import replace


HEATER_EBAY_CATEGORY_ID = "20613"


def _fold(value: object) -> str:
    normalized = unicodedata.normalize("NFKD", str(value or "").casefold())
    ascii_text = "".join(character for character in normalized if not unicodedata.combining(character))
    return re.sub(r"[^a-z0-9]+", " ", ascii_text).strip()


_HEATER_PATTERNS = tuple(
    re.compile(pattern)
    for pattern in (
        r"\bchauffage(?:s)?\b",
        r"\brechauffeur(?:s)?\b",
        r"\bheater(?:s)?\b",
        r"\bair heating\b",
        r"\bheizgerat(?:e|en|es)?\b",
        r"\b[a-z0-9]*heizung(?:en)?\b",
        r"\b[a-z0-9]*lufterhitzer\b",
    )
)

_NON_SPACE_HEATER_IDENTITY_PATTERNS = tuple(
    re.compile(pattern)
    for pattern in (
        r"\bheisswasser(?:spender|bereiter)\b",
        r"\bwasserspender\b",
        r"\bwasserkocher\b",
        r"\bdurchlauferhitzer\b",
        r"\bchauffe eau\b",
        r"\bdistributeur d eau chaude\b",
        r"\bbouilloire\b",
        r"\bhot water (?:dispenser|boiler)\b",
        r"\bwater (?:dispenser|boiler|heater)\b",
        r"\bkettle\b",
    )
)


_VEHICLE_PATTERNS = tuple(
    (label, re.compile(pattern))
    for label, pattern in (
        ("vehicle", r"\bvehicles?\b"),
        (
            "car",
            r"\bcars\b|\bcar (?:air|heater|heating|use|installation)\b|\bfor (?:a |the )?car\b",
        ),
        ("automotive", r"\bautomotive\b"),
        ("automobile", r"\bautomobiles?\b"),
        ("truck", r"\btrucks?\b"),
        ("van", r"\bvans?\b"),
        ("bus", r"\bbuses?\b"),
        ("coach", r"\bcoaches?\b"),
        ("RV", r"\brvs?\b"),
        ("SUV", r"\bsuvs?\b"),
        ("motorhome", r"\bmotorhomes?\b"),
        ("campervan", r"\bcampervans?\b"),
        ("camper", r"\bcampers?\b"),
        ("caravan", r"\bcaravans?\b"),
        ("trailer", r"\btrailers?\b"),
        ("tractor", r"\btractors?\b"),
        ("cab", r"\bcabs?\b"),
        ("boat", r"\bboats?\b"),
        ("ship", r"\bships?\b"),
        ("excavator", r"\bexcavators?\b"),
        ("driving", r"\bdriving\b"),
        ("parking heater", r"\bparking heaters?\b"),
        ("véhicule", r"\bvehicules?\b"),
        ("voiture", r"\bvoitures?\b"),
        ("automobile", r"\bautomobiles?\b"),
        ("camion", r"\bcamions?\b"),
        ("fourgon", r"\bfourgons?\b"),
        ("utilitaire", r"\butilitaires?\b"),
        ("camping-car", r"\bcamping cars?\b"),
        ("camping-car", r"\bcampingcars?\b"),
        ("caravane", r"\bcaravanes?\b"),
        ("bateau", r"\bbateaux?\b"),
        ("excavatrice", r"\bexcavatrices?\b"),
        ("chauffage de stationnement", r"\bchauffages? de stationnement\b"),
        ("fahrzeug", r"\b[a-z0-9]*fahrzeuge?[a-z0-9]*\b"),
        ("auto", r"\bautos?\b"),
        ("PKW", r"\bpkw\b"),
        ("LKW", r"\blkw\b"),
        ("Kfz", r"\bkfz\b"),
        ("kraftfahrzeug", r"\b[a-z0-9]*kraftfahrzeuge?[a-z0-9]*\b"),
        ("wohnmobil", r"\b[a-z0-9]*wohnmobile?[a-z0-9]*\b"),
        ("wohnwagen", r"\b[a-z0-9]*wohnwagen[a-z0-9]*\b"),
        ("Standheizung", r"\bstandheizungen?\b"),
    )
)


def is_heater_product(source: object) -> bool:
    """Recognize heater supplier products from FR/DE/EN canonical content."""

    facts = getattr(source, "facts", {})
    fact_text = ""
    if isinstance(facts, Mapping):
        fact_text = " ".join(f"{key} {value}" for key, value in facts.items())
    identity_text = _fold(
        " ".join((str(getattr(source, "title", "") or ""), fact_text))
    )
    if any(pattern.search(identity_text) for pattern in _NON_SPACE_HEATER_IDENTITY_PATTERNS):
        return False
    if any(pattern.search(identity_text) for pattern in _HEATER_PATTERNS):
        return True
    # A single incidental use in the description (for example a pipe bender
    # advertised for central-heating pipes) does not make the product a heater.
    description_text = _fold(str(getattr(source, "description", "") or ""))
    occurrences = sum(
        len(pattern.findall(description_text)) for pattern in _HEATER_PATTERNS
    )
    return occurrences >= 2


def vehicle_reference(value: object) -> str | None:
    """Return the first prohibited FR/DE/EN vehicle reference, if any."""

    folded = _fold(value)
    for label, pattern in _VEHICLE_PATTERNS:
        if pattern.search(folded):
            return label
    return None


def remove_vehicle_sentences(value: object) -> str:
    """Keep vehicle-free supplier sentences without attempting unsafe rewrites."""

    text = str(value or "").strip()
    if not text or vehicle_reference(text) is None:
        return text
    sentences = re.split(r"(?<=[.!?])\s+|[\r\n]+", text)
    return " ".join(
        sentence.strip()
        for sentence in sentences
        if sentence.strip() and vehicle_reference(sentence) is None
    ).strip()


def sanitize_heater_supplier_layout(layout: object | None) -> dict | None:
    """Remove vehicle-oriented copy from a captured VEVOR layout."""

    if not isinstance(layout, dict):
        return None
    cleaned = deepcopy(layout)
    specs = []
    for row in cleaned.get("specs") or []:
        if not isinstance(row, dict):
            continue
        if vehicle_reference(row.get("name")) or vehicle_reference(row.get("value")):
            continue
        specs.append(row)
    cleaned["specs"] = specs

    blocks = []
    for block in cleaned.get("blocks") or []:
        if not isinstance(block, dict):
            continue
        kind = str(block.get("type") or "")
        if kind in {"heading", "paragraph"}:
            block["text"] = remove_vehicle_sentences(block.get("text"))
            if not block["text"]:
                continue
        elif kind == "video":
            block["caption"] = remove_vehicle_sentences(block.get("caption"))
        elif kind == "bullets":
            block["items"] = [
                text
                for item in block.get("items") or []
                if (text := remove_vehicle_sentences(item))
            ]
            if not block["items"]:
                continue
        elif kind in {"features", "slides"}:
            items = []
            for item in block.get("items") or []:
                if not isinstance(item, dict):
                    continue
                for key in ("title", "text", "label", "caption"):
                    if key in item:
                        item[key] = remove_vehicle_sentences(item.get(key))
                if any(value for key, value in item.items() if key != "type"):
                    items.append(item)
            block["items"] = items
            if not items:
                continue
        blocks.append(block)
    cleaned["blocks"] = blocks
    return cleaned


def heater_content_policy() -> dict[str, object]:
    """Prompt-safe, deterministic policy mirrored by server validation."""

    return {
        "policy": "heater_non_vehicle_v1",
        "required_category_id": HEATER_EBAY_CATEGORY_ID,
        "vehicle_references_forbidden": True,
        "applies_to": ["title", "description", "aspect_values"],
        "instruction": (
            "This is a standalone heater. Never mention, target, recommend, or imply any vehicle "
            "or vehicle type in the title, description, or aspect values. Rewrite source wording "
            "as generic product, heating, controls, or installation wording without inventing facts "
            "or adding an unsupported place of use."
        ),
    }


def enforce_heater_category_resolution(source: object, resolution: object):
    """Make the server-owned heater category final, regardless of LLM refinement."""

    if not is_heater_product(source):
        return resolution
    title = str(getattr(source, "title", "") or "").strip()
    evidence = " ".join(title.split()[:12]) or str(getattr(resolution, "evidence", "") or "").strip()
    return replace(
        resolution,
        selected_category_id=HEATER_EBAY_CATEGORY_ID,
        reason=f"Server heater policy requires eBay category {HEATER_EBAY_CATEGORY_ID}.",
        evidence=evidence,
        refined_query=None,
    )
