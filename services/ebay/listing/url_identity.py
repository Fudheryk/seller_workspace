from urllib.parse import urlsplit, urlunsplit
import re

_EBAY_LISTING_ITEM = re.compile(r"/itm/(?:[^/]+/)?(\d{9,15})(?:[/?]|$)", re.IGNORECASE)
_EBAY_HOST_MARKETPLACES = (
    ("ebay.com.au", "EBAY_AU"),
    ("ebay.co.uk", "EBAY_GB"),
    ("ebay.fr", "EBAY_FR"),
    ("ebay.de", "EBAY_DE"),
    ("ebay.com", "EBAY_US"),
)


_VEVOR_PRODUCT_ID = re.compile(r"(?:^|-)p_(\d{6,})", re.IGNORECASE)
_AMAZON_ASIN = re.compile(
    r"/(?:dp|gp/product|gp/aw/d)/([A-Z0-9]{10})(?:[/?]|$)",
    re.IGNORECASE,
)
_AMAZON_HOST = re.compile(r"^(?:(?:www|m|smile)\.)?(amazon\.[a-z.]+)$", re.IGNORECASE)
_ALIEXPRESS_ITEM = re.compile(r"/item/(\d{8,})\.html(?:/|$)", re.IGNORECASE)
_ALIEXPRESS_INTERNAL_PRODUCT = re.compile(r"/productId/(\d{8,})(?:/|$)", re.IGNORECASE)


def canonical_source_identity(
    *,
    source_type: object = None,
    source_id: object = None,
    source_url: object = None,
) -> tuple[str, str] | None:
    """Return the single server-authoritative supplier product identity.

    VEVOR uses the same numeric product reference on each country domain.  A
    legacy capture may have kept or removed its leading zeroes, so the stored
    guard identity deliberately normalises them while display payloads may
    retain the original reference.
    """

    kind = str(source_type or "").strip().lower()
    ident = str(source_id or "").strip()
    path = urlsplit(str(source_url or "").strip()).path
    if kind == "vevor" and ident:
        ident = ident.removeprefix("p_").removeprefix("P_")
    elif not ident:
        match = _VEVOR_PRODUCT_ID.search(path)
        if match:
            kind, ident = "vevor", match.group(1)
        else:
            match = _AMAZON_ASIN.search(path)
            if match:
                kind, ident = "amazon", match.group(1)
            else:
                match = _ALIEXPRESS_ITEM.search(path) or _ALIEXPRESS_INTERNAL_PRODUCT.search(path)
                if match:
                    kind, ident = "aliexpress", match.group(1)
    if kind == "vevor" and ident.isdigit():
        return kind, ident.lstrip("0") or "0"
    if kind == "amazon" and ident:
        return kind, ident.upper()
    if kind == "aliexpress" and ident.isdigit():
        return kind, ident
    return None


def strip_url_query_and_fragment(url: str | None) -> str:
    """Return a stable supplier URL without tracking parameters.

    AliExpress changes country subdomains and may be reached through the
    application's historical ``/productId/...`` redirect. Those forms all map
    to one global item identity so a locale redirect cannot detach a listing
    from its original supplier source.
    """

    parsed = urlsplit(str(url or "").strip())
    hostname = (parsed.hostname or "").lower().rstrip(".")
    ali_item = _ALIEXPRESS_ITEM.search(parsed.path)
    if ali_item and (hostname == "aliexpress.com" or hostname.endswith(".aliexpress.com")):
        return f"https://www.aliexpress.com/item/{ali_item.group(1)}.html"
    internal_item = _ALIEXPRESS_INTERNAL_PRODUCT.search(parsed.path)
    if internal_item:
        return f"https://www.aliexpress.com/item/{internal_item.group(1)}.html"
    amazon_item = _AMAZON_ASIN.search(parsed.path)
    amazon_host = _AMAZON_HOST.fullmatch(hostname)
    if amazon_item and amazon_host:
        return f"https://www.{amazon_host.group(1).lower()}/dp/{amazon_item.group(1).upper()}"
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "", ""))


def parse_ebay_listing_url(url: str | None) -> tuple[str, str] | None:
    """Return ``(marketplace_id, item_id)`` for an eBay listing URL, else None."""

    value = str(url or "").strip()
    if not value:
        return None
    parsed = urlsplit(value)
    if not parsed.scheme:
        parsed = urlsplit("https://" + value)
    if parsed.scheme not in {"http", "https"}:
        return None
    host = (parsed.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    if host.startswith("m."):
        host = host[2:]
    marketplace_id = ""
    for suffix, marketplace in _EBAY_HOST_MARKETPLACES:
        if host == suffix or host.endswith("." + suffix):
            marketplace_id = marketplace
            break
    if not marketplace_id:
        return None
    match = _EBAY_LISTING_ITEM.search(parsed.path)
    if match is None:
        return None
    return marketplace_id, match.group(1)


def infer_marketplace_from_url(url: str | None) -> str:
    """Guess EBAY_DE/FR/GB/US from a supplier or eBay hostname when no route exists."""

    host = (urlsplit(str(url or "").strip()).hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    if host.endswith(".de"):
        return "EBAY_DE"
    if host.endswith(".fr"):
        return "EBAY_FR"
    if host.endswith(".co.uk"):
        return "EBAY_GB"
    if host.endswith(".com"):
        return "EBAY_US"
    return ""


def known_source_keys(
    *,
    source_type: object = None,
    source_id: object = None,
    source_url: object = None,
) -> tuple[str, ...]:
    """Stable overlay keys such as ``vevor:123`` and ``aliexpress:100500...``."""

    keys: list[str] = []
    canonical = canonical_source_identity(
        source_type=source_type, source_id=source_id, source_url=source_url
    )
    if canonical:
        keys.append(f"{canonical[0]}:{canonical[1]}")
    kind = str(source_type or "").strip().lower()
    ident = str(source_id or "").strip()
    if kind == "vevor" and ident:
        product_id = ident.removeprefix("p_").removeprefix("P_")
        keys.append(f"vevor:{product_id}")
        stripped = product_id.lstrip("0")
        if stripped and stripped != product_id:
            keys.append(f"vevor:{stripped}")
    elif kind == "amazon" and ident:
        keys.append(f"amazon:{ident.upper()}")
    elif kind == "aliexpress" and ident:
        keys.append(f"aliexpress:{ident}")
    url = str(source_url or "").strip()
    if url:
        path = urlsplit(url).path
        vevor = _VEVOR_PRODUCT_ID.search(path)
        if vevor:
            raw = vevor.group(1)
            keys.append(f"vevor:{raw}")
            stripped = raw.lstrip("0")
            if stripped and stripped != raw:
                keys.append(f"vevor:{stripped}")
        amazon = _AMAZON_ASIN.search(path)
        if amazon:
            keys.append(f"amazon:{amazon.group(1).upper()}")
        aliexpress = _ALIEXPRESS_ITEM.search(path) or _ALIEXPRESS_INTERNAL_PRODUCT.search(path)
        if aliexpress:
            keys.append(f"aliexpress:{aliexpress.group(1)}")
    return tuple(dict.fromkeys(keys))
