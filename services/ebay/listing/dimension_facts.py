from __future__ import annotations

import re

from projects.seller_workspace.services.ebay.listing.product_identifiers import normalize_aspect_name

_DIMENSION_TRIPLET = re.compile(
    r"(?<![0-9])(\d+(?:[.,]\d+)?)\s*[x×]\s*(\d+(?:[.,]\d+)?)\s*[x×]\s*(\d+(?:[.,]\d+)?)\s*(mm|cm|m|in|zoll)?",
    re.IGNORECASE,
)

LENGTH_FACT_ALIASES = frozenset({"lange", "length", "longueur", "lang"})
WIDTH_FACT_ALIASES = frozenset({"breite", "width", "largeur"})
HEIGHT_FACT_ALIASES = frozenset({"hohe", "height", "hauteur", "starke", "thickness"})


def infer_dimension_facts(*texts: object) -> dict[str, str]:
    """Parse a title like ``2032 x 1372 x 89 mm`` into Länge / Breite / Höhe."""

    blob = " ".join(str(text) for text in texts if text)
    match = _DIMENSION_TRIPLET.search(blob)
    if not match:
        return {}
    unit = (match.group(4) or "").strip()

    def formatted(raw: str) -> str:
        return f"{raw} {unit}".strip() if unit else raw

    return {
        "Länge": formatted(match.group(1)),
        "Breite": formatted(match.group(2)),
        "Höhe": formatted(match.group(3)),
    }


def dimension_aliases_for(name: str) -> frozenset[str]:
    wanted = normalize_aspect_name(name)
    if wanted in LENGTH_FACT_ALIASES:
        return LENGTH_FACT_ALIASES
    if wanted in WIDTH_FACT_ALIASES:
        return WIDTH_FACT_ALIASES
    if wanted in HEIGHT_FACT_ALIASES:
        return HEIGHT_FACT_ALIASES
    return frozenset()
