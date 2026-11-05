from __future__ import annotations

import hashlib
import json
import re
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from bs4 import BeautifulSoup

from projects.seller_workspace.providers.vevor.parser import _extract_json_ld_product
from projects.seller_workspace.services.ebay.listing.dimension_facts import infer_dimension_facts
from projects.seller_workspace.services.ebay.listing.models import CanonicalProduct, ListingContractError
from projects.seller_workspace.services.ebay.listing.source_adapters.base import AdaptedSource
from projects.seller_workspace.services.ebay.listing.source_adapters.html import sanitize_source_html
from projects.seller_workspace.services.ebay.listing.source_videos import is_usable_source_video_url
from projects.seller_workspace.services.ebay.listing.url_identity import strip_url_query_and_fragment
from projects.seller_workspace.services.ebay.listing.vevor_supplier_layout import extract_vevor_supplier_layout, supplier_text_from_layout

_PRODUCT_ID_PATTERN = re.compile(r"(?:^|-)p_(\d{6,})(?:\.html)?/?$", re.IGNORECASE)
_VEVOR_HOSTS = ("vevor.co.uk", "vevor.fr", "vevor.de", "vevor.com")
_SPACE_PATTERN = re.compile(r"\s+")
_ORIGINAL_IMG_PATTERN = re.compile(r"https?:[^\"'\\\s]+original_img[^\"'\\\s]+", re.I)
_MP4_URL_PATTERN = re.compile(r"https?:[^\"'\\\s<>]+?\.mp4(?:\?[^\"'\\\s<>]*)?", re.I)
_MAX_GALLERY_IMAGES = 24
_MAX_SOURCE_VIDEOS = 10


def adapt_vevor_response(response: object, source_url: str) -> AdaptedSource:
    """Convert one captured VEVOR product page into CanonicalProduct."""

    product_id, canonical_url = canonicalize_vevor_product_url(source_url)
    status_code = int(getattr(response, "status_code", 0) or 0)
    html = str(getattr(response, "text", "") or "")
    if _is_captcha_page(html):
        raise ListingContractError("VEVOR source returned a CAPTCHA page")
    if status_code == 404 or _is_not_found_page(html):
        raise ListingContractError("VEVOR source product is unavailable or does not exist")
    if not 200 <= status_code < 300:
        raise ListingContractError(f"VEVOR source returned HTTP {status_code}")

    soup = BeautifulSoup(html, "html.parser")
    product_nodes = tuple(_json_ld_products(soup))
    primary = product_nodes[0] if product_nodes else {}
    parser_summary = _extract_json_ld_product(html)
    source_price, source_currency = _source_price(primary, parser_summary, canonical_url)
    title = _first_text(
        primary.get("name"),
        _meta(soup, "property", "og:title"),
        _node_text(soup.select_one("h1")),
        parser_summary.get("title"),
    )
    if not title:
        raise ListingContractError("VEVOR source has no usable product title")

    description = _first_text(
        primary.get("description"),
        _meta(soup, "property", "og:description"),
        _meta(soup, "name", "description"),
        _node_text(soup.select_one('[itemprop="description"], #product-description, .product-description')),
    ) or ""
    brand = _brand_name(primary.get("brand")) or _meta(soup, "property", "product:brand") or "VEVOR"
    facts = _extract_facts(primary, soup)
    facts.setdefault("product_id", product_id)
    facts.setdefault("brand", brand)
    for key, value in infer_dimension_facts(title, description).items():
        facts.setdefault(key, value)
    product_type = _extract_product_type(soup)
    if product_type:
        facts.setdefault("product_type", product_type)
    images = _extract_images(html, primary, soup)
    if not images:
        raise ListingContractError("VEVOR source has no usable product image")
    videos = _extract_videos(html, soup)
    supplier_layout = extract_vevor_supplier_layout(html)
    for row in supplier_layout.get("specs") or []:
        name = _clean_text(row.get("name") if isinstance(row, dict) else "")
        value = _clean_text(row.get("value") if isinstance(row, dict) else "")
        if name and value:
            facts.setdefault(name, value)

    sanitized = sanitize_source_html(html)
    raw_payload: dict[str, Any] = {
        "product_id": product_id,
        "title": title,
        "description": description,
        "facts": facts,
        "brand": brand,
        "images": list(images),
        "videos": list(videos),
        "availability": parser_summary.get("availability"),
        "source_price": source_price,
        "source_currency": source_currency,
        "http_status": status_code,
        "html_sha256": hashlib.sha256(html.encode("utf-8")).hexdigest(),
        "html_bytes": sanitized.original_bytes,
        "cleaned_html_sha256": hashlib.sha256(sanitized.html.encode("utf-8")).hexdigest(),
        "cleaned_html_bytes": sanitized.cleaned_bytes,
        "removed_elements": sanitized.removed_elements,
        "removed_attributes": sanitized.removed_attributes,
    }
    if supplier_layout.get("blocks") or supplier_layout.get("specs"):
        raw_payload["supplier_layout"] = supplier_layout
        supplier_text = supplier_text_from_layout(supplier_layout)
        if supplier_text:
            raw_payload["supplier_text"] = supplier_text
            if supplier_text not in description:
                description = f"{description}\n\n{supplier_text}".strip() if description else supplier_text
        raw_payload["description"] = description
    product = CanonicalProduct(
        source_type="vevor",
        source_id=product_id,
        source_url=canonical_url,
        title=title,
        description=description,
        facts=facts,
        images=images,
        videos=videos,
    )
    return AdaptedSource(raw_payload, product)


