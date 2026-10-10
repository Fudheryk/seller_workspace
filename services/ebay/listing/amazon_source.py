from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict
from typing import Any
from urllib.parse import urlparse

from bs4 import BeautifulSoup, NavigableString

from projects.seller_workspace.providers.amazon.marketplace import _expected_currency, _is_captcha_page, _is_not_found_page, isProductAmazon
from projects.seller_workspace.providers.amazon.parser import _extract_price_html, _extract_title_html
from projects.seller_workspace.services.ebay.listing.models import CanonicalProduct, ListingContractError
from projects.seller_workspace.services.ebay.listing.images import normalize_source_image_url
from projects.seller_workspace.services.ebay.listing.source_adapters.base import AdaptedSource
from projects.seller_workspace.services.ebay.listing.source_adapters.html import sanitize_source_html
from projects.seller_workspace.services.ebay.listing.source_videos import is_usable_source_video_url
from projects.seller_workspace.services.ebay.listing.amazon_homely_layout import extract_amazon_homely_layout
from projects.seller_workspace.services.ebay.listing.vevor_supplier_layout import supplier_text_from_layout

_ASIN_PATTERN = re.compile(
    r"/(?:dp|gp/product|gp/aw/d)/([A-Z0-9]{10})(?:[/?]|$)",
    re.IGNORECASE,
)
_ASIN_TOKEN = re.compile(r"^[A-Z0-9]{10}$")
_MARKDOWN_URL_PATTERN = re.compile(r"^\[(https?://[^\]]+)\]\((https?://[^)]+)\)$", re.IGNORECASE)
_AMAZON_HOST_PATTERN = re.compile(r"^(?:[a-z0-9-]+\.)*amazon\.[a-z.]+$", re.IGNORECASE)
_IMAGE_PATTERN = re.compile(
    r'"(?:hiRes|mainUrl)"\s*:\s*"(https:(?:\\?/){2}[^"\s]+)"',
    re.IGNORECASE,
)
_VIDEO_PATTERN = re.compile(
    r'"url"\s*:\s*"(https:(?:\\?/){2}[^"\s]+?\.m3u8(?:\?[^"\s]*)?)"',
    re.IGNORECASE,
)
_MP4_VIDEO_PATTERN = re.compile(
    r"https:(?:\\?/){2}[^\"\\\s]+?productVideoOptimized\.mp4",
    re.IGNORECASE,
)
_VIDEO_SRC_PATTERN = re.compile(
    r'"videoSrc"\s*:\s*"(https:(?:\\?/){2}[^"\s]+?\.mp4(?:/productVideoOptimized\.mp4)?)"',
    re.IGNORECASE,
)
_PLACEHOLDER_SELECTION = re.compile(
    r"^(?:select|choose|wählen|bitte wählen|auswählen|seleccionar|choisir)(?:\b|$)",
    re.IGNORECASE,
)
_VARIATION_FACT_NAMES = {
    "color_name": "Farbe",
    "colour_name": "Farbe",
    "size_name": "Größe",
    "sleeve_length": "Ärmellänge",
    "sleevelength": "Ärmellänge",
    "arm_length": "Ärmellänge",
}
_SPACE_PATTERN = re.compile(r"\s+")


AdaptedAmazonSource = AdaptedSource


