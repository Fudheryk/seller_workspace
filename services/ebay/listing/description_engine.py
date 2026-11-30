from __future__ import annotations

import re
from dataclasses import replace
from html import escape
from urllib.parse import urlsplit, urlunsplit

from bs4 import BeautifulSoup

from projects.seller_workspace.services.ebay.listing.heater_listing_policy import (
    HEATER_EBAY_CATEGORY_ID,
    remove_vehicle_sentences,
    sanitize_heater_supplier_layout,
    vehicle_reference,
    is_heater_product,
)
from projects.seller_workspace.services.ebay.listing.models import ListingContractError, ListingProposal
from projects.seller_workspace.services.ebay.listing.source_videos import is_listing_description_video_url
from projects.seller_workspace.services.ebay.listing.amazon_homely_layout import render_amazon_homely_html
from projects.seller_workspace.services.ebay.listing.vevor_supplier_layout import render_vevor_supplier_html
from projects.seller_workspace.services.ebay.listing.aliexpress_homelinetool_layout import render_aliexpress_homelinetool_html

NONE_DESCRIPTION_TEMPLATE = "none"
STORY_DESCRIPTION_TEMPLATE = "story_v1"
HERO_DESCRIPTION_TEMPLATE = "hero_v1"
MOSAIC_DESCRIPTION_TEMPLATE = "mosaic_v1"
SHOWCASE_DESCRIPTION_TEMPLATE = "showcase_v1"
VEVOR_SUPPLIER_DESCRIPTION_TEMPLATE = "vevor_supplier_v1"
AMAZON_HOMELY_DESCRIPTION_TEMPLATE = "amazon_homely_v1"
ALIEXPRESS_HOMELINETOOL_DESCRIPTION_TEMPLATE = "aliexpress_homelinetool_v1"
DEFAULT_DESCRIPTION_TEMPLATE = NONE_DESCRIPTION_TEMPLATE
DESCRIPTION_TEMPLATES = frozenset(
    {
        NONE_DESCRIPTION_TEMPLATE,
        STORY_DESCRIPTION_TEMPLATE,
        HERO_DESCRIPTION_TEMPLATE,
        MOSAIC_DESCRIPTION_TEMPLATE,
        SHOWCASE_DESCRIPTION_TEMPLATE,
        VEVOR_SUPPLIER_DESCRIPTION_TEMPLATE,
        AMAZON_HOMELY_DESCRIPTION_TEMPLATE,
        ALIEXPRESS_HOMELINETOOL_DESCRIPTION_TEMPLATE,
    }
)
SUPPLIER_DESCRIPTION_TEMPLATES = frozenset(
    {
        VEVOR_SUPPLIER_DESCRIPTION_TEMPLATE,
        AMAZON_HOMELY_DESCRIPTION_TEMPLATE,
        ALIEXPRESS_HOMELINETOOL_DESCRIPTION_TEMPLATE,
    }
)
_TEMPLATE_ALIASES = {
    "default_v1": NONE_DESCRIPTION_TEMPLATE,
    "aucun": NONE_DESCRIPTION_TEMPLATE,
    "": NONE_DESCRIPTION_TEMPLATE,
}
_SLOT_RE = re.compile(r"\{\{(IMAGE:(\d+)|GALLERY)\}\}")
IMAGE_SLOT_TOKEN_RE = re.compile(r"\{\{IMAGE:\d+\}\}|\{\{GALLERY\}\}")
INVENTORY_ITEM_DESCRIPTION_MAX_LENGTH = 4000

MARKETPLACE_COPY_LANGUAGE = {
    "EBAY_DE": "German",
    "EBAY_FR": "French",
    "EBAY_GB": "English",
    "EBAY_US": "English",
}

# Localized label for the specifications block. Falls back to French, which
# was the previously hardcoded (and only) value.
MARKETPLACE_ASPECTS_TITLE = {
    "EBAY_DE": "Eigenschaften",
    "EBAY_FR": "Caractéristiques",
    "EBAY_GB": "Item specifics",
    "EBAY_US": "Item specifics",
}