def _is_captcha_page(html: str) -> bool:
    lowered = str(html or "").casefold()
    markers = (
        "<title>human verification</title>",
        'id="captcha-container"',
        "captcha.awswaf.com",
        "captchascript.rendercaptcha",
        "window.gokuprops",
        "awswafcookiedomainlist",
    )
    return sum(marker in lowered for marker in markers) >= 2


def canonicalize_vevor_product_url(source_url: str) -> tuple[str, str]:
    if not isinstance(source_url, str):
        raise ListingContractError("source_url must be a VEVOR product URL")
    parsed = urlsplit(source_url.strip())
    hostname = (parsed.hostname or "").lower().rstrip(".")
    if parsed.scheme != "https" or not any(
        hostname == suffix or hostname.endswith(f".{suffix}") for suffix in _VEVOR_HOSTS
    ):
        raise ListingContractError("source_url must be a whitelisted VEVOR product URL")
    match = _PRODUCT_ID_PATTERN.search(parsed.path.rstrip("/"))
    if not match:
        raise ListingContractError("VEVOR source URL does not contain a valid product ID")
    product_id = match.group(1)
    canonical = urlunsplit(("https", hostname, parsed.path.rstrip("/"), "", ""))
    return product_id, canonical


def _json_ld_products(soup: BeautifulSoup):
    for script in soup.find_all("script", attrs={"type": re.compile(r"application/ld\+json", re.I)}):
        try:
            payload = json.loads(script.string or script.get_text() or "")
        except (TypeError, json.JSONDecodeError):
            continue
        yield from _walk_products(payload)


