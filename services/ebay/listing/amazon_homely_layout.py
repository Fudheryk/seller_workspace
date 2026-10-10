from __future__ import annotations

import json
import re
from html import escape
from urllib.parse import urlsplit, urlunsplit

from bs4 import BeautifulSoup

from projects.seller_workspace.services.ebay.listing.source_videos import is_listing_description_video_url

_FONT = "Arial,Helvetica,sans-serif"
_SLATE = "#3C4B57"
_MUTED = "#8A949B"
_TEXT = "#3C4B57"
_FOOTER_COPY = {
    "EBAY_DE": "Werkzeuge und Lösungen für Zuhause.",
    "EBAY_FR": "Outils et solutions pour la maison.",
    "EBAY_GB": "Tools and solutions for the home.",
    "EBAY_US": "Tools and solutions for the home.",
}
_SPECS_TITLE = {
    "EBAY_DE": "Produktspezifikation",
    "EBAY_FR": "Spécification du produit",
    "EBAY_GB": "Product specifications",
    "EBAY_US": "Product specifications",
}
_ASPECTS_TITLE = {
    "EBAY_DE": "Eigenschaften",
    "EBAY_FR": "Caractéristiques",
    "EBAY_GB": "Item specifics",
    "EBAY_US": "Item specifics",
}
_BULLETS_TITLE = {
    "EBAY_DE": "Die wichtigsten Punkte",
    "EBAY_FR": "Les points essentiels",
    "EBAY_GB": "Key features",
    "EBAY_US": "Key features",
}
_SKIP_HEADINGS = {
    "about this item",
    "à propos de cet article",
    "produktinformation",
    "product description",
    "description du produit",
    "produktbeschreibung",
    "from the brand",
    "visit the store",
    "see more product details",
    "voir plus de détails",
}
_SKIP_IMAGE_MARKERS = (
    "grey-pixel",
    "x-locale/common",
    "transparent-pixel",
    "spinner",
    "_sr38,",
    "_sr40,",
    "_ac_sr38",
    "_ac_sr40",
    "_ac_sr50",
    "_ac_sr100",
)
_SKIP_FACT_NAMES = {"asin"}
_SPACE_PATTERN = re.compile(r"\s+")
_AMAZON_IMAGE_HOST = re.compile(r"(?:^|\.)(?:media-amazon|ssl-images-amazon)\.com$", re.I)


def extract_amazon_homely_layout(html: str, *, facts: dict | None = None) -> dict:
    """Parse Amazon feature bullets and A+ modules into eBay-safe layout blocks."""

    soup = BeautifulSoup(html or "", "html.parser")
    seen_images: set[str] = set()
    blocks: list[dict] = []
    aplus = soup.select_one("#aplus_feature_div")
    if aplus is not None:
        blocks.extend(_blocks_from_aplus(aplus, seen_images))
    bullets = _feature_bullets(soup)
    if bullets:
        blocks.append({"type": "bullets", "items": bullets, "titled": True})
    return {
        "kind": "amazon_homely_v1",
        "specs": _spec_rows(facts),
        "blocks": _dedupe_blocks(blocks),
    }


def render_amazon_homely_html(
    *,
    title: str,
    aspects: tuple,
    marketplace_id: str | None,
    video_urls: tuple[str, ...] = (),
    fallback_image: str = "",
    layout: dict | None = None,
    fallback_description: str = "",
) -> str:
    """Render Amazon A+ copy with a Homely corporate header, optional video, and footer."""

    layout = layout if isinstance(layout, dict) else {}
    blocks = [block for block in (layout.get("blocks") or []) if isinstance(block, dict)]
    specs = [row for row in (layout.get("specs") or []) if isinstance(row, dict)]
    extra_video = ""
    if not any(block.get("type") == "video" for block in blocks):
        src = next((url for url in video_urls if is_listing_description_video_url(url)), "")
        if src:
            extra_video = _video_html(src, fallback_image, "")
    parts: list[str] = [_header_html(marketplace_id)]
    if extra_video:
        parts.append(extra_video)
    parts.extend(_render_blocks(blocks, title, marketplace_id))
    if not any(block.get("type") in {"paragraph", "heading", "bullets", "image"} for block in blocks):
        parts.append(_paragraphs_html(fallback_description))
        if fallback_image:
            parts.append(_full_image_html(fallback_image, title))
    parts.append(_specs_html(specs, marketplace_id))
    parts.append(_aspects_html(aspects, marketplace_id))
    return (
        '<div class="w3line-listing" style="max-width:960px;margin:0 auto;'
        f'font-family:{_FONT};color:{_TEXT};line-height:1.55;background:#ffffff;">'
        f"{''.join(chunk for chunk in parts if chunk)}"
        f"{_footer_html(marketplace_id)}"
        "</div>"
    )


