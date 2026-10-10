from __future__ import annotations

import re
from urllib.parse import parse_qs, urlparse


_PATH_CURRENCY = re.compile(r"(?:^|/)currency/([A-Za-z]{3})(?:/|$)")
_HOST_CURRENCIES = {
    "amazon.com": "USD",
    "amazon.co.uk": "GBP",
    "amazon.de": "EUR",
    "amazon.fr": "EUR",
    "amazon.es": "EUR",
    "amazon.it": "EUR",
    "vevor.com": "USD",
    "vevor.co.uk": "GBP",
    "vevor.de": "EUR",
    "vevor.fr": "EUR",
    "vevor.es": "EUR",
    "vevor.it": "EUR",
}


def infer_source_currency(source_url: object, fallback: object = "") -> str:
    """Return the currency represented by a stored supplier price.

    Generated supplier URLs carry an explicit currency. For regional Amazon
    and VEVOR storefronts, the host is the source of truth. Unknown suppliers
    keep the configured shop currency rather than guessing from eBay.
    """

    raw_url = str(source_url or "").strip()
    default = str(fallback or "").strip().upper()
    if not raw_url:
        return default
    parsed = urlparse(raw_url)
    query_currency = (parse_qs(parsed.query).get("currency") or [""])[0].upper()
    if _valid_currency(query_currency):
        return query_currency
    path_match = _PATH_CURRENCY.search(parsed.path)
    if path_match:
        return path_match.group(1).upper()
    host = (parsed.hostname or "").lower()
    for suffix, currency in _HOST_CURRENCIES.items():
        if host == suffix or host.endswith(f".{suffix}"):
            return currency
    return default


def _valid_currency(value: str) -> bool:
    return len(value) == 3 and value.isalpha()