# Single font stack used everywhere. eBay's item-description iframe renders
# plain HTML/CSS in a real browser, but we still avoid webfonts/@font-face
# (no external requests) and stick to a safe, modern system-font stack.
_FONT = "-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif"


def coerce_description_template(value: object | None) -> str:
    raw = str(value if value is not None else NONE_DESCRIPTION_TEMPLATE).strip()
    name = _TEMPLATE_ALIASES.get(raw, raw)
    if name not in DESCRIPTION_TEMPLATES:
        raise ListingContractError(f"unsupported eBay description template: {name}")
    return name


def uses_description_image_slots(template_name: str) -> bool:
    name = coerce_description_template(template_name)
    # AliExpress/HOMELYTOOL deliberately lets the LLM alternate its localized
    # copy with gallery slots. VEVOR and Amazon supplier templates own their
    # complete source layout and therefore continue to forbid slot tokens.
    return name not in {
        NONE_DESCRIPTION_TEMPLATE,
        VEVOR_SUPPLIER_DESCRIPTION_TEMPLATE,
        AMAZON_HOMELY_DESCRIPTION_TEMPLATE,
    }


def supplier_description_template_for_source(source_type: str | None) -> str | None:
    kind = str(source_type or "").strip().lower()
    if kind == "vevor":
        return VEVOR_SUPPLIER_DESCRIPTION_TEMPLATE
    if kind == "amazon":
        return AMAZON_HOMELY_DESCRIPTION_TEMPLATE
    if kind == "aliexpress":
        return ALIEXPRESS_HOMELINETOOL_DESCRIPTION_TEMPLATE
    return None


def with_supplier_owned_description(proposal: ListingProposal, source) -> ListingProposal:
    """Replace LLM-owned copy/media with canonical supplier evidence.

    New publications and description restorations share this normalization so
    the LLM never owns description text or the source image list.
    """

    images = tuple(str(url).strip() for url in source.images if str(url).strip())
    description = str(source.description or "").strip()
    if is_heater_product(source):
        description = remove_vehicle_sentences(description)
    return replace(
        proposal,
        description=description,
        images=images,
        primary_image=images[0] if images else "",
    )


def coerce_description_video_urls(value: object | None) -> tuple[str, ...]:
    if value is None:
        return ()
    items = (value,) if isinstance(value, str) else value
    if not isinstance(items, (list, tuple)):
        return ()
    return tuple(item.strip() for item in items if isinstance(item, str) and item.strip())


def video_urls_from_canonical_payload(payload: object | None) -> tuple[str, ...]:
    if not isinstance(payload, dict):
        return ()
    return coerce_description_video_urls(payload.get("videos"))