def _feature_bullets(soup: BeautifulSoup) -> list[str]:
    values = []
    selectors = (
        "#featurebullets_feature_div #feature-bullets li .a-list-item",
        "#feature-bullets li .a-list-item",
        "#pqv-feature-bullets li .a-list-item",
    )
    for selector in selectors:
        for node in soup.select(selector):
            text = _clean_text(node.get_text(" ", strip=True))
            if text and not _is_noise(text):
                values.append(text)
        if values:
            break
    return list(dict.fromkeys(values))


def _spec_rows(facts: dict | None) -> list[dict]:
    rows = []
    if not isinstance(facts, dict):
        return rows
    for name, value in facts.items():
        label = _clean_text(name)
        text = _clean_text(value)
        if not label or not text or label.casefold() in _SKIP_FACT_NAMES:
            continue
        rows.append({"name": label, "value": text})
    return rows


def _blocks_from_aplus(root, seen_images: set[str]) -> list[dict]:
    blocks: list[dict] = []
    for node in root.find_all(["h1", "h2", "h3", "h4", "p", "ul", "img"]):
        if _skip_aplus_node(node):
            continue
        if node.name == "img":
            url = _img_url(node)
            if not url or url in seen_images or _is_skip_image(url):
                continue
            seen_images.add(url)
            alt = _clean_text(node.get("alt"))
            blocks.append({"type": "image", "url": url, "alt": alt})
            continue
        if node.name in {"h1", "h2", "h3", "h4"}:
            if node.find_parent("ul") is not None:
                continue
            text = _clean_text(node.get_text(" ", strip=True))
            if text and not _is_noise(text):
                blocks.append({"type": "heading", "text": text})
            continue
        if node.name == "p":
            if node.find_parent("ul") is not None:
                continue
            text = _clean_text(node.get_text(" ", strip=True))
            if text and not _is_noise(text):
                blocks.append({"type": "paragraph", "text": text})
            continue
        items = []
        for item in node.select("li"):
            text = _clean_text(item.get_text(" ", strip=True))
            if text and not _is_noise(text):
                items.append(text)
        if items:
            blocks.append({"type": "bullets", "items": items})
    return blocks


def _skip_aplus_node(node) -> bool:
    if node.find_parent(["script", "style"]) is not None:
        return True
    parent_classes = " ".join(
        " ".join(str(item) for item in (ancestor.get("class") or []))
        for ancestor in [node, *node.parents]
        if getattr(ancestor, "get", None)
    ).casefold()
    if "aplus-brand-story" in parent_classes or "apm-brand-story" in parent_classes:
        return True
    href = ""
    link = node if node.name == "a" else node.find_parent("a")
    if link is not None:
        href = str(link.get("href") or "").casefold()
    return "/stores/" in href or "visit the store" in _clean_text(node.get_text(" ", strip=True)).casefold()


def _render_blocks(blocks: list[dict], title: str, marketplace_id: str | None) -> list[str]:
    parts = []
    for block in blocks:
        kind = str(block.get("type") or "")
        if kind in {"image", "banner"}:
            parts.append(_full_image_html(str(block.get("url") or ""), str(block.get("alt") or title)))
        elif kind == "heading":
            text = _clean_text(block.get("text"))
            if text:
                parts.append(
                    f'<h2 style="font-size:22px;font-weight:700;color:{_SLATE};margin:22px 0 10px;'
                    f'line-height:1.3;">{escape(text)}</h2>'
                )
        elif kind == "paragraph":
            parts.append(_paragraphs_html(str(block.get("text") or "")))
        elif kind == "bullets":
            heading_market = marketplace_id if block.get("titled") else None
            parts.append(_bullets_html(block.get("items") or [], heading_market))
        elif kind == "video":
            src = str(block.get("src") or "")
            if is_listing_description_video_url(src):
                parts.append(
                    _video_html(src, str(block.get("poster") or ""), str(block.get("caption") or ""))
                )
        elif kind == "features":
            parts.append(_features_html(block.get("items") or [], title))
    return parts