def adapt_amazon_response(response: object, source_url: str) -> AdaptedAmazonSource:
    """Convert one successful Amazon product response into CanonicalProduct.

    Input: a requests-compatible response and an Amazon product URL.
    Output: extracted source evidence and a source-independent CanonicalProduct.
    Raises: ListingContractError for invalid URLs, HTTP failures, CAPTCHA pages,
    incomplete product pages, or pages without a usable source image.
    """

    status_code = int(getattr(response, "status_code", 0) or 0)
    html = str(getattr(response, "text", "") or "")
    if _is_not_found_page(html):
        raise ListingContractError("Amazon source product is unavailable or does not exist")
    if not 200 <= status_code < 300:
        raise ListingContractError(f"Amazon source returned HTTP {status_code}")
    if _is_captcha_page(html):
        raise ListingContractError("Amazon source returned a CAPTCHA page")
    if "amazon_uk_context_required" in html.lower():
        raise ListingContractError("Amazon UK delivery context could not be confirmed")

    soup = BeautifulSoup(html, "html.parser")
    asin, canonical_url = canonicalize_amazon_product_url(
        source_url, page_asin=_page_asin(soup, html)
    )
    title = _clean_text(_extract_title_html(soup))
    if not title or title == "AMAZON_TITLE_NOT_FOUND":
        raise ListingContractError("Amazon source has no usable product title")

    bullets = _extract_bullets(soup)
    description = _extract_description(soup, bullets)
    displayed_facts = _extract_facts(soup)
    brand = _extract_brand(soup)
    facts: dict[str, Any] = {"asin": asin}
    if brand and not _has_displayed_brand(displayed_facts):
        facts["brand"] = brand
    facts.update(displayed_facts)
    images = _extract_images(soup, html)
    if not images:
        raise ListingContractError("Amazon source has no usable product image")
    videos = _extract_videos(soup, html)
    supplier_layout = extract_amazon_homely_layout(html, facts=displayed_facts)

    sanitized = sanitize_source_html(html)
    source_price = _extract_price_html(soup, html, canonical_url)
    source_currency = _expected_currency(canonical_url)[0]

    raw_payload = {
        "asin": asin,
        "title": title,
        "description": description,
        "bullets": list(bullets),
        "facts": displayed_facts,
        "brand": brand,
        "images": list(images),
        "videos": list(videos),
        "source_price": source_price if source_price > 0 else None,
        "source_currency": source_currency or None,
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
    canonical_product = CanonicalProduct(
        source_type="amazon",
        source_id=asin,
        source_url=canonical_url,
        title=title,
        description=description,
        facts=facts,
        images=images,
        videos=videos,
    )
    return AdaptedAmazonSource(raw_payload=raw_payload, canonical_product=canonical_product)


def canonicalize_amazon_product_url(
    source_url: str, page_asin: str | None = None
) -> tuple[str, str]:
    """Return (ASIN, stable HTTPS product URL) for an Amazon product URL."""

    if not isinstance(source_url, str):
        raise ListingContractError("source_url must be an Amazon product URL")
    source_url = source_url.strip()
    markdown_match = _MARKDOWN_URL_PATTERN.fullmatch(source_url)
    if markdown_match:
        if markdown_match.group(1) != markdown_match.group(2):
            raise ListingContractError("Markdown source URL label and target must be identical")
        source_url = markdown_match.group(1)
    parsed = urlparse(source_url)
    hostname = (parsed.hostname or "").lower()
    if (
        parsed.scheme not in {"http", "https"}
        or not _AMAZON_HOST_PATTERN.fullmatch(hostname)
        or not isProductAmazon(source_url)
    ):
        raise ListingContractError("source_url must be an Amazon product URL")
    match = _ASIN_PATTERN.search(parsed.path)
    asin = match.group(1).upper() if match else str(page_asin or "").strip().upper()
    if not _ASIN_TOKEN.fullmatch(asin):
        raise ListingContractError("Amazon source URL does not contain a valid ASIN")
    amazon_root = hostname[hostname.find("amazon."):]
    return asin, f"https://www.{amazon_root}/dp/{asin}"


def canonical_product_to_dict(product: CanonicalProduct) -> dict[str, Any]:
    payload = asdict(product)
    payload["images"] = list(product.images)
    payload["videos"] = list(product.videos)
    return payload


def _extract_bullets(soup: BeautifulSoup) -> tuple[str, ...]:
    selectors = (
        "#feature-bullets li .a-list-item",
        "#pqv-feature-bullets li .a-list-item",
    )
    values = []
    for selector in selectors:
        values.extend(_clean_text(node.get_text(" ", strip=True)) for node in soup.select(selector))
    return _unique_text(value for value in values if value and value.lower() != "see more")


def _extract_description(soup: BeautifulSoup, bullets: tuple[str, ...]) -> str:
    for selector in ("#productDescription", "#pqv-description"):
        node = soup.select_one(selector)
        if node:
            value = _clean_text(node.get_text(" ", strip=True))
            if value:
                return value
    return "\n".join(bullets)


def _extract_facts(soup: BeautifulSoup) -> dict[str, str]:
    facts: dict[str, str] = {}
    table_selectors = (
        "#productOverview_feature_div tr",
        "#productDetails_techSpec_section_1 tr",
        "#productDetails_detailBullets_sections1 tr",
    )
    for selector in table_selectors:
        for row in soup.select(selector):
            # Captured Amazon pages may contain responsive/nested tables. A
            # descendant selector can then pair the outer label with the last
            # value of an inner row (for example Material -> pack size).
            cells = row.find_all(("th", "td"), recursive=False)
            if len(cells) < 2:
                continue
            name = _direct_cell_text(cells[0]).rstrip(":")
            value = _clean_fact_value(_direct_cell_text(cells[-1]))
            if name and value:
                facts.setdefault(name, value)

    for row in soup.select("#detailBullets_feature_div li"):
        label = row.select_one(".a-text-bold")
        if label is None:
            continue
        name = _clean_text(label.get_text(" ", strip=True)).rstrip(":")
        full_text = _clean_text(row.get_text(" ", strip=True))
        value = _clean_fact_value(full_text[len(name) :].lstrip(" :"))
        if name and value:
            facts.setdefault(name, value)
    facts.update(_extract_selected_variations(soup))
    return facts


def _page_asin(soup: BeautifulSoup, html: str) -> str | None:
    """Read the child ASIN already selected on the captured page."""

    node = soup.select_one('input#ASIN, input[name="ASIN"]')
    if node is not None:
        value = str(node.get("value") or "").strip().upper()
        if _ASIN_TOKEN.fullmatch(value):
            return value
    canonical = soup.select_one('link[rel="canonical"]')
    if canonical is not None:
        match = _ASIN_PATTERN.search(urlparse(str(canonical.get("href") or "")).path)
        if match:
            return match.group(1).upper()
    match = re.search(r'"currentAsin"\s*:\s*"([A-Z0-9]{10})"', html, re.IGNORECASE)
    if match:
        return match.group(1).upper()
    return None


def _extract_selected_variations(soup: BeautifulSoup) -> dict[str, str]:
    """Expose the Amazon twister selection so eBay required clothing aspects can be filled."""

    facts: dict[str, str] = {}
    for block in soup.select('[id^="variation_"]'):
        dimension = str(block.get("id") or "")[len("variation_") :]
        label_node = block.select_one("label, .a-form-label")
        label = _clean_text(label_node.get_text(" ", strip=True) if label_node else "").rstrip(":")
        selection = block.select_one(".selection")
        value = _clean_fact_value(selection.get_text(" ", strip=True) if selection else "")
        name = label or _VARIATION_FACT_NAMES.get(dimension) or dimension.replace("_", " ").strip()
        if name and _usable_variation_value(value):
            facts[name] = value
    prefix = "inline-twister-expanded-dimension-text-"
    for node in soup.select(f'[id^="{prefix}"]'):
        dimension = str(node.get("id") or "")[len(prefix) :]
        previous = node.previous_sibling
        while isinstance(previous, NavigableString):
            previous = previous.previous_sibling
        label_node = previous if getattr(previous, "name", None) == "span" else None
        if label_node is None:
            parent = node.find_parent(class_=re.compile(r"inline-twister-dim-title"))
            if parent is not None:
                label_node = parent.select_one(".a-color-secondary")
        label = _clean_text(label_node.get_text(" ", strip=True) if label_node else "").rstrip(":")
        name = label or _VARIATION_FACT_NAMES.get(dimension) or dimension.replace("_", " ").strip()
        value = _clean_fact_value(node.get_text(" ", strip=True))
        if name and _usable_variation_value(value):
            facts.setdefault(name, value)
    return facts


def _usable_variation_value(value: str) -> bool:
    return bool(value) and not _PLACEHOLDER_SELECTION.search(value)


def _direct_cell_text(cell) -> str:
    """Return text owned by one cell, excluding any nested table cells."""

    return _clean_text(
        " ".join(
            str(text).strip()
            for text in cell.descendants
            if isinstance(text, NavigableString)
            if text.find_parent(("th", "td")) is cell
            and str(text).strip()
        )
    )


def _clean_fact_value(value: str) -> str:
    """Remove Amazon expansion labels and duplicated responsive text."""

    cleaned = re.sub(
        r"\s+(?:voir plus|see more|mehr anzeigen|ver más|mostra altro)$",
        "",
        _clean_text(value),
        flags=re.IGNORECASE,
    ).strip(" …")
    words = cleaned.split()
    # Responsive desktop/mobile spans can repeat the complete value or restart
    # it before a truncated copy. Six matching words are enough to identify
    # that UI duplication without collapsing ordinary short phrases.
    if len(words) >= 12:
        prefix = [word.casefold() for word in words[:6]]
        for index in range(6, len(words) - 5):
            if [word.casefold() for word in words[index : index + 6]] == prefix:
                return " ".join(words[:index]).strip(" …")
    return cleaned


def _has_displayed_brand(facts: dict[str, str]) -> bool:
    return any(
        key.casefold().strip() in {"brand", "marque", "marke", "marca"}
        for key in facts
    )


def _extract_brand(soup: BeautifulSoup) -> str | None:
    node = soup.select_one("#bylineInfo, #pqv-byline")
    if node is None:
        return None
    value = _clean_text(node.get_text(" ", strip=True))
    value = re.sub(
        r"^(?:visit the|visiter la boutique|visitez la boutique|brand:|marque\s*:|from)\s+",
        "",
        value,
        flags=re.IGNORECASE,
    )
    value = re.sub(r"\s+(?:store|boutique)$", "", value, flags=re.IGNORECASE)
    return value or None


def _extract_images(soup: BeautifulSoup, html: str) -> tuple[str, ...]:
    candidates: list[str] = []
    landing = soup.select_one("#landingImage, #imgBlkFront")
    if landing:
        dynamic = landing.get("data-a-dynamic-image")
        if dynamic:
            try:
                decoded = json.loads(dynamic)
            except (TypeError, json.JSONDecodeError):
                decoded = {}
            if isinstance(decoded, dict):
                candidates.extend(str(url) for url in decoded)
        candidates.extend(str(landing.get(name) or "") for name in ("data-old-hires", "src"))

    # Newer desktop media blocks expose every gallery image directly, including
    # lazy-loaded alternatives which do not use an <img> element yet.
    media_gallery = soup.select('[data-csa-c-media-block-entity="primaryView"] [data-old-hires]')
    if media_gallery:
        candidates.extend(str(media.get("data-old-hires") or "") for media in media_gallery)
    else:
        # Older layouts keep the gallery only in their ImageBlock JSON.
        for match in _IMAGE_PATTERN.finditer(html):
            candidates.append(match.group(1).replace(r"\/", "/").replace(r"\u0026", "&"))

    result = []
    for candidate in candidates:
        candidate = normalize_source_image_url(candidate.strip())
        parsed = urlparse(candidate)
        if parsed.scheme != "https" or not parsed.netloc:
            continue
        if "media-amazon" not in parsed.netloc and "ssl-images-amazon" not in parsed.netloc:
            continue
        if candidate not in result:
            result.append(candidate)
    return tuple(result)


def _extract_videos(soup: BeautifulSoup, html: str) -> tuple[str, ...]:
    """Return product video sources; browser-only blob URLs are deliberately ignored."""

    candidates: list[str] = []
    for node in soup.select(
        "#vse-related-videos_feature_div video, #vse-related-videos_feature_div video source, "
        "#product-videos video, #product-videos video source, "
        "#altImages video, #altImages video source, video, video source"
    ):
        candidates.extend(str(node.get(name) or "") for name in ("src", "data-src"))
    for match in _VIDEO_PATTERN.finditer(html):
        candidates.append(match.group(1).replace(r"\/", "/").replace(r"\u0026", "&"))
    for match in _VIDEO_SRC_PATTERN.finditer(html):
        candidates.append(match.group(1).replace(r"\/", "/").replace(r"\u0026", "&"))
    for match in _MP4_VIDEO_PATTERN.finditer(html):
        candidates.append(match.group(0).replace(r"\/", "/").replace(r"\u0026", "&"))

    result = []
    for candidate in candidates:
        value = candidate.strip()
        if value.startswith("blob:"):
            continue
        parsed = urlparse(value)
        if not is_usable_source_video_url(value):
            continue
        if "media-amazon" not in parsed.netloc and "ssl-images-amazon" not in parsed.netloc:
            continue
        if "aax-" in parsed.netloc:
            continue
        if value not in result:
            result.append(value)
    return tuple(result)


def _clean_text(value: str) -> str:
    return _SPACE_PATTERN.sub(" ", value or "").strip()


def _unique_text(values) -> tuple[str, ...]:
    result = []
    for value in values:
        if value not in result:
            result.append(value)
    return tuple(result)