def render_ebay_description(
    proposal: ListingProposal,
    *,
    template_name: str = DEFAULT_DESCRIPTION_TEMPLATE,
    image_urls: tuple[str, ...] | list[str] | None = None,
    video_urls: tuple[str, ...] | list[str] | None = None,
    marketplace_id: str | None = None,
    supplier_layout: dict | None = None,
    category_id: str | None = None,
    enforce_heater_policy: bool = False,
) -> str:
    """Render deterministic eBay HTML from validated listing copy.

    Input: a listing proposal whose description is plain text, optionally with
    ``{{IMAGE:n}}`` / ``{{GALLERY}}`` slots when a visual template is selected.
    Output: escaped HTML owned by the application.

    ``marketplace_id`` only affects cosmetic localization (the specifics
    block title) and is optional so existing callers keep working unchanged.
    """

    name = coerce_description_template(template_name)
    images = tuple(image_urls) if image_urls is not None else proposal.images
    videos = coerce_description_video_urls(video_urls)
    if name == NONE_DESCRIPTION_TEMPLATE:
        return _wrap_plain(proposal, marketplace_id)
    if name == STORY_DESCRIPTION_TEMPLATE:
        return _wrap_story(proposal, images, marketplace_id)
    if name == HERO_DESCRIPTION_TEMPLATE:
        return _wrap_hero(proposal, images, marketplace_id)
    if name == SHOWCASE_DESCRIPTION_TEMPLATE:
        return _wrap_showcase(proposal, images, marketplace_id, videos)
    if name == VEVOR_SUPPLIER_DESCRIPTION_TEMPLATE:
        source_gallery = tuple(url for url in proposal.images if url) or tuple(images)
        fallback_image = ""
        if source_gallery:
            fallback_image = source_gallery[0]
        elif proposal.primary_image:
            fallback_image = proposal.primary_image
        heater_policy = (
            enforce_heater_policy
            or str(category_id or "").strip() == HEATER_EBAY_CATEGORY_ID
        )
        rendered = render_vevor_supplier_html(
            title=proposal.title,
            aspects=proposal.aspects,
            marketplace_id=marketplace_id,
            video_urls=videos,
            fallback_image=fallback_image,
            fallback_images=source_gallery,
            layout=(sanitize_heater_supplier_layout(supplier_layout) if heater_policy else supplier_layout),
            fallback_description=(
                remove_vehicle_sentences(proposal.description)
                if heater_policy
                else proposal.description
            ),
        )
        if heater_policy:
            rendered_text = BeautifulSoup(rendered, "html.parser").get_text(" ", strip=True)
            reference = vehicle_reference(rendered_text)
            if reference is not None:
                raise ListingContractError(
                    f"rendered heater description contains a vehicle reference ({reference})"
                )
        return rendered
    if name == AMAZON_HOMELY_DESCRIPTION_TEMPLATE:
        fallback_image = ""
        if images:
            fallback_image = images[0]
        elif proposal.primary_image:
            fallback_image = proposal.primary_image
        return render_amazon_homely_html(
            title=proposal.title,
            aspects=proposal.aspects,
            marketplace_id=marketplace_id,
            video_urls=videos,
            fallback_image=fallback_image,
            layout=supplier_layout,
            fallback_description=proposal.description,
        )
    if name == ALIEXPRESS_HOMELINETOOL_DESCRIPTION_TEMPLATE:
        return render_aliexpress_homelinetool_html(
            title=proposal.title,
            aspects=proposal.aspects,
            marketplace_id=marketplace_id,
            fallback_images=tuple(images),
            layout=supplier_layout,
            fallback_description=proposal.description,
        )
    return _wrap_mosaic(proposal, images, marketplace_id)


def render_inventory_item_description(proposal: ListingProposal) -> str:
    """Keep Inventory Item description inside eBay's 4000-character product field."""

    copy = IMAGE_SLOT_TOKEN_RE.sub(" ", proposal.description or "")
    copy = re.sub(r"[ \t]+", " ", copy)
    copy = re.sub(r"\n{3,}", "\n\n", copy).strip()
    html = _wrap_plain(replace(proposal, description=copy)) if copy or proposal.title else ""
    if 1 <= len(html) <= INVENTORY_ITEM_DESCRIPTION_MAX_LENGTH:
        return html
    return _fit_inventory_item_description(copy or proposal.title or ".")


