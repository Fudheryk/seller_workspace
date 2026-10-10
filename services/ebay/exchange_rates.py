from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import threading
import time
from urllib.request import Request, urlopen
from xml.etree import ElementTree


ECB_DAILY_RATES_URL = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml"
_CACHE_TTL_SECONDS = 12 * 60 * 60
_FAILURE_TTL_SECONDS = 15 * 60
_CACHE_LOCK = threading.Lock()
_cached_rates: "EurReferenceRates | None" = None
_cache_expires_at = 0.0


@dataclass(frozen=True)
class EurReferenceRates:
    """Currencies quoted by the ECB as units for one euro."""

    published_on: str
    rates_per_eur: dict[str, Decimal]


def get_eur_reference_rates(*, timeout: float = 2.0) -> EurReferenceRates | None:
    """Return cached ECB reference rates, refreshing them at most twice daily."""

    global _cached_rates, _cache_expires_at
    now = time.monotonic()
    with _CACHE_LOCK:
        if now < _cache_expires_at:
            return _cached_rates
        try:
            request = Request(
                ECB_DAILY_RATES_URL,
                headers={"User-Agent": "W3Line-eBay-Listing/1.0"},
            )
            with urlopen(request, timeout=timeout) as response:
                parsed = parse_ecb_reference_rates(response.read())
        except (OSError, ValueError, ElementTree.ParseError):
            _cache_expires_at = now + _FAILURE_TTL_SECONDS
            return _cached_rates
        _cached_rates = parsed
        _cache_expires_at = now + _CACHE_TTL_SECONDS
        return parsed


def parse_ecb_reference_rates(payload: bytes | str) -> EurReferenceRates:
    root = ElementTree.fromstring(payload)
    published_on = ""
    rates: dict[str, Decimal] = {"EUR": Decimal("1")}
    for element in root.iter():
        if not element.tag.endswith("Cube"):
            continue
        if element.attrib.get("time"):
            published_on = element.attrib["time"]
        currency = str(element.attrib.get("currency") or "").upper()
        raw_rate = element.attrib.get("rate")
        if not currency or raw_rate is None:
            continue
        try:
            rate = Decimal(str(raw_rate))
        except InvalidOperation as exc:
            raise ValueError("invalid ECB exchange rate") from exc
        if not rate.is_finite() or rate <= 0:
            raise ValueError("invalid ECB exchange rate")
        rates[currency] = rate
    if not published_on or len(rates) == 1:
        raise ValueError("ECB reference-rate document is incomplete")
    return EurReferenceRates(published_on=published_on, rates_per_eur=rates)


def eur_equivalent(
    value: object,
    currency: object,
    reference: EurReferenceRates | None,
) -> dict | None:
    """Convert a display-only amount to EUR using an ECB reference rate."""

    code = str(currency or "").strip().upper()
    if reference is None or not code or code == "EUR":
        return None
    rate = reference.rates_per_eur.get(code)
    if rate is None:
        return None
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None
    if not amount.is_finite():
        return None
    converted = (amount / rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return {
        "value": format(converted, "f"),
        "currency": "EUR",
        "rateDate": reference.published_on,
    }