def _bullets_html(items, marketplace_id: str | None) -> str:
    values = [_clean_text(item) for item in items if _clean_text(item)]
    if not values:
        return ""
    title = _BULLETS_TITLE.get(marketplace_id or "", _BULLETS_TITLE["EBAY_FR"])
    rows = "".join(
        '<tr>'
        f'<td style="width:18px;vertical-align:top;padding:6px 0;color:{_SLATE};font-weight:700;">•</td>'
        f'<td style="padding:6px 0;font-size:15px;line-height:1.55;">{escape(item)}</td>'
        "</tr>"
        for item in values
    )
    heading = (
        f'<h2 style="font-size:18px;font-weight:700;color:{_SLATE};margin:22px 0 10px;">{escape(title)}</h2>'
        if marketplace_id is not None
        else ""
    )
    return (
        f"{heading}"
        f'<table width="100%" cellspacing="0" cellpadding="0" style="border-collapse:collapse;margin:0 0 16px;">{rows}</table>'
    )


def _features_html(items, title: str) -> str:
    cells = []
    for item in items:
        if not isinstance(item, dict):
            continue
        image = _full_image_html(str(item.get("url") or ""), str(item.get("title") or title))
        heading = _clean_text(item.get("title"))
        text = _clean_text(item.get("text"))
        body = ""
        if heading:
            body += f'<div style="font-size:16px;font-weight:700;margin:10px 0 6px;">{escape(heading)}</div>'
        if text:
            body += f'<div style="font-size:14px;line-height:1.5;color:{_MUTED};">{escape(text)}</div>'
        cells.append(f'<td style="width:33%;vertical-align:top;padding:8px;">{image}{body}</td>')
    if not cells:
        return ""
    return (
        '<table width="100%" cellspacing="0" cellpadding="0" style="border-collapse:collapse;margin:8px 0 16px;">'
        f"<tr>{''.join(cells)}</tr></table>"
    )


def _header_html(marketplace_id: str | None) -> str:
    copy = _FOOTER_COPY.get(marketplace_id or "", _FOOTER_COPY["EBAY_FR"])
    return (
        '<table width="100%" cellspacing="0" cellpadding="0" style="border-collapse:collapse;'
        f'background:{_SLATE};color:#ffffff;margin:0 0 16px;">'
        "<tr><td style=\"padding:22px 24px;text-align:center;\">"
        f"{_wordmark_html(size=28, homely='#ffffff', tools='#c5ccd1')}"
        f'<div style="width:42px;height:2px;background:{_MUTED};margin:12px auto 10px;"></div>'
        f'<div style="font-size:13px;font-weight:400;color:#c5ccd1;letter-spacing:.02em;">{escape(copy)}</div>'
        "</td></tr></table>"
    )


def _footer_html(marketplace_id: str | None) -> str:
    copy = _FOOTER_COPY.get(marketplace_id or "", _FOOTER_COPY["EBAY_FR"])
    return (
        f'<div style="margin-top:28px;background:{_SLATE};color:#ffffff;padding:28px 24px;text-align:center;">'
        f"{_wordmark_html(size=26, homely='#ffffff', tools='#c5ccd1')}"
        f'<div style="width:42px;height:2px;background:{_MUTED};margin:12px auto;"></div>'
        f'<div style="font-size:13px;color:#c5ccd1;line-height:1.5;">{escape(copy)}</div>'
        "</div>"
    )


def _wordmark_html(*, size: int, homely: str, tools: str) -> str:
    return (
        f'<span style="font-size:{size}px;font-weight:700;color:{homely};letter-spacing:.02em;">homely</span>'
        f'<span style="font-size:{size}px;font-weight:300;color:{tools};letter-spacing:.02em;">tools</span>'
    )


def _specs_html(specs, marketplace_id: str | None) -> str:
    if not specs:
        return ""
    rows = []
    for index, row in enumerate(specs):
        bg = "#f4f6f7" if index % 2 == 0 else "#ffffff"
        rows.append(
            f'<tr style="background:{bg};">'
            f'<td style="padding:10px 14px;font-weight:700;width:38%;border-bottom:1px solid #e4e7ea;color:{_SLATE};">'
            f'{escape(str(row.get("name") or ""))}</td>'
            f'<td style="padding:10px 14px;border-bottom:1px solid #e4e7ea;">'
            f'{escape(str(row.get("value") or ""))}</td></tr>'
        )
    title = _SPECS_TITLE.get(marketplace_id or "", _SPECS_TITLE["EBAY_FR"])
    return (
        f'<h2 style="font-size:18px;font-weight:700;color:{_SLATE};margin:24px 0 10px;">{escape(title)}</h2>'
        '<table width="100%" cellspacing="0" cellpadding="0" style="border-collapse:collapse;'
        f'border:1px solid #e4e7ea;">{"".join(rows)}</table>'
    )