def _walk_products(value):
    if isinstance(value, dict):
        raw_type = value.get("@type")
        types = raw_type if isinstance(raw_type, list) else [raw_type]
        if any(str(item).casefold() == "product" for item in types):
            yield value
        for child in value.values():
            yield from _walk_products(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk_products(child)


def _extract_facts(product: dict, soup: BeautifulSoup) -> dict[str, Any]:
    facts: dict[str, Any] = {}
    for name in ("sku", "mpn", "model", "material", "color", "size"):
        value = _clean_text(product.get(name))
        if value:
            facts[name] = value
    properties = product.get("additionalProperty")
    if isinstance(properties, dict):
        properties = [properties]
    if isinstance(properties, list):
        for prop in properties:
            if not isinstance(prop, dict):
                continue
            name = _clean_text(prop.get("name"))
            value = _clean_text(prop.get("value"))
            if name and value:
                facts.setdefault(name, value)
    for row in soup.select("table tr"):
        cells = row.select("th, td")
        if len(cells) < 2:
            continue
        name = _node_text(cells[0]).rstrip(":")
        value = _node_text(cells[-1])
        if name and value and len(name) <= 120 and len(value) <= 1000:
            facts.setdefault(name, value)
    return facts


def _extract_product_type(soup: BeautifulSoup) -> str:
    root = soup.select_one(".gPath_mid")
    if root is None:
        return ""
    labels = []
    for link in root.select("a.gPath_link"):
        classes = {str(item).casefold() for item in (link.get("class") or [])}
        if "gpath_home" in classes:
            continue
        label = _clean_text(link.get("title")) or _node_text(link)
        if label:
            labels.append(label)
    return labels[-1] if labels else ""


def _extract_images(html: str, product: dict, soup: BeautifulSoup) -> tuple[str, ...]:
    gallery = _unique_https_images(
        (
            *_captured_gallery_images(soup),
            *_original_img_urls(html),
            *_agg_gallery_origins(html),
        )
    )
    if gallery:
        return gallery
    candidates = []
    raw_images = product.get("image")
    if not isinstance(raw_images, list):
        raw_images = [raw_images]
    for image in raw_images:
        if isinstance(image, str):
            candidates.append(image)
        elif isinstance(image, dict):
            candidates.append(image.get("contentUrl") or image.get("url"))
    candidates.extend(
        [
            _meta(soup, "property", "og:image"),
            _meta(soup, "name", "twitter:image"),
        ]
    )
    return _unique_https_images(candidates)


def _extract_videos(html: str, soup: BeautifulSoup) -> tuple[str, ...]:
    candidates = [
        *_captured_gallery_videos(soup),
        *_agg_video_urls(html),
        *_mp4_urls(html),
    ]
    for node in soup.select("video, video source"):
        for name in ("src", "data-src"):
            candidates.append(str(node.get(name) or ""))
    return _unique_https_videos(candidates)


def _captured_gallery_videos(soup: BeautifulSoup) -> list[str]:
    node = soup.select_one("#vevor-captured-videos")
    if node is None:
        return []
    try:
        payload = json.loads(node.string or node.get_text() or "[]")
    except (TypeError, json.JSONDecodeError):
        return []
    if not isinstance(payload, list):
        return []
    return [str(item) for item in payload]


def _agg_video_urls(html: str) -> list[str]:
    urls = []
    for key in ("video", "origin", "src"):
        for match in re.finditer(rf'"{key}"\s*:\s*"((?:\\.|[^"\\])*)"', html):
            urls.append(match.group(1))
    return urls


def _mp4_urls(html: str) -> list[str]:
    return _MP4_URL_PATTERN.findall(html.replace("\\/", "/"))


def _unique_https_videos(candidates) -> tuple[str, ...]:
    result = []
    seen_names = set()
    ranked = sorted(candidates, key=_vevor_video_rank)
    for candidate in ranked:
        value = _normalize_vevor_media_url(candidate)
        if not is_usable_source_video_url(value) or not _is_vevor_media_host(value):
            continue
        name = urlsplit(value).path.rsplit("/", 1)[-1].casefold()
        if not name or name in seen_names or value in result:
            continue
        seen_names.add(name)
        result.append(value)
        if len(result) >= _MAX_SOURCE_VIDEOS:
            break
    return tuple(result)


def _vevor_video_rank(value: object) -> tuple[int, str]:
    url = _normalize_vevor_media_url(value)
    path = urlsplit(url).path.casefold()
    prefer_small = 0 if "/small/" in path else 1
    return prefer_small, url


def _is_vevor_media_host(url: str) -> bool:
    host = (urlsplit(url).hostname or "").casefold()
    return (
        host == "vevor.com"
        or host.endswith(".vevor.com")
        or host == "vevorstatic.com"
        or host.endswith(".vevorstatic.com")
    )


def _normalize_vevor_media_url(value: object) -> str:
    url = (
        str(value or "")
        .replace("\\/", "/")
        .replace("\\u0026", "&")
        .replace("&amp;", "&")
        .strip()
    )
    url = url.rstrip("\\").rstrip(".,);]\"'")
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.netloc:
        return ""
    return strip_url_query_and_fragment(url)


def _captured_gallery_images(soup: BeautifulSoup) -> list[str]:
    node = soup.select_one("#vevor-captured-gallery")
    if node is None:
        return []
    try:
        payload = json.loads(node.string or node.get_text() or "[]")
    except (TypeError, json.JSONDecodeError):
        return []
    if not isinstance(payload, list):
        return []
    return [str(item) for item in payload]


def _original_img_urls(html: str) -> list[str]:
    return _ORIGINAL_IMG_PATTERN.findall(html)


def _agg_gallery_origins(html: str) -> list[str]:
    origins = []
    for match in re.finditer(r'"origin"\s*:\s*"((?:\\.|[^"\\])*)"', html):
        origin = match.group(1)
        if "original_img" in origin.casefold():
            origins.append(origin)
    return origins


def _unique_https_images(candidates) -> tuple[str, ...]:
    result = []
    for candidate in candidates:
        value = _normalize_vevor_image_url(candidate)
        if value and value not in result:
            result.append(value)
        if len(result) >= _MAX_GALLERY_IMAGES:
            break
    return tuple(result)


def _normalize_vevor_image_url(value: object) -> str:
    return _normalize_vevor_media_url(value)


def _brand_name(value) -> str | None:
    if isinstance(value, dict):
        return _clean_text(value.get("name")) or None
    return _clean_text(value) or None


def _source_price(product: dict, parser_summary: dict, source_url: str) -> tuple[float | None, str | None]:
    raw_offers = product.get("offers")
    offers = raw_offers if isinstance(raw_offers, list) else [raw_offers]
    for offer in offers:
        if not isinstance(offer, dict):
            continue
        raw_price = offer.get("price") or offer.get("lowPrice") or offer.get("highPrice")
        try:
            price = float(str(raw_price).replace(",", "."))
        except (TypeError, ValueError):
            price = 0
        currency = _clean_text(offer.get("priceCurrency")).upper()
        if price > 0:
            return price, currency or _vevor_currency(source_url)
    fallback = parser_summary.get("price")
    try:
        price = float(fallback)
    except (TypeError, ValueError):
        price = 0
    return (price if price > 0 else None), (_vevor_currency(source_url) if price > 0 else None)


def _vevor_currency(source_url: str) -> str:
    hostname = (urlsplit(source_url).hostname or "").lower()
    return "GBP" if hostname.endswith(".co.uk") else "EUR"


def _meta(soup: BeautifulSoup, attribute: str, value: str) -> str:
    node = soup.find("meta", attrs={attribute: re.compile(f"^{re.escape(value)}$", re.I)})
    return _clean_text(node.get("content")) if node else ""


def _node_text(node) -> str:
    return _clean_text(node.get_text(" ", strip=True)) if node else ""


def _first_text(*values) -> str:
    for value in values:
        cleaned = _clean_text(value)
        if cleaned:
            return cleaned
    return ""


def _clean_text(value) -> str:
    if value is None or isinstance(value, (dict, list)):
        return ""
    return _SPACE_PATTERN.sub(" ", str(value)).strip()


def _is_not_found_page(html: str) -> bool:
    normalized = _SPACE_PATTERN.sub(" ", html.casefold())
    return any(
        marker in normalized
        for marker in (
            "page not found",
            "product does not exist",
            "this product is no longer available",
            "produit introuvable",
            "seite nicht gefunden",
        )
    )