def description_template_prompt_addendum(template_name: str, marketplace_id: str, image_count: int) -> str:
    name = coerce_description_template(template_name)
    language = MARKETPLACE_COPY_LANGUAGE.get(marketplace_id, "the marketplace language")
    if name == NONE_DESCRIPTION_TEMPLATE:
        return ""
    if name == ALIEXPRESS_HOMELINETOOL_DESCRIPTION_TEMPLATE:
        count = max(1, int(image_count or 1))
        slots = " ".join(f"{{{{IMAGE:{index}}}}}" for index in range(1, count + 1))
        return (
            f"DESCRIPTION TEMPLATE OVERRIDE ({name})\n"
            "The listing engine owns the HOMELYTOOL header, title, footer and HTML.\n"
            f"Write short factual sales copy in {language}, alternating one or two "
            "sentences with a full-width product image slot, as in a VEVOR product page.\n"
            "Put each {{IMAGE:n}} on its own line. Choose its placement yourself; "
            "use only relevant images once and never invent an index.\n"
            f"Available slots: {slots}.\n"
            "Use only source-supported facts and visible product details. No HTML, "
            "Markdown, URLs, delivery, warranty or seller promises.\n"
        )
    if name in SUPPLIER_DESCRIPTION_TEMPLATES:
        return (
            f"DESCRIPTION TEMPLATE OVERRIDE ({name})\n"
            "The listing engine copies the supplier product description layout "
            "(photos, headings, specification table, and footer).\n"
            f"Write 1-2 short factual paragraphs in {language} as fallback only "
            "if that layout is missing.\n"
            "Stay strictly within source-supported facts: no invented specs, shipping, "
            "warranty, seller stories, or marketplace noise.\n"
            "Still no HTML, Markdown, headings markup, URLs, or image-slot tokens.\n"
        )
    count = max(1, int(image_count or 1))
    slots = " ".join(f"{{{{IMAGE:{index}}}}}" for index in range(1, count + 1))
    shared = (
        f"DESCRIPTION TEMPLATE OVERRIDE ({name})\n"
        f"Ignore the plain-factual-only description rule above.\n"
        f"Write the description in {language} to make a shopper want this exact item.\n"
        "Stay strictly within source-supported facts: no invented specs, shipping, "
        "warranty, seller stories, or marketplace noise.\n"
        "Still no HTML, Markdown, headings markup, or URLs. Image placement uses only "
        "the tokens below, on their own line or inside the sales copy.\n"
        f"There are {count} candidate images, 1-based. Allowed tokens: {slots}"
        + (" and {{GALLERY}}.\n" if name == MOSAIC_DESCRIPTION_TEMPLATE else ".\n")
        + "Never invent an image index. Skip a token rather than pointing past the last image.\n"
    )
    if name == STORY_DESCRIPTION_TEMPLATE:
        return shared + (
            "Interleave short persuasive paragraphs with {{IMAGE:n}} so photos sit "
            "inside the story, not only at the end. Use several images when available.\n"
        )
    if name == HERO_DESCRIPTION_TEMPLATE:
        return shared + (
            "Start with {{IMAGE:1}} as the hero, then a hook paragraph, then more "
            "{{IMAGE:n}} between selling points. Keep a clear call to choose this item.\n"
        )
    if name == SHOWCASE_DESCRIPTION_TEMPLATE:
        return shared + (
            "The listing engine places a source MP4 as a full-width banner when one exists, "
            "otherwise image 1. Do not emit {{IMAGE:1}}. Write a short hook paragraph, then "
            "interleave {{IMAGE:2}} and later tokens with selling points. Unused photos become "
            "a photo grid under the copy.\n"
        )
    return shared + (
        "Put {{GALLERY}} once where a photo strip should appear (usually after the "
        "opening hook). Use extra {{IMAGE:n}} under the copy for remaining close-ups.\n"
    )


# ---------------------------------------------------------------------------
# Visual templates
# ---------------------------------------------------------------------------


def _wrap_plain(proposal: ListingProposal, marketplace_id: str | None = None) -> str:
    return (
        '<div class="w3line-listing" style="max-width:780px;margin:0 auto;'
        f'font-family:{_FONT};color:#1c1c1c;line-height:1.6;">'
        f'<h2 style="font-size:20px;font-weight:700;margin:0 0 14px;'
        f'letter-spacing:-.01em;color:#111111;">{escape(proposal.title)}</h2>'
        f"{_paragraphs_html(proposal.description)}"
        f"{_aspects_html(proposal, marketplace_id)}"
        "</div>"
    )