def _aspects_html(aspects, marketplace_id: str | None) -> str:
    visible = [aspect for aspect in aspects if getattr(aspect, "value", None)]
    if not visible:
        return ""
    rows = []
    for index, aspect in enumerate(visible):
        bg = "#f7f8f9" if index % 2 == 0 else "#ffffff"
        rows.append(
            f'<tr style="background:{bg};">'
            f'<td style="padding:10px 14px;font-weight:600;width:38%;border-bottom:1px solid #e4e7ea;color:{_SLATE};">'
            f"{escape(aspect.name)}</td>"
            f'<td style="padding:10px 14px;border-bottom:1px solid #e4e7ea;">{escape(str(aspect.value))}</td>'
            "</tr>"
        )
    title = _ASPECTS_TITLE.get(marketplace_id or "", _ASPECTS_TITLE["EBAY_FR"])
    return (
        f'<h3 style="font-size:12.5px;letter-spacing:.06em;text-transform:uppercase;'
        f'color:{_MUTED};margin:22px 0 10px;">{escape(title)}</h3>'
        f'<table width="100%" cellspacing="0" cellpadding="0" style="border-collapse:collapse;'
        f'border:1px solid #e4e7ea;">{"".join(rows)}</table>'
    )


def _video_html(src: str, poster: str, caption: str) -> str:
    if not is_listing_description_video_url(src):
        return _full_image_html(poster, caption or "")
    poster_attr = f' poster="{escape(poster, quote=True)}"' if poster else ""
    caption_html = (
        f'<div style="font-size:15px;line-height:1.5;margin:10px 0 14px;text-align:center;color:{_MUTED};">'
        f"{escape(caption)}</div>"
        if caption
        else ""
    )
    return (
        f'<div style="width:100%;line-height:0;background:{_SLATE};margin:0 0 16px;">'
        f'<video controls muted loop playsinline preload="metadata"{poster_attr} '
        'style="width:100%;height:auto;max-height:520px;object-fit:contain;display:block;">'
        f'<source src="{escape(src, quote=True)}" type="video/mp4" /></video></div>{caption_html}'
    )


def _full_image_html(url: str, alt: str) -> str:
    if not url:
        return ""
    return (
        '<div style="width:100%;line-height:0;margin:0 0 12px;">'
        f'<img src="{escape(url, quote=True)}" alt="{escape(alt)}" '
        'style="width:100%;height:auto;max-height:1200px;object-fit:contain;display:block;border:0;" />'
        "</div>"
    )


def _paragraphs_html(text: str) -> str:
    paragraphs = [part.strip() for part in str(text or "").splitlines() if part.strip()]
    return "".join(
        f'<p style="font-size:16px;line-height:1.65;margin:0 0 12px;color:{_TEXT};">{escape(paragraph)}</p>'
        for paragraph in paragraphs
    )


def _img_url(img) -> str:
    for attr in ("data-src", "data-old-hires", "data-a-hires", "data-lazy", "data-original", "src"):
        url = _media_url(img.get(attr) if img is not None else "")
        if url:
            return url
    srcset = str(img.get("data-srcset") or img.get("srcset") or "")
    for part in srcset.split(","):
        url = _media_url(part.strip().split(" ")[0])
        if url:
            return url
    return ""


def _is_skip_image(url: str) -> bool:
    lowered = url.casefold()
    return any(marker in lowered for marker in _SKIP_IMAGE_MARKERS)


def _is_noise(text: str) -> bool:
    lowered = text.casefold().strip(" .:")
    if lowered in _SKIP_HEADINGS:
        return True
    return lowered in {
        "see more",
        "voir plus",
        "mehr anzeigen",
        "visit the store",
        "visiter la boutique",
    }


def _media_url(value: object) -> str:
    url = str(value or "").replace("\\/", "/").strip()
    if url.startswith("data:") or url.startswith("blob:"):
        return ""
    parsed = urlsplit(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or not _AMAZON_IMAGE_HOST.search(host):
        return ""
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "", ""))


def _clean_text(value: object) -> str:
    return _SPACE_PATTERN.sub(" ", str(value or "")).strip()


def _dedupe_blocks(blocks: list[dict]) -> list[dict]:
    seen = set()
    result = []
    for block in blocks:
        key = json.dumps(block, sort_keys=True, default=str)
        if key in seen:
            continue
        seen.add(key)
        result.append(block)
    return result
