from __future__ import annotations

import hashlib
import json
import re
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from bs4 import BeautifulSoup

from projects.seller_workspace.services.ebay.listing.aliexpress_homelinetool_layout import (
    extract_aliexpress_homelinetool_layout,
    supplier_text_from_aliexpress_layout,
)
from projects.seller_workspace.services.ebay.listing.dimension_facts import infer_dimension_facts
from projects.seller_workspace.services.ebay.listing.models import CanonicalProduct, ListingContractError
from projects.seller_workspace.services.ebay.listing.source_adapters.base import AdaptedSource
from projects.seller_workspace.services.ebay.listing.source_adapters.html import sanitize_source_html


_PRODUCT_ID = re.compile(r"/item/(\d{8,})\.html(?:/)?$", re.I)
_IMAGE_PATH_LIST = re.compile(r'"imagePathList"\s*:\s*(\[[^\]]*\])')
_MAX_IMAGES = 24


def adapt_aliexpress_response(response: object, source_url: str) -> AdaptedSource:
    product_id, canonical_url = canonicalize_aliexpress_product_url(source_url)
    status_code = int(getattr(response, "status_code", 0) or 0)
    html = str(getattr(response, "text", "") or "")
    if status_code == 404:
        raise ListingContractError("AliExpress source product is unavailable or does not exist")
    if not 200 <= status_code < 300:
        raise ListingContractError(f"AliExpress source returned HTTP {status_code}")

    soup = BeautifulSoup(html, "html.parser")
    title = _first_text(
        _node_text(soup.select_one('h1[data-pl="product-title"]')),
        _meta(soup, "property", "og:title"),
        _node_text(soup.select_one("h1")),
    )
    if not title:
        raise ListingContractError("AliExpress source has no usable product title")

    images = _extract_images(html, soup)
    if not images:
        raise ListingContractError("AliExpress source has no usable product image")
    facts = _extract_facts(soup)
    facts.setdefault("product_id", product_id)
    description = _sell_points_text(soup) or _first_text(
        _meta(soup, "property", "og:description"),
        _meta(soup, "name", "description"),
    )
    for key, value in infer_dimension_facts(title, description).items():
        facts.setdefault(key, value)
    price, currency = _source_price(soup)
    layout = extract_aliexpress_homelinetool_layout(
        html,
        images=images,
        facts=facts,
    )
    supplier_text = supplier_text_from_aliexpress_layout(layout)
    if supplier_text and supplier_text not in description:
        description = f"{description}\n\n{supplier_text}".strip()
    sanitized = sanitize_source_html(html)
    raw_payload: dict[str, Any] = {
        "product_id": product_id,
        "title": title,
        "description": description,
        "facts": facts,
        "images": list(images),
        "videos": [],
        "source_price": price,
        "source_currency": currency,
        "http_status": status_code,
        "html_sha256": hashlib.sha256(html.encode("utf-8")).hexdigest(),
        "html_bytes": sanitized.original_bytes,
        "cleaned_html_sha256": hashlib.sha256(sanitized.html.encode("utf-8")).hexdigest(),
        "cleaned_html_bytes": sanitized.cleaned_bytes,
        "removed_elements": sanitized.removed_elements,
        "removed_attributes": sanitized.removed_attributes,
        "supplier_layout": layout,
        "supplier_text": supplier_text,
    }
    product = CanonicalProduct(
        source_type="aliexpress",
        source_id=product_id,
        source_url=canonical_url,
        title=title,
        description=description,
        facts=facts,
        images=images,
        videos=(),
    )
    return AdaptedSource(raw_payload, product)


def canonicalize_aliexpress_product_url(source_url: str) -> tuple[str, str]:
    if not isinstance(source_url, str):
        raise ListingContractError("source_url must be an AliExpress product URL")
    parsed = urlsplit(source_url.strip())
    hostname = (parsed.hostname or "").lower().rstrip(".")
    if (
        parsed.scheme != "https"
        or not (hostname == "aliexpress.com" or hostname.endswith(".aliexpress.com"))
    ):
        raise ListingContractError("source_url must be a whitelisted AliExpress product URL")
    match = _PRODUCT_ID.search(parsed.path.rstrip("/"))
    if not match:
        raise ListingContractError("AliExpress source URL does not contain a valid product ID")
    canonical = urlunsplit(("https", hostname, f"/item/{match.group(1)}.html", "", ""))
    return match.group(1), canonical


