from __future__ import annotations

from typing import Any, Mapping


def refresh_capture_would_degrade(
    existing_raw: Mapping[str, Any],
    existing_canonical: Mapping[str, Any],
    incoming_raw: Mapping[str, Any],
    incoming_canonical: Mapping[str, Any],
) -> bool:
    """Return True when a browser refresh lost previously captured product data.

    Dynamic supplier pages can briefly expose their shell (title and gallery)
    before price, attributes and description are hydrated. Such a shell must
    not replace the richer evidence used by an in-progress regeneration.
    """

    regressions = 0
    if _has_price(existing_raw) and not _has_price(incoming_raw):
        regressions += 1
    if _text_size(existing_canonical.get("description")) >= 200 and (
        _text_size(incoming_canonical.get("description")) < 100
    ):
        regressions += 1
    if _mapping_size(existing_canonical.get("facts")) >= 3 and (
        _mapping_size(incoming_canonical.get("facts")) <= 1
    ):
        regressions += 1
    existing_supplier_content = max(
        _supplier_content_size(existing_raw),
        _supplier_content_size(existing_canonical),
    )
    if existing_supplier_content >= 2 and _supplier_content_size(incoming_raw) == 0:
        regressions += 1
    return regressions >= 2


def _has_price(payload: Mapping[str, Any]) -> bool:
    value = payload.get("source_price")
    if isinstance(value, bool):
        return False
    try:
        return float(value) > 0
    except (TypeError, ValueError):
        return False


def _text_size(value: Any) -> int:
    return len(value.strip()) if isinstance(value, str) else 0


def _mapping_size(value: Any) -> int:
    return len(value) if isinstance(value, Mapping) else 0


def _supplier_content_size(payload: Mapping[str, Any]) -> int:
    layout = payload.get("supplier_layout")
    if not isinstance(layout, Mapping):
        return 0
    blocks = layout.get("blocks")
    specs = layout.get("specs")
    return (len(blocks) if isinstance(blocks, list) else 0) + (
        len(specs) if isinstance(specs, list) else 0
    )