def _wrap_story(proposal: ListingProposal, images: tuple[str, ...], marketplace_id: str | None = None) -> str:
    body = _expand_slots(proposal.description, images, proposal.title, append_unused=True)
    return _shell(
        header_gradient="linear-gradient(135deg,#16324f 0%,#274d7a 100%)",
        accent="#8fb8e0",
        title=proposal.title,
        inner=(
            f'<div style="padding:24px 28px 28px;background:#ffffff;">'
            f"{body}{_aspects_html(proposal, marketplace_id)}</div>"
        ),
    )


def _wrap_hero(proposal: ListingProposal, images: tuple[str, ...], marketplace_id: str | None = None) -> str:
    body = _expand_slots(
        proposal.description,
        images,
        proposal.title,
        append_unused=True,
        first_image_hero=True,
    )
    return _shell(
        header_gradient="linear-gradient(135deg,#111111 0%,#2c2c2c 100%)",
        accent="#d4af37",
        title=proposal.title,
        inner=(
            f'<div style="padding:26px 26px 28px;background:#f7f4ef;">'
            f"{body}{_aspects_html(proposal, marketplace_id)}</div>"
        ),
    )


def _wrap_mosaic(proposal: ListingProposal, images: tuple[str, ...], marketplace_id: str | None = None) -> str:
    copy = proposal.description
    if "{{GALLERY}}" not in copy and images:
        copy = "{{GALLERY}}\n" + copy
    body = _expand_slots(copy, images, proposal.title, append_unused=True)
    return _shell(
        header_gradient="linear-gradient(135deg,#7a4e12 0%,#9c6a1f 100%)",
        accent="#f2c14e",
        title=proposal.title,
        inner=(
            f'<div style="padding:20px 24px 28px;background:#fffdf8;">'
            f"{body}{_aspects_html(proposal, marketplace_id)}</div>"
        ),
    )


def _wrap_showcase(
    proposal: ListingProposal,
    images: tuple[str, ...],
    marketplace_id: str | None = None,
    video_urls: tuple[str, ...] = (),
) -> str:
    """Full-bleed banner plus photo grid: VEVOR-like, static HTML only."""

    banner_video = _first_banner_mp4(video_urls)
    poster = images[0] if images else ""
    if banner_video:
        banner = _figure_full_bleed_video_html(banner_video, poster)
    else:
        banner = _figure_full_bleed_html(poster, proposal.title) if poster else ""
    body = _expand_slots(
        proposal.description,
        images,
        proposal.title,
        append_unused=True,
        consumed_indices=frozenset({0}) if images else frozenset(),
    )
    return (
        '<div class="w3line-listing" style="max-width:900px;margin:0 auto;'
        f'font-family:{_FONT};color:#1a1a1a;line-height:1.6;border-radius:16px;'
        "overflow:hidden;border:1px solid #ececec;"
        'box-shadow:0 1px 3px rgba(0,0,0,.08),0 8px 24px rgba(0,0,0,.06);">'
        f"{banner}"
        '<div style="padding:26px 30px 30px;background:#ffffff;">'
        f'<h2 style="margin:0 0 16px;font-size:24px;line-height:1.3;'
        f'color:#111111;font-weight:700;letter-spacing:-.01em;text-align:center;">'
        f"{escape(proposal.title)}</h2>"
        f"{body}"
        f"{_aspects_html(proposal, marketplace_id)}"
        "</div>"
        "</div>"
    )


def _shell(*, header_gradient: str, accent: str, title: str, inner: str) -> str:
    return (
        '<div class="w3line-listing" style="max-width:780px;margin:0 auto;'
        f'font-family:{_FONT};color:#1a1a1a;line-height:1.6;border-radius:14px;'
        "overflow:hidden;border:1px solid #ececec;"
        'box-shadow:0 1px 3px rgba(0,0,0,.08),0 6px 20px rgba(0,0,0,.06);">'
        f'<div style="background:{header_gradient};padding:22px 28px;">'
        f'<div style="width:36px;height:4px;background:{accent};border-radius:2px;margin:0 0 10px;"></div>'
        f'<h2 style="margin:0;font-size:23px;line-height:1.3;color:#ffffff;'
        f'font-weight:700;letter-spacing:-.01em;">{escape(title)}</h2>'
        "</div>"
        f"{inner}"
        "</div>"
    )


