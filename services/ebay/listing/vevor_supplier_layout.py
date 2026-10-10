from __future__ import annotations

import json
import re
from html import escape
from urllib.parse import urlsplit, urlunsplit

from bs4 import BeautifulSoup, NavigableString

from projects.seller_workspace.services.ebay.listing.source_videos import is_listing_description_video_url

_FONT = "Arial,Helvetica,sans-serif"
_ORANGE = "#ff5a00"
_TEXT = "#1c1c1c"
_STILL_MEDIA_TYPES = frozenset({"banner", "image", "slides", "features"})
_EBAYIMG_SIZE = re.compile(r"(?i)/s-l\d+\.(jpe?g|png|gif|webp)$")
_FOOTER_COPY = {
    "EBAY_DE": "Ausrüstung für Haus, Werkstatt und Baustelle.",
    "EBAY_FR": "Équipement pour la maison, l'atelier et le chantier.",
    "EBAY_GB": "Equipment for home, workshop and job site.",
    "EBAY_US": "Equipment for home, workshop and job site.",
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
_TRUST_STATS = {
    "EBAY_DE": ("30M+ Kunden", "200+ Länder", "30+ Lager"),
    "EBAY_FR": ("30M+ Clients", "200+ Pays & régions", "30+ Entrepôts"),
    "EBAY_GB": ("30M+ customers", "200+ countries", "30+ warehouses"),
    "EBAY_US": ("30M+ customers", "200+ countries", "30+ warehouses"),
}


def extract_vevor_supplier_layout(html: str) -> dict:
    """Parse VEVOR rich description into eBay-safe layout blocks."""

    soup = BeautifulSoup(html or "", "html.parser")
    specs = _spec_rows(soup)
    seen_images: set[str] = set()
    blocks: list[dict] = []
    classic = soup.select_one(".tepmplate-body")
    root = (
        classic
        or soup.select_one(".description-content")
        or soup.select_one("#js-DM_at-goodDescRich")
    )
    if root is not None:
        blocks.extend(_blocks_from_template_body(root, seen_images))
    # Newer DE templates already interleave image + copy. The SEO longform
    # (h3/p after the visual layout) would otherwise render as a text wall.
    if classic is not None or not _has_still_media(blocks):
        blocks.extend(_blocks_from_longform(soup, seen_images))
    return {
        "kind": "vevor_supplier_v1",
        "specs": specs,
        "blocks": _dedupe_blocks(blocks),
    }


def supplier_layout_from_payload(payload: object | None) -> dict | None:
    if not isinstance(payload, dict):
        return None
    layout = payload.get("supplier_layout")
    if not isinstance(layout, dict):
        return None
    blocks = layout.get("blocks")
    specs = layout.get("specs")
    if (isinstance(blocks, list) and blocks) or (isinstance(specs, list) and specs):
        return layout
    return None


def supplier_text_from_layout(layout: object | None) -> str:
    """Plain-text copy from the parsed VEVOR layout, for listing-field prompts."""

    if not isinstance(layout, dict):
        return ""
    parts: list[str] = []
    for row in layout.get("specs") or []:
        if not isinstance(row, dict):
            continue
        name = _clean_text(row.get("name"))
        value = _clean_text(row.get("value"))
        if name and value:
            parts.append(f"{name}: {value}")
    for block in layout.get("blocks") or []:
        if not isinstance(block, dict):
            continue
        kind = str(block.get("type") or "")
        if kind in {"heading", "paragraph"}:
            text = _clean_text(block.get("text"))
            if text:
                parts.append(text)
        elif kind == "video":
            caption = _clean_text(block.get("caption"))
            if caption:
                parts.append(caption)
        elif kind == "slides":
            for item in block.get("items") or []:
                if isinstance(item, dict):
                    label = _clean_text(item.get("label"))
                    if label:
                        parts.append(label)
        elif kind == "bullets":
            for item in block.get("items") or []:
                text = _clean_text(item)
                if text:
                    parts.append(text)
        elif kind == "features":
            for item in block.get("items") or []:
                if not isinstance(item, dict):
                    continue
                title = _clean_text(item.get("title"))
                text = _clean_text(item.get("text"))
                if title:
                    parts.append(title)
                if text:
                    parts.append(text)
    seen: set[str] = set()
    unique = []
    for part in parts:
        if part in seen:
            continue
        seen.add(part)
        unique.append(part)
    return "\n".join(unique)


def render_vevor_supplier_html(
    *,
    title: str,
    aspects: tuple,
    marketplace_id: str | None,
    video_urls: tuple[str, ...] = (),
    fallback_image: str = "",
    fallback_images: tuple[str, ...] | list[str] = (),
    layout: dict | None = None,
    fallback_description: str = "",
) -> str:
    """Render a VEVOR-like listing: header, supplier copy, slides, corporate footer."""

    layout = layout if isinstance(layout, dict) else {}
    blocks = [block for block in (layout.get("blocks") or []) if isinstance(block, dict)]
    specs = [row for row in (layout.get("specs") or []) if isinstance(row, dict)]
    gallery: list[str] = []
    for url in tuple(fallback_images) + ((fallback_image,) if fallback_image else ()):
        if url and url not in gallery:
            gallery.append(url)
    if not _has_still_media(blocks):
        blocks = _interleave_gallery_images(blocks, gallery)
    extra_video = ""
    if not any(block.get("type") == "video" for block in blocks):
        src = next((url for url in video_urls if is_listing_description_video_url(url)), "")
        if src:
            extra_video = _video_html(src, fallback_image, "")
    parts: list[str] = []
    inserted_video = False
    for block in blocks:
        parts.extend(_render_blocks([block], title))
        if extra_video and not inserted_video and block.get("type") == "banner":
            parts.append(extra_video)
            inserted_video = True
    if extra_video and not inserted_video:
        parts.insert(0, extra_video)
    if not any(block.get("type") == "banner" for block in blocks):
        parts.insert(0, _trust_header_html(marketplace_id))
    if not parts and fallback_image:
        parts.append(_full_image_html(fallback_image, title))
    if not any(block.get("type") == "paragraph" for block in blocks):
        parts.append(_paragraphs_html(fallback_description))
    parts.append(_specs_html(specs, marketplace_id))
    parts.append(_aspects_html(aspects, marketplace_id))
    return (
        '<div class="w3line-listing" style="max-width:960px;margin:0 auto;'
        f'font-family:{_FONT};color:{_TEXT};line-height:1.55;background:#ffffff;">'
        f"{''.join(chunk for chunk in parts if chunk)}"
        f"{_footer_html(marketplace_id)}"
        "</div>"
    )


def _blocks_from_template_body(body, seen_images: set[str]) -> list[dict]:
    return _collect_template_blocks(body, seen_images)


def _collect_template_blocks(node, seen_images: set[str]) -> list[dict]:
    """Walk PC nodes, including unknown wrappers used by newer VEVOR templates."""

    blocks: list[dict] = []
    for child in _pc_children(node):
        known = _section_blocks(child, seen_images)
        if known is not None:
            blocks.extend(known)
            continue
        nested = _collect_template_blocks(child, seen_images)
        if nested:
            blocks.extend(nested)
            continue
        url = _first_pc_image(child, seen_images)
        if url:
            blocks.append({"type": "image", "url": url})
    return blocks


def _section_blocks(node, seen_images: set[str]) -> list[dict] | None:
    classes = _classes(node)
    if "h5Content" in classes or node.get("id") == "h5":
        return []
    if "logo" in classes:
        url = _first_pc_image(node.select_one(".pc-banner") or node, seen_images)
        return [{"type": "banner", "url": url}] if url else []
    if "section-title1" in classes or "section-title" in classes:
        text = _clean_text(node.get_text(" ", strip=True))
        return [{"type": "heading", "text": text, "hero": "section-title1" in classes}] if text else []
    if "pc-tops" in classes:
        url = _first_pc_image(node, seen_images)
        return [{"type": "image", "url": url}] if url else []
    if "flex-item" in classes:
        return _flex_card_blocks(node, seen_images)
    if "video-section" in classes:
        return _video_blocks(node, seen_images)
    if "vevoraplusPC" in classes or "vevor-pc-label-swiperbox" in classes or "vevor-pc-swiperbox" in classes:
        return _swiper_blocks(node, seen_images)
    if "section5" in classes:
        items = _feature_items(node, seen_images)
        return [{"type": "features", "items": items}] if items else []
    if "section6" in classes:
        url = _first_pc_image(node, seen_images)
        return [{"type": "image", "url": url}] if url else []
    if "section-mobile-img" in classes or "video-section-img-m" in classes or "video-section-m" in classes:
        return []
    if "section" in classes:
        return _stacked_section_blocks(node, seen_images)
    return None


def _stacked_section_blocks(node, seen_images: set[str]) -> list[dict]:
    """PC `.section` / hero image+copy cards used by many VEVOR DE pages."""

    pc = node.select_one(".section-img, .video-section-img-pc, .video-section-pc") or node
    url = _first_pc_image(pc, seen_images)
    title = _text_from(node, ".section-title")
    desc = _text_from(node, ".section-desc") or _text_from(node, ".video-desc")
    blocks: list[dict] = []
    if url:
        blocks.append({"type": "image", "url": url})
    if title:
        blocks.append({"type": "heading", "text": title})
    if desc:
        blocks.append({"type": "paragraph", "text": desc})
    return blocks


def _flex_card_blocks(node, seen_images: set[str]) -> list[dict]:
    """PC article cards: image, title, body, bullets — stacked for eBay HTML."""

    if _is_brand_pitch(node):
        return []
    url = _first_pc_image(node, seen_images)
    title = _text_from(node, ".flex-item-txt-title")
    subtitle = _text_from(node, ".flex-item-txt-smalltitle")
    text = _text_from(node, ".flex-item-txt-describe")
    bullets = [
        _clean_text(item.get_text(" ", strip=True))
        for item in node.select(".flex-item-uls-lis-right")
        if _clean_text(item.get_text(" ", strip=True))
    ]
    blocks: list[dict] = []
    if url:
        blocks.append({"type": "image", "url": url})
    if title:
        blocks.append({"type": "heading", "text": title})
    if subtitle:
        blocks.append({"type": "paragraph", "text": subtitle})
    if text:
        blocks.append({"type": "paragraph", "text": text})
    if bullets:
        blocks.append({"type": "bullets", "items": bullets})
    return blocks


def _is_brand_pitch(node) -> bool:
    if node.select_one(".pcdescribe-title, .pcdescribe-uls, .describe-uls"):
        return True
    text = _clean_text(node.get_text(" ", strip=True)).casefold()
    return text.startswith("warum vevor") or "pourquoi vevor" in text[:120] or "why choose vevor" in text[:120]


def _blocks_from_longform(soup: BeautifulSoup, seen_images: set[str]) -> list[dict]:
    rich = soup.select_one("#js-DM_at-goodDescRich")
    sibling = rich.find_next_sibling() if rich is not None else None
    if sibling is None:
        body = soup.select_one(".tepmplate-body")
        sibling = body.find_next_sibling() if body is not None else None
    if sibling is None:
        return []
    blocks: list[dict] = []
    for node in sibling.find_all(["h2", "p", "img"]):
        if node.name == "img":
            url = _img_url(node)
            if url and not _is_mobile_url(url) and url not in seen_images:
                seen_images.add(url)
                blocks.append({"type": "image", "url": url})
            continue
        text = _clean_text(node.get_text(" ", strip=True))
        if text:
            blocks.append({"type": "heading" if node.name == "h2" else "paragraph", "text": text})
    return blocks


def _has_still_media(blocks: list[dict]) -> bool:
    return any(str(block.get("type") or "") in _STILL_MEDIA_TYPES for block in blocks)


def _interleave_gallery_images(blocks: list[dict], images: list[str]) -> list[dict]:
    urls = [url for url in images if url]
    if not urls:
        return blocks
    if not blocks:
        return [{"type": "image", "url": url} for url in urls]
    result: list[dict] = []
    group: list[dict] = []

    def flush() -> None:
        nonlocal urls
        if not group:
            return
        result.extend(group)
        group.clear()
        if urls:
            result.append({"type": "image", "url": urls.pop(0)})

    for block in blocks:
        if block.get("type") == "heading" and group:
            flush()
        group.append(block)
    flush()
    result.extend({"type": "image", "url": url} for url in urls)
    return result


def _video_blocks(node, seen_images: set[str]) -> list[dict]:
    pc = node.select_one(".vevoraplusPC") or node
    video = pc.select_one("video")
    src = ""
    poster = ""
    if video is not None:
        source = video.select_one("source")
        src = _media_url((source.get("src") if source is not None else None) or video.get("src"))
        poster = _media_url(video.get("poster"))
        if poster:
            seen_images.add(poster)
    caption = _text_from(node, ".video-desc") or _text_from(node, ".section-desc")
    if src and is_listing_description_video_url(src):
        return [{"type": "video", "src": src, "poster": poster, "caption": caption}]
    blocks = []
    pc = node.select_one(".video-section-img-pc, .video-section-pc, .vevoraplusPC") or node
    url = poster or _first_pc_image(pc, seen_images)
    if url:
        blocks.append({"type": "image", "url": url})
    if caption:
        blocks.append({"type": "paragraph", "text": caption})
    return blocks


def _swiper_blocks(node, seen_images: set[str]) -> list[dict]:
    classes = _classes(node)
    if "vevor-pc-label-swiperbox" in classes or "vevor-pc-swiperbox" in classes:
        boxes = [node]
    else:
        boxes = node.select(".vevor-pc-label-swiperbox, .vevor-pc-swiperbox")
    blocks: list[dict] = []
    for box in boxes:
        labels = []
        for label in box.select(".vevor-pc-label-slidedotms label, .vevor-pc-slidedots label, label"):
            classes = _classes(label)
            if "prev-slide" in classes or "next-slide" in classes:
                continue
            text = _clean_text(label.get_text(" ", strip=True))
            if text:
                labels.append(text)
        images = []
        for img in box.select(".vevor-pc-label-slide img, .vevor-pc-slide img, img"):
            url = _img_url(img)
            if not url or _is_mobile_url(url) or url in seen_images:
                continue
            seen_images.add(url)
            images.append(url)
        if not images:
            continue
        if len(labels) >= len(images):
            labels = labels[-len(images) :]
        items = [
            {"label": labels[index] if index < len(labels) else "", "url": url}
            for index, url in enumerate(images)
        ]
        blocks.append({"type": "slides", "items": items})
    return blocks


def _feature_items(node, seen_images: set[str]) -> list[dict]:
    items = []
    for item in node.select(".item"):
        img = item.find("img")
        url = _img_url(img) if img is not None else ""
        if url:
            seen_images.add(url)
        title_node = item.select_one(".title")
        desc_node = item.select_one(".desc")
        title = _clean_text(title_node.get_text(" ", strip=True) if title_node is not None else "")
        text = _clean_text(desc_node.get_text(" ", strip=True) if desc_node is not None else "")
        if url or title or text:
            items.append({"url": url, "title": title, "text": text})
    return items


def _spec_rows(soup: BeautifulSoup) -> list[dict]:
    rows = []
    for item in soup.select("dl.goodsDesc_item"):
        dt = item.find("dt")
        dd = item.find("dd")
        name = _clean_text(dt.get_text(" ", strip=True) if dt is not None else "")
        value = _clean_text(dd.get_text(" ", strip=True) if dd is not None else "")
        if name and value:
            rows.append({"name": name, "value": value})
    if rows:
        return rows
    for item in soup.select(".description-content .flex-item-uls2 .flex-item-uls-lis-right"):
        text = _clean_text(item.get_text(" ", strip=True))
        if ":" not in text:
            continue
        name, value = (part.strip() for part in text.split(":", 1))
        if name and value:
            rows.append({"name": name, "value": value})
    return rows


def _render_blocks(blocks: list[dict], alt: str) -> list[str]:
    html = []
    for block in blocks:
        kind = str(block.get("type") or "")
        if kind == "banner":
            html.append(_full_image_html(str(block.get("url") or ""), alt))
        elif kind == "heading":
            size = "28px" if block.get("hero") else "22px"
            html.append(
                f'<h2 style="font-size:{size};font-weight:700;line-height:1.35;margin:22px 0 12px;'
                f'color:#0f1111;text-align:center;">{escape(str(block.get("text") or ""))}</h2>'
            )
        elif kind == "paragraph":
            html.append(_paragraphs_html(str(block.get("text") or "")))
        elif kind == "video":
            html.append(
                _video_html(str(block.get("src") or ""), str(block.get("poster") or ""), str(block.get("caption") or ""))
            )
        elif kind == "image":
            html.append(_full_image_html(str(block.get("url") or ""), alt))
        elif kind == "slides":
            html.append(_slides_html(block.get("items") or [], alt))
        elif kind == "features":
            html.append(_features_html(block.get("items") or [], alt))
        elif kind == "bullets":
            html.append(_bullets_html(block.get("items") or []))
    return html


def _bullets_html(items: list) -> str:
    values = [_clean_text(item) for item in items if _clean_text(item)]
    if not values:
        return ""
    rows = "".join(
        "<tr>"
        f'<td style="width:14px;vertical-align:top;padding:4px 0;color:{_ORANGE};">•</td>'
        f'<td style="padding:4px 0;font-size:15px;line-height:1.5;">{escape(item)}</td>'
        "</tr>"
        for item in values
    )
    return (
        '<table width="100%" cellspacing="0" cellpadding="0" '
        f'style="border-collapse:collapse;margin:0 0 16px;">{rows}</table>'
    )


def _slides_html(items: list, alt: str) -> str:
    usable = [item for item in items if isinstance(item, dict) and item.get("url")]
    if not usable:
        return ""
    pills = "".join(
        f'<td style="padding:4px;">'
        f'<div style="display:block;border:2px solid #111111;border-radius:23px;padding:8px 12px;'
        f'font-size:12px;font-weight:700;text-align:center;background:#ffffff;color:#111111;">'
        f'{escape(str(item.get("label") or alt))}</div></td>'
        for item in usable
        if item.get("label")
    )
    header = ""
    if pills:
        header = (
            '<table width="100%" cellspacing="0" cellpadding="0" '
            'style="margin:8px 0 12px;border-collapse:separate;"><tr>'
            f"{pills}</tr></table>"
        )
    slides = "".join(
        (
            '<div style="margin:0 0 18px;">'
            + (
                f'<div style="font-size:13px;font-weight:700;color:{_ORANGE};margin:0 0 8px;text-align:center;">'
                f'{escape(str(item.get("label") or ""))}</div>'
                if item.get("label")
                else ""
            )
            + _full_image_html(str(item.get("url") or ""), str(item.get("label") or alt))
            + "</div>"
        )
        for item in usable
    )
    return f'<div style="margin:18px 0;">{header}{slides}</div>'


def _features_html(items: list, alt: str) -> str:
    usable = [item for item in items if isinstance(item, dict)]
    if not usable:
        return ""
    cells = []
    width = int(100 / max(1, min(3, len(usable))))
    for item in usable[:3]:
        image = _full_image_html(str(item.get("url") or ""), str(item.get("title") or alt)) if item.get("url") else ""
        title = escape(str(item.get("title") or ""))
        text = escape(str(item.get("text") or ""))
        cells.append(
            f'<td style="width:{width}%;padding:8px;vertical-align:top;">'
            f"{image}"
            f'<div style="font-weight:700;font-size:16px;margin:12px 0 8px;">{title}</div>'
            f'<div style="font-size:14px;line-height:1.5;color:#333333;">{text}</div>'
            "</td>"
        )
    extra = "".join(
        (
            (_full_image_html(str(item.get("url") or ""), str(item.get("title") or alt)) if item.get("url") else "")
            + (f'<h3 style="font-size:16px;font-weight:700;margin:12px 0 8px;">{escape(str(item.get("title") or ""))}</h3>' if item.get("title") else "")
            + _paragraphs_html(str(item.get("text") or ""))
        )
        for item in usable[3:]
    )
    return (
        '<table width="100%" cellspacing="0" cellpadding="0" style="border-collapse:separate;">'
        f"<tr>{''.join(cells)}</tr></table>{extra}"
    )


def _specs_html(specs: list[dict], marketplace_id: str | None) -> str:
    if not specs:
        return ""
    rows = []
    for index, row in enumerate(specs):
        bg = "#f4f4f4" if index % 2 == 0 else "#ffffff"
        rows.append(
            f'<tr style="background:{bg};">'
            f'<td style="padding:10px 14px;font-weight:700;width:38%;border-bottom:1px solid #ececec;">'
            f'{escape(str(row.get("name") or ""))}</td>'
            f'<td style="padding:10px 14px;border-bottom:1px solid #ececec;">'
            f'{escape(str(row.get("value") or ""))}</td></tr>'
        )
    title = _SPECS_TITLE.get(marketplace_id or "", _SPECS_TITLE["EBAY_FR"])
    return (
        f'<h2 style="font-size:18px;font-weight:700;margin:24px 0 10px;">{escape(title)}</h2>'
        '<table width="100%" cellspacing="0" cellpadding="0" style="border-collapse:collapse;'
        f'border:1px solid #ececec;">{"".join(rows)}</table>'
    )


def _aspects_html(aspects, marketplace_id: str | None) -> str:
    visible = [aspect for aspect in aspects if getattr(aspect, "value", None)]
    if not visible:
        return ""
    rows = []
    for index, aspect in enumerate(visible):
        bg = "#f7f7f9" if index % 2 == 0 else "#ffffff"
        rows.append(
            f'<tr style="background:{bg};">'
            f'<td style="padding:10px 14px;font-weight:600;width:38%;border-bottom:1px solid #ececec;">'
            f"{escape(aspect.name)}</td>"
            f'<td style="padding:10px 14px;border-bottom:1px solid #ececec;">{escape(str(aspect.value))}</td>'
            "</tr>"
        )
    title = _ASPECTS_TITLE.get(marketplace_id or "", _ASPECTS_TITLE["EBAY_FR"])
    return (
        f'<h3 style="font-size:12.5px;letter-spacing:.06em;text-transform:uppercase;'
        f'color:#7a7a7a;margin:22px 0 10px;">{escape(title)}</h3>'
        f'<table width="100%" cellspacing="0" cellpadding="0" style="border-collapse:collapse;'
        f'border:1px solid #ececec;">{"".join(rows)}</table>'
    )


def _trust_header_html(marketplace_id: str | None) -> str:
    stats = _TRUST_STATS.get(marketplace_id or "", _TRUST_STATS["EBAY_FR"])
    cells = "".join(
        f'<td style="padding:8px 10px;font-size:12px;font-weight:700;color:#ffffff;">{escape(item)}</td>'
        for item in stats
    )
    return (
        '<table width="100%" cellspacing="0" cellpadding="0" style="border-collapse:collapse;'
        f'background:{_ORANGE};color:#ffffff;margin:0 0 8px;">'
        "<tr>"
        '<td style="padding:12px 16px;font-size:22px;font-weight:800;letter-spacing:.12em;">VEVOR</td>'
        f"{cells}</tr></table>"
    )


def _footer_html(marketplace_id: str | None) -> str:
    copy = _FOOTER_COPY.get(marketplace_id or "", _FOOTER_COPY["EBAY_FR"])
    return (
        '<div style="margin-top:28px;background:#1c1c1c;color:#ffffff;padding:28px 24px;text-align:center;">'
        '<div style="font-size:28px;font-weight:800;letter-spacing:.14em;">VEVOR</div>'
        f'<div style="width:48px;height:3px;background:{_ORANGE};margin:12px auto;"></div>'
        f'<div style="font-size:13px;color:#d4d4d4;line-height:1.5;">{escape(copy)}</div>'
        "</div>"
    )


def _video_html(src: str, poster: str, caption: str) -> str:
    if not is_listing_description_video_url(src):
        return _full_image_html(poster, caption or "")
    poster_attr = f' poster="{escape(poster, quote=True)}"' if poster else ""
    caption_html = (
        f'<div style="font-size:16px;line-height:1.5;margin:14px 0 8px;text-align:center;">{escape(caption)}</div>'
        if caption
        else ""
    )
    return (
        '<div style="width:100%;line-height:0;background:#111111;margin:0 0 12px;">'
        f'<video controls muted loop playsinline preload="metadata"{poster_attr} '
        'style="width:100%;height:auto;max-height:520px;object-fit:contain;display:block;">'
        f'<source src="{escape(src, quote=True)}" type="video/mp4" /></video></div>{caption_html}'
    )


def _full_image_html(url: str, alt: str) -> str:
    if not url:
        return ""
    return (
        '<div style="width:100%;line-height:0;margin:0 0 8px;">'
        f'<img src="{escape(_description_src(url), quote=True)}" alt="{escape(alt)}" '
        'style="width:100%;height:auto;max-height:1200px;object-fit:contain;display:block;border:0;" />'
        "</div>"
    )


def _paragraphs_html(text: str) -> str:
    paragraphs = [part.strip() for part in str(text or "").splitlines() if part.strip()]
    return "".join(
        f'<p style="font-size:16px;line-height:1.6;margin:0 0 12px;">{escape(paragraph)}</p>'
        for paragraph in paragraphs
    )


def _pc_children(node):
    for child in getattr(node, "children", ()):
        if isinstance(child, NavigableString) or not getattr(child, "name", None):
            continue
        if child.name in {"script", "style", "noscript"}:
            continue
        classes = _classes(child)
        if "vevoraplusM" in classes or "m-banner" in classes or "h5Content" in classes:
            continue
        if "section-mobile-img" in classes or "video-section-img-m" in classes or "video-section-m" in classes:
            continue
        if child.get("id") == "h5":
            continue
        yield child


def _text_from(node, selector: str) -> str:
    found = node.select_one(selector)
    return _clean_text(found.get_text(" ", strip=True) if found is not None else "")


def _first_pc_image(node, seen_images: set[str]) -> str:
    for img in node.find_all("img"):
        url = _img_url(img)
        if not url or _is_mobile_url(url) or url in seen_images:
            continue
        seen_images.add(url)
        return url
    return ""


def _img_url(img) -> str:
    if img is None:
        return ""
    ranked: list[tuple[tuple, str]] = []
    for attr in ("data-original", "data-src", "src", "data-lazy"):
        url = _media_url(img.get(attr))
        if url and not _is_mobile_url(url):
            ranked.append((_url_quality(url), url))
    srcset = str(img.get("data-srcset") or img.get("srcset") or "")
    for part in srcset.split(","):
        bits = part.strip().split()
        if not bits:
            continue
        url = _media_url(bits[0])
        if not url or _is_mobile_url(url):
            continue
        width = 0
        for bit in bits[1:]:
            if bit.endswith("w"):
                try:
                    width = int(bit[:-1])
                except ValueError:
                    width = 0
        ranked.append((_url_quality(url, width), url))
    if not ranked:
        return ""
    return max(ranked, key=lambda item: item[0])[1]


def _url_quality(url: str, width: int = 0) -> tuple:
    path = urlsplit(url).path.casefold()
    return (
        1 if "original_img" in path else 0,
        1 if "@2x" in path or "@3x" in path else 0,
        0 if path.endswith(".webp") else 1,
        width,
    )


def _description_src(url: str) -> str:
    value = str(url or "").strip()
    parsed = urlsplit(value)
    host = (parsed.hostname or "").lower()
    if "ebayimg.com" not in host:
        return value
    path = _EBAYIMG_SIZE.sub(lambda match: f"/s-l1600.{match.group(1)}", parsed.path)
    return urlunsplit((parsed.scheme, parsed.netloc, path, parsed.query, parsed.fragment))


def _classes(node) -> set[str]:
    return {str(item) for item in (getattr(node, "get", lambda *args: [])("class") or [])}


def _is_mobile_url(url: str) -> bool:
    path = urlsplit(url).path.casefold()
    return path.endswith("-m.jpg") or path.endswith("-m.jpeg") or path.endswith("-m.webp") or "/mobile/" in path


def _media_url(value: object) -> str:
    url = str(value or "").replace("\\/", "/").strip()
    if url.startswith("//"):
        url = f"https:{url}"
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.netloc:
        return ""
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "", ""))


def _clean_text(value: object) -> str:
    return " ".join(str(value or "").split()).strip()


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
