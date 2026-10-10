from __future__ import annotations

from dataclasses import dataclass

from bs4 import BeautifulSoup, Comment

from projects.seller_workspace.services.ebay.listing.models import ListingContractError


@dataclass(frozen=True)
class SanitizedSourceHtml:
    html: str
    original_bytes: int
    cleaned_bytes: int
    removed_elements: int
    removed_attributes: int


def sanitize_source_html(html: str) -> SanitizedSourceHtml:
    """Remove executable and presentation markup before source processing."""

    if not isinstance(html, str):
        raise ListingContractError("source HTML must be text")
    soup = BeautifulSoup(html, "html.parser")
    removed_elements = 0
    for node in soup.select("script, style, noscript, template, iframe, svg"):
        node.decompose()
        removed_elements += 1
    for comment in soup.find_all(string=lambda value: isinstance(value, Comment)):
        comment.extract()
        removed_elements += 1

    removed_attributes = 0
    for node in soup.find_all(True):
        for name in tuple(node.attrs):
            if name.lower().startswith("on") or name.lower() == "style":
                del node.attrs[name]
                removed_attributes += 1

    cleaned = str(soup)
    return SanitizedSourceHtml(
        html=cleaned,
        original_bytes=len(html.encode("utf-8")),
        cleaned_bytes=len(cleaned.encode("utf-8")),
        removed_elements=removed_elements,
        removed_attributes=removed_attributes,
    )