def _extract_images(html: str, soup: BeautifulSoup) -> tuple[str, ...]:
    candidates: list[str] = []
    captured = soup.select_one("#aliexpress-captured-gallery")
    if captured is not None:
        try:
            payload = json.loads(captured.string or captured.get_text() or "[]")
        except (TypeError, json.JSONDecodeError):
            payload = []
        if isinstance(payload, list):
            candidates.extend(str(value) for value in payload)
    for match in _IMAGE_PATH_LIST.finditer(html):
        try:
            payload = json.loads(match.group(1))
        except json.JSONDecodeError:
            continue
        if isinstance(payload, list):
            candidates.extend(str(value) for value in payload)
    candidates.extend(
        filter(
            None,
            (
                _meta(soup, "property", "og:image"),
                _meta(soup, "name", "twitter:image"),
            ),
        )
    )
    result: list[str] = []
    seen: set[str] = set()
    for value in candidates:
        url = str(value or "").replace("\\/", "/").strip()
        if url.startswith("//"):
            url = f"https:{url}"
        parsed = urlsplit(url)
        if parsed.scheme != "https" or not parsed.netloc:
            continue
        normalized = urlunsplit(("https", parsed.netloc, parsed.path, "", ""))
        if normalized in seen:
            continue
        seen.add(normalized)
        result.append(normalized)
        if len(result) >= _MAX_IMAGES:
            break
    return tuple(result)


def _extract_facts(soup: BeautifulSoup) -> dict[str, Any]:
    facts: dict[str, Any] = {}
    for prop in soup.select('[class*="specification--prop--"]'):
        name = _node_text(prop.select_one('[class*="specification--title--"]')).rstrip(":")
        value = _node_text(prop.select_one('[class*="specification--desc--"]'))
        if name and value and len(name) <= 120 and len(value) <= 1000:
            facts.setdefault(name, value)
    return facts


def _sell_points_text(soup: BeautifulSoup) -> str:
    values = []
    root = soup.select_one('[class*="seo-sellpoints--sellerPoint--"]')
    if root is not None:
        for item in root.select("li"):
            value = _node_text(item)
            if value:
                values.append(value)
    return "\n".join(dict.fromkeys(values))


def _source_price(soup: BeautifulSoup) -> tuple[float | None, str | None]:
    content = _first_text(
        _meta(soup, "property", "product:price:amount"),
        _node_text(soup.select_one('[class*="price-default--current--"]')),
    )
    currency = _first_text(
        _meta(soup, "property", "product:price:currency"),
        "EUR" if "€" in content else "GBP" if "£" in content else "USD" if "$" in content else "THB" if "฿" in content else "",
    )
    match = re.search(r"\d+(?:[\s.,]\d+)*", content.replace("\u00a0", " "))
    if not match:
        return None, currency or None
    raw = match.group(0).replace(" ", "")
    if "," in raw and "." in raw:
        if raw.rfind(".") > raw.rfind(","):
            raw = raw.replace(",", "")
        else:
            raw = raw.replace(".", "").replace(",", ".")
    elif "," in raw:
        raw = raw.replace(",", ".")
    try:
        return float(raw), currency or None
    except ValueError:
        return None, currency or None


def _meta(soup: BeautifulSoup, key: str, value: str) -> str:
    node = soup.find("meta", attrs={key: value})
    return _clean_text(node.get("content") if node is not None else "")


def _node_text(node) -> str:
    return _clean_text(node.get_text(" ", strip=True) if node is not None else "")


def _clean_text(value: object) -> str:
    return " ".join(str(value or "").split()).strip()


def _first_text(*values: object) -> str:
    return next((_clean_text(value) for value in values if _clean_text(value)), "")