def _expand_slots(
    text: str,
    images: tuple[str, ...],
    alt: str,
    *,
    append_unused: bool,
    first_image_hero: bool = False,
    consumed_indices: frozenset[int] = frozenset(),
) -> str:
    used: set[int] = set(consumed_indices)
    chunks: list[str] = []
    last = 0
    hero_used = False
    for match in _SLOT_RE.finditer(text or ""):
        chunks.append(_paragraphs_html(text[last:match.start()]))
        token = match.group(1)
        if token == "GALLERY":
            leftover_indices = [index for index, _url in enumerate(images) if index not in used]
            shown_indices = leftover_indices[:3]
            if shown_indices:
                chunks.append(_gallery_row_html([images[index] for index in shown_indices], alt))
                used.update(shown_indices)
        else:
            index = int(match.group(2)) - 1
            if 0 <= index < len(images) and index not in used:
                used.add(index)
                hero = first_image_hero and not hero_used
                hero_used = hero_used or hero
                chunks.append(_figure_html(images[index], alt, hero=hero))
        last = match.end()
    chunks.append(_paragraphs_html((text or "")[last:]))
    if append_unused:
        leftover = [url for index, url in enumerate(images) if index not in used]
        if leftover:
            if first_image_hero and not hero_used:
                chunks.insert(0, _figure_html(leftover[0], alt, hero=True))
                leftover = leftover[1:]
            if leftover:
                chunks.append(
                    _gallery_row_html(leftover, alt)
                    if len(leftover) > 1
                    else _figure_html(leftover[0], alt)
                )
    return "".join(chunk for chunk in chunks if chunk)


def _fit_inventory_item_description(text: str) -> str:
    paragraphs = [part.strip() for part in str(text or "").splitlines() if part.strip()]
    if not paragraphs:
        paragraphs = ["."]
    parts = [f"<p>{escape(paragraph)}</p>" for paragraph in paragraphs]
    assembled: list[str] = []
    used = 0
    for part in parts:
        if used + len(part) > INVENTORY_ITEM_DESCRIPTION_MAX_LENGTH:
            break
        assembled.append(part)
        used += len(part)
    if assembled:
        return "".join(assembled)
    inner = escape(paragraphs[0])
    overhead = len("<p></p>")
    budget = INVENTORY_ITEM_DESCRIPTION_MAX_LENGTH - overhead
    if budget < 1:
        return "x"[:INVENTORY_ITEM_DESCRIPTION_MAX_LENGTH]
    return f"<p>{inner[:budget]}</p>"


def _paragraphs_html(text: str) -> str:
    paragraphs = [part.strip() for part in str(text or "").splitlines() if part.strip()]
    return "".join(f"<p>{escape(paragraph)}</p>" for paragraph in paragraphs)


def _aspects_html(proposal: ListingProposal, marketplace_id: str | None = None) -> str:
    visible = [aspect for aspect in proposal.aspects if aspect.value is not None]
    if not visible:
        return ""
    rows = []
    for index, aspect in enumerate(visible):
        bg = "#f7f7f9" if index % 2 == 0 else "#ffffff"
        rows.append(
            f'<tr style="background:{bg};">'
            f'<td style="padding:10px 14px;font-weight:600;color:#3d3d3d;width:38%;'
            f'border-bottom:1px solid #ececec;font-size:13px;">{escape(aspect.name)}</td>'
            f'<td style="padding:10px 14px;color:#1a1a1a;border-bottom:1px solid #ececec;'
            f'font-size:13px;">{escape(aspect.value)}</td>'
            "</tr>"
        )
    title = MARKETPLACE_ASPECTS_TITLE.get(marketplace_id or "", "Caractéristiques")
    return (
        '<div style="margin-top:22px;">'
        f'<h3 style="font-size:12.5px;letter-spacing:.06em;text-transform:uppercase;'
        f'color:#7a7a7a;margin:0 0 10px;font-weight:700;">{escape(title)}</h3>'
        '<table style="width:100%;border-collapse:collapse;border:1px solid #ececec;'
        f'border-radius:8px;">{"".join(rows)}</table>'
        "</div>"
    )


