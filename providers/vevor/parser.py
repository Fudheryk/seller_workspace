import json
import re
from html import unescape

from bs4 import BeautifulSoup

SCHEMA_STATUS_RE = re.compile(
    r"schema\.org(?:/|\\/|\\u002[fF])(InStock|OutOfStock|SoldOut|Discontinued)",
    re.IGNORECASE,
)
AVAILABILITY_VALUE_RE = re.compile(
    r'(?:\\"|")availability(?:\\"|")\s*:\s*(?:\\"|")([^"\\]+(?:\\.[^"\\]*)*)',
    re.IGNORECASE,
)
PRICE_VALUE_RE = re.compile(
    r'(?:\\"|")(?P<key>price|shopPrice|marketPrice|salePrice)(?:\\"|")' r'\s*:\s*(?:\\"|")?(?P<value>\d+(?:[.,]\d+)?)',
    re.IGNORECASE,
)
STOCK_VALUE_RE = re.compile(
    r'(?:\\"|")(?P<key>stock|stockNum|stockQuantity|availableStock|inventory)'
    r'(?:\\"|")\s*:\s*(?:\\"|")?(?P<value>\d+)',
    re.IGNORECASE,
)
TITLE_VALUE_RE = re.compile(
    r'"(?P<key>title|name|productName)"\s*:\s*"(?P<value>[^"]+)"',
    re.IGNORECASE,
)

UNCONFIRMED_TITLE = "VEVOR_UNCONFIRMED"


def _regex_variants(text):
    yield text

    normalized = text.replace('\\"', '"').replace("\\/", "/")
    normalized = re.sub(r"\\u002[fF]", "/", normalized)
    if normalized != text:
        yield normalized


def _clean_text(value):
    if value is None:
        return None
    value = str(value)
    value = value.replace("\\/", "/")
    value = re.sub(r"\\u002[fF]", "/", value)
    value = unescape(value)
    return " ".join(value.split())


def _parse_price(value):
    if value is None:
        return None

    value = str(value).strip()
    value = re.sub(r"[^0-9,.\-]", "", value)
    if not value:
        return None

    if "," in value and "." not in value:
        value = value.replace(",", ".")
    else:
        value = value.replace(",", "")

    try:
        return float(value)
    except ValueError:
        return None


def _status_from_value(value):
    value = _clean_text(value)
    if not value:
        return None

    match = SCHEMA_STATUS_RE.search(value)
    if match:
        return match.group(1).lower()

    normalized = re.sub(r"[^a-z]", "", value.lower())
    status_aliases = {
        "instock": "instock",
        "available": "instock",
        "outofstock": "outofstock",
        "soldout": "soldout",
        "unavailable": "outofstock",
        "discontinued": "discontinued",
    }
    return status_aliases.get(normalized)


def _iter_json_nodes(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _iter_json_nodes(child)
    elif isinstance(value, list):
        for child in value:
            yield from _iter_json_nodes(child)


def _is_product_node(value):
    json_type = value.get("@type")
    if isinstance(json_type, list):
        return any(str(item).lower() == "product" for item in json_type)
    return str(json_type).lower() == "product"


def _iter_offer_nodes(product):
    offers = product.get("offers")
    if isinstance(offers, list):
        for offer in offers:
            if isinstance(offer, dict):
                yield offer
    elif isinstance(offers, dict):
        yield offers


def _extract_json_ld_product(text):
    soup = BeautifulSoup(text, "html.parser")

    for script in soup.find_all("script", attrs={"type": re.compile(r"application/ld\+json", re.I)}):
        raw = script.string or script.get_text()
        if not raw:
            continue

        try:
            payload = json.loads(raw)
        except Exception:
            continue

        for node in _iter_json_nodes(payload):
            if not _is_product_node(node):
                continue

            result = {"title": _clean_text(node.get("name"))}
            for offer in _iter_offer_nodes(node):
                if result.get("price") is None:
                    result["price"] = _parse_price(
                        offer.get("price") or offer.get("lowPrice") or offer.get("highPrice")
                    )
                if result.get("availability") is None:
                    result["availability"] = _status_from_value(offer.get("availability"))
            return result

    return {}


def get_html_title(response):
    if response.status_code != 200:
        return "No title found"

    soup = BeautifulSoup(response.content, "html.parser")

    for selector in (
        ("title", {}),
        ("h1", {}),
        ("meta", {"property": "og:title"}),
        ("meta", {"name": "twitter:title"}),
    ):
        tag_name, attrs = selector
        tag = soup.find(tag_name, attrs=attrs)
        if not tag:
            continue
        title = tag.get("content") if tag_name == "meta" else tag.get_text(strip=True)
        title = _clean_text(title)
        if title:
            return title

    return "No title found"


def extract_json_ld_price(text):
    return _extract_json_ld_product(text).get("price")


def extract_json_ld_availability(text):
    return _extract_json_ld_product(text).get("availability")


def _extract_regex_price(text):
    prices = []
    for candidate in _regex_variants(text):
        for match in PRICE_VALUE_RE.finditer(candidate):
            price = _parse_price(match.group("value"))
            if price is not None:
                prices.append(price)
    return min(prices) if prices else 0


def _extract_regex_stock(text):
    for candidate in _regex_variants(text):
        match = STOCK_VALUE_RE.search(candidate)
        if match:
            return int(match.group("value"))
    return None


def _extract_regex_availability(text):
    statuses = set()
    for candidate in _regex_variants(text):
        for match in SCHEMA_STATUS_RE.finditer(candidate):
            status = _status_from_value(match.group(1))
            if status:
                statuses.add(status)

        for match in AVAILABILITY_VALUE_RE.finditer(candidate):
            status = _status_from_value(match.group(1))
            if status:
                statuses.add(status)

    # A full application payload can contain recommendations or variants with
    # different stock states.  Such a page is not evidence for the current
    # product unless every observed status agrees.
    return next(iter(statuses)) if len(statuses) == 1 else None


def _extract_regex_title(text):
    for candidate in _regex_variants(text):
        for match in TITLE_VALUE_RE.finditer(candidate):
            title = _clean_text(match.group("value"))
            if title:
                return title
    return None
