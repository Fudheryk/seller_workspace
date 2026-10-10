from __future__ import annotations

from html import escape
import re

from bs4 import BeautifulSoup


_FONT = "Arial,Helvetica,sans-serif"
_RED = "#D3031C"
_DARK = "#20252b"
_FOOTER_COPY = {
    "EBAY_DE": "Produkte und Lösungen für Haus, Freizeit und Werkstatt.",
    "EBAY_FR": "Produits et solutions pour la maison, les loisirs et l'atelier.",
    "EBAY_GB": "Products and solutions for home, leisure and workshop.",
    "EBAY_US": "Products and solutions for home, leisure and workshop.",
}
_FEATURES_TITLE = {
    "EBAY_DE": "Produktvorteile",
    "EBAY_FR": "Points forts du produit",
    "EBAY_GB": "Product highlights",
    "EBAY_US": "Product highlights",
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


def extract_aliexpress_homelinetool_layout(
    html: str,
    *,
    images: tuple[str, ...] = (),
    facts: dict | None = None,
) -> dict:
    soup = BeautifulSoup(html or "", "html.parser")
    features = []
    root = soup.select_one('[class*="seo-sellpoints--sellerPoint--"]')
    if root is not None:
        for item in root.select("li"):
            title_node = item.find("strong")
            title = _clean_text(title_node.get_text(" ", strip=True) if title_node else "")
            full = _clean_text(item.get_text(" ", strip=True))
            text = full[len(title):].strip(" :-–") if title and full.startswith(title) else full
            if title or text:
                features.append({"title": title, "text": text})
    specs = [
        {"name": _clean_text(name), "value": _clean_text(value)}
        for name, value in (facts or {}).items()
        if _clean_text(name) and _clean_text(value) and _clean_text(name).casefold() != "product_id"
    ]
    return {
        "kind": "aliexpress_homelinetool_v1",
        "specs": specs,
        "blocks": [{"type": "features", "items": features}] if features else [],
        "images": list(dict.fromkeys(url for url in images if url)),
    }


def supplier_text_from_aliexpress_layout(layout: object | None) -> str:
    if not isinstance(layout, dict):
        return ""
    parts = []
    for block in layout.get("blocks") or []:
        if not isinstance(block, dict) or block.get("type") != "features":
            continue
        for item in block.get("items") or []:
            if not isinstance(item, dict):
                continue
            title = _clean_text(item.get("title"))
            text = _clean_text(item.get("text"))
            value = ": ".join(part for part in (title, text) if part)
            if value:
                parts.append(value)
    return "\n".join(dict.fromkeys(parts))


def render_aliexpress_homelinetool_html(
    *,
    title: str,
    aspects: tuple,
    marketplace_id: str | None,
    fallback_images: tuple[str, ...] | list[str] = (),
    layout: dict | None = None,
    fallback_description: str = "",
) -> str:
    layout = layout if isinstance(layout, dict) else {}
    images = list(dict.fromkeys(
        str(url) for url in (*tuple(layout.get("images") or ()), *tuple(fallback_images)) if url
    ))
    features = []
    for block in layout.get("blocks") or []:
        if isinstance(block, dict) and block.get("type") == "features":
            features.extend(item for item in block.get("items") or [] if isinstance(item, dict))
    parts = [_header_html()]
    parts.append(
        f'<h1 style="font-size:28px;line-height:1.3;margin:26px 24px 18px;text-align:center;'
        f'color:{_DARK};">{escape(title)}</h1>'
    )
    # The generated narrative takes precedence over untranslated supplier blocks.
    # Slot indices reference the proposal gallery, not the supplier layout order.
    if fallback_description:
        gallery = list(dict.fromkeys(fallback_images)) or images
        used = set()
        end = 0
        for match in re.finditer(r"\{\{IMAGE:(\d+)\}\}", fallback_description):
            parts.append(_paragraphs_html(fallback_description[end:match.start()]))
            index = int(match.group(1)) - 1
            if 0 <= index < len(gallery) and gallery[index] not in used:
                parts.append(_image_html(gallery[index], title))
                used.add(gallery[index])
            end = match.end()
        parts.append(_paragraphs_html(fallback_description[end:]))
        for image in images:
            if image not in used:
                parts.append(_image_html(image, title))
    else:
        for index in range(max(len(features), len(images))):
            if index < len(images):
                parts.append(_image_html(images[index], title))
            if index < len(features):
                parts.append(_features_html([features[index]], marketplace_id))
        parts.append(_table_html(layout.get("specs") or [], _SPECS_TITLE, marketplace_id))
    aspect_rows = [
        {"name": aspect.name, "value": aspect.value}
        for aspect in aspects
        if getattr(aspect, "value", None)
    ]
    parts.append(_table_html(aspect_rows, _ASPECTS_TITLE, marketplace_id))
    return (
        '<div class="w3line-listing" style="max-width:960px;margin:0 auto;'
        f'font-family:{_FONT};color:{_DARK};line-height:1.55;background:#ffffff;">'
        f'{"".join(part for part in parts if part)}{_footer_html(marketplace_id)}</div>'
    )


def _header_html() -> str:
    return (
        f'<div style="background:{_RED};padding:20px 24px;color:#ffffff;text-align:center;">'
        '<div style="font-size:29px;font-weight:800;letter-spacing:.08em;">HOMELYTOOL</div>'
        '<div style="width:54px;height:3px;background:#ffffff;margin:10px auto 0;"></div></div>'
    )


def _features_html(items: list[dict], marketplace_id: str | None) -> str:
    rows = []
    for item in items:
        title = _clean_text(item.get("title"))
        text = _clean_text(item.get("text"))
        rows.append(
            '<div style="padding:16px 18px;margin:0 0 10px;border-left:4px solid '
            f'{_RED};background:#f7f7f8;">'
            + (f'<div style="font-size:17px;font-weight:700;margin-bottom:5px;">{escape(title)}</div>' if title else "")
            + (f'<div style="font-size:15px;">{escape(text)}</div>' if text else "")
            + "</div>"
        )
    heading = _FEATURES_TITLE.get(marketplace_id or "", _FEATURES_TITLE["EBAY_FR"])
    return (
        f'<div style="padding:20px 24px;"><h2 style="font-size:22px;text-align:center;">{escape(heading)}</h2>'
        f'{"".join(rows)}</div>'
    )


def _table_html(rows: list[dict], labels: dict[str, str], marketplace_id: str | None) -> str:
    usable = [row for row in rows if row.get("name") and row.get("value")]
    if not usable:
        return ""
    body = "".join(
        '<tr>'
        f'<td style="padding:10px 14px;font-weight:700;width:38%;border-bottom:1px solid #e5e5e5;">{escape(str(row["name"]))}</td>'
        f'<td style="padding:10px 14px;border-bottom:1px solid #e5e5e5;">{escape(str(row["value"]))}</td>'
        '</tr>'
        for row in usable
    )
    heading = labels.get(marketplace_id or "", labels["EBAY_FR"])
    return (
        f'<div style="padding:8px 24px 18px;"><h2 style="font-size:20px;">{escape(heading)}</h2>'
        f'<table width="100%" cellspacing="0" cellpadding="0" style="border-collapse:collapse;border:1px solid #e5e5e5;">{body}</table></div>'
    )


def _image_html(url: str, alt: str) -> str:
    return (
        '<div style="width:100%;line-height:0;margin:0 0 8px;">'
        f'<img src="{escape(url, quote=True)}" alt="{escape(alt)}" '
        'style="width:100%;height:auto;max-height:1200px;object-fit:contain;display:block;border:0;" /></div>'
    )


def _paragraphs_html(text: str) -> str:
    return '<div style="padding:10px 24px;">' + "".join(
        f'<p style="font-size:16px;margin:0 0 12px;">{escape(part.strip())}</p>'
        for part in str(text or "").splitlines()
        if part.strip()
    ) + "</div>"


def _footer_html(marketplace_id: str | None) -> str:
    copy = _FOOTER_COPY.get(marketplace_id or "", _FOOTER_COPY["EBAY_FR"])
    return (
        f'<div style="margin-top:28px;background:{_DARK};color:#ffffff;padding:28px 24px;text-align:center;">'
        '<div style="font-size:27px;font-weight:800;letter-spacing:.08em;">HOMELYTOOL</div>'
        f'<div style="width:48px;height:3px;background:{_RED};margin:12px auto;"></div>'
        f'<div style="font-size:13px;color:#d7d7d7;">{escape(copy)}</div></div>'
    )


def _clean_text(value: object) -> str:
    return " ".join(str(value or "").split()).strip()