def _figure_html(url: str, alt: str, *, hero: bool = False) -> str:
    margin = "0 0 20px" if hero else "18px 0"
    return (
        f'<div style="margin:{margin};text-align:center;">'
        '<div style="display:inline-block;max-width:100%;border-radius:12px;'
        'overflow:hidden;box-shadow:0 2px 10px rgba(0,0,0,.12);">'
        f"{_img_html(url, alt)}"
        "</div></div>"
    )


def _figure_full_bleed_html(url: str, alt: str) -> str:
    """Full-width banner at the top of the listing block, original aspect ratio."""

    return (
        '<div style="width:100%;line-height:0;">'
        f"{_img_html(url, alt, full_width=True)}"
        "</div>"
    )


def _figure_full_bleed_video_html(url: str, poster: str) -> str:
    """Full-width MP4 banner. No JS; skipped when the source has no playable MP4."""

    poster_attr = f' poster="{escape(poster, quote=True)}"' if poster else ""
    return (
        '<div style="width:100%;line-height:0;background:#555555;">'
        f'<video controls muted loop playsinline preload="metadata"{poster_attr} '
        'style="width:100%;height:auto;max-height:420px;object-fit:cover;display:block;">'
        f'<source src="{escape(url, quote=True)}" type="video/mp4" />'
        "</video>"
        "</div>"
    )


def _first_banner_mp4(video_urls: tuple[str, ...]) -> str:
    for url in video_urls:
        if is_listing_description_video_url(url):
            return url
    return ""


def _gallery_row_html(urls: list[str] | tuple[str, ...], alt: str) -> str:
    shown = tuple(urls[:3])
    if not shown:
        return ""
    width = int(100 / len(shown))
    cells = "".join(
        f'<td style="width:{width}%;padding:6px;vertical-align:top;">'
        '<div style="border-radius:10px;overflow:hidden;box-shadow:0 1px 6px rgba(0,0,0,.10);">'
        f"{_img_html(url, alt, full_width=True)}"
        "</div></td>"
        for url in shown
    )
    extra = "".join(_figure_html(url, alt) for url in urls[3:])
    return (
        '<table width="100%" cellspacing="0" cellpadding="0" '
        'style="margin:16px 0;border-collapse:separate;border-spacing:0;">'
        f"<tr>{cells}</tr></table>{extra}"
    )


_EBAYIMG_SIZE = re.compile(r"(?i)/s-l\d+\.(jpe?g|png|gif|webp)$")


def _description_image_url(url: str) -> str:
    """Prefer eBay's largest still-image size when the CDN exposes a size suffix."""

    value = str(url or "").strip()
    parsed = urlsplit(value)
    host = (parsed.hostname or "").lower()
    if "ebayimg.com" not in host:
        return value
    path = _EBAYIMG_SIZE.sub(lambda match: f"/s-l1600.{match.group(1)}", parsed.path)
    return urlunsplit((parsed.scheme, parsed.netloc, path, parsed.query, parsed.fragment))


def _img_html(url: str, alt: str, *, full_width: bool = False) -> str:
    width = (
        "width:100%;max-height:1200px;object-fit:contain;object-position:center;"
        if full_width
        else "max-width:100%;"
    )
    return (
        f'<img src="{escape(_description_image_url(url), quote=True)}" alt="{escape(alt)}" '
        f'style="{width}height:auto;display:block;margin:0 auto;border:0;" />'
    )
