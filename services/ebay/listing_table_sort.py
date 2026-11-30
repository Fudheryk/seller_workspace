from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from functools import cmp_to_key
from typing import Any, Iterable


LISTING_SORT_COLUMNS = {
    "product",
    "marketplace",
    "cost",
    "markup",
    "price",
    "profit",
    "ads",
    "stock",
    "available",
    "unavailable",
    "status",
    "ebay_id",
}
LISTING_SORT_DIRECTIONS = {"asc", "desc"}

_NATURAL_PART = re.compile(r"(\d+(?:[.,]\d+)?)")


def sort_listing_payloads(
    listings: Iterable[dict[str, Any]],
    *,
    sort_by: str,
    direction: str,
) -> list[dict[str, Any]]:
    """Sort serialized listing rows while keeping missing values at the bottom."""

    if sort_by not in LISTING_SORT_COLUMNS:
        raise ValueError("unsupported sortBy")
    if direction not in LISTING_SORT_DIRECTIONS:
        raise ValueError("sortDirection must be asc or desc")

    rows = list(listings)

    def compare(left: dict[str, Any], right: dict[str, Any]) -> int:
        left_value = _sort_value(left, sort_by)
        right_value = _sort_value(right, sort_by)
        if left_value is None and right_value is None:
            result = 0
        elif left_value is None:
            return 1
        elif right_value is None:
            return -1
        else:
            result = (left_value > right_value) - (left_value < right_value)
        if result == 0:
            left_id = _decimal(left.get("ebayId")) or Decimal(0)
            right_id = _decimal(right.get("ebayId")) or Decimal(0)
            result = (left_id > right_id) - (left_id < right_id)
        return -result if direction == "desc" else result

    return sorted(rows, key=cmp_to_key(compare))


def _sort_value(listing: dict[str, Any], sort_by: str):
    if sort_by == "product":
        return _natural_text(listing.get("title") or (listing.get("source") or {}).get("title"))
    if sort_by == "marketplace":
        return _natural_text(listing.get("marketplaceId"))
    if sort_by == "cost":
        return _decimal((listing.get("sourceCost") or {}).get("value"))
    if sort_by == "markup":
        markup = listing.get("markup") or {}
        return _decimal(markup.get("value") or markup.get("editorValue") or markup.get("display"))
    if sort_by == "price":
        return _decimal(listing.get("targetPrice") or listing.get("currentPrice"))
    if sort_by == "profit":
        estimate = listing.get("profitEstimate") or {}
        return _decimal(estimate.get("value")) if estimate.get("available") else None
    if sort_by == "ads":
        return _decimal((listing.get("advertising") or {}).get("rate"))
    if sort_by == "stock":
        return _decimal(listing.get("availableQuantity"))
    if sort_by == "available":
        return _decimal(listing.get("availableDays"))
    if sort_by == "unavailable":
        return _decimal(listing.get("unavailableDays"))
    if sort_by == "status":
        return _natural_text(_status_label(listing))
    if sort_by == "ebay_id":
        return _decimal(listing.get("ebayId"))
    return None


def _decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    match = _NATURAL_PART.search(str(value).strip().replace(" ", ""))
    if not match:
        return None
    try:
        return Decimal(match.group(1).replace(",", "."))
    except InvalidOperation:
        return None


def _natural_text(value: Any) -> tuple | None:
    text = str(value or "").strip().casefold()
    if not text:
        return None
    parts = _NATURAL_PART.split(text)
    return tuple(
        (0, Decimal(part.replace(",", "."))) if _NATURAL_PART.fullmatch(part) else (1, part)
        for part in parts
        if part != ""
    )


def _status_label(listing: dict[str, Any]) -> str:
    if listing.get("monitoringState") == "paused":
        return "paused"
    if listing.get("updatesBlocked"):
        return "ended" if listing.get("remoteState") == "ended" else "updates blocked"
    if listing.get("conflict") or listing.get("linkStatus") == "conflict":
        return "issue"
    if listing.get("linkStatus") == "untracked":
        return "unmonitored"
    if listing.get("linkStatus") == "ignored":
        return "ignored"
    if listing.get("remoteState") == "ended":
        return "ended"
    return "monitored"
