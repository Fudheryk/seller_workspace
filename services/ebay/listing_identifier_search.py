from __future__ import annotations
from projects.seller_workspace.core.database import connect_database

import re
from pathlib import Path
from urllib.parse import unquote, urlparse

from projects.seller_workspace.core.database import DATABASE, sqlite3
from projects.seller_workspace.services.ebay.discovered_listings import DiscoveredListingError

MAX_LISTING_IDENTIFIERS = 200
MAX_IDENTIFIER_LENGTH = 255

_SOURCE_ID_PATTERNS = (
    re.compile(r"/(?:dp|gp/product)/([A-Z0-9]{10})(?:[/?#]|$)", re.IGNORECASE),
    re.compile(r"/item/(\d{6,})(?:\.html)?(?:[/?#]|$)", re.IGNORECASE),
    re.compile(r"(?:^|[-_/])p[_-]([A-Z0-9]{6,})(?:[/?#]|$)", re.IGNORECASE),
    re.compile(r"/productid/([A-Z0-9]{6,})(?:[/?#]|$)", re.IGNORECASE),
    re.compile(r"/skuid/([A-Z0-9]{6,})(?:[/?#]|$)", re.IGNORECASE),
)


def normalize_listing_identifiers(values) -> list[str]:
    if not isinstance(values, list):
        raise DiscoveredListingError("identifiers must be an array")
    if not values or len(values) > MAX_LISTING_IDENTIFIERS:
        raise DiscoveredListingError(
            f"identifiers must contain between 1 and {MAX_LISTING_IDENTIFIERS} values"
        )
    normalized = []
    seen = set()
    for raw in values:
        if not isinstance(raw, str):
            raise DiscoveredListingError("every identifier must be a string")
        value = raw.strip()
        key = value.casefold()
        if not value or len(value) > MAX_IDENTIFIER_LENGTH:
            raise DiscoveredListingError("listing identifier is empty or too long")
        if key in seen:
            continue
        seen.add(key)
        normalized.append(value)
    return normalized


def resolve_shop_listing_identifiers(
    shop_id: int,
    identifiers,
    *,
    database: str | Path = DATABASE,
) -> list[dict]:
    """Resolve exact listing/product aliases inside one active shop only."""

    values = normalize_listing_identifiers(identifiers)
    rows = _shop_identifier_rows(shop_id, database)
    aliases: dict[str, set[str]] = {}
    for row in rows:
        ebay_id = str(row[0] or "").strip()
        if not ebay_id:
            continue
        candidates = {ebay_id}
        candidates.update(str(value).strip() for value in row[1:7] if value is not None)
        candidates.update(_source_url_identifiers(str(row[7] or "")))
        for candidate in candidates:
            if candidate:
                aliases.setdefault(candidate.casefold(), set()).add(ebay_id)
    return [
        {
            "identifier": value,
            "exists": bool(matches := sorted(aliases.get(value.casefold(), set()))),
            "itemIds": matches,
        }
        for value in values
    ]


def _shop_identifier_rows(shop_id: int, database: str | Path):
    with connect_database(database) as conn:
        try:
            return conn.execute(
                """
                SELECT discovered.ebayId, discovered.sku, discovered.productId,
                       identity.canonicalSku, identity.remoteSku,
                       product.id, product.reference, product.url
                FROM ebayDiscoveredListings discovered
                LEFT JOIN listings listing
                  ON listing.shopId=discovered.shopId
                 AND CAST(listing.ebayId AS TEXT)=discovered.ebayId
                LEFT JOIN products product
                  ON product.id=COALESCE(listing.productId, discovered.productId)
                LEFT JOIN ebaySkuIdentities identity
                  ON identity.shopId=discovered.shopId
                 AND identity.ebayId=discovered.ebayId
                WHERE discovered.shopId=? AND discovered.remoteState='active'
                """,
                (int(shop_id),),
            ).fetchall()
        except sqlite3.OperationalError:
            return conn.execute(
                """
                SELECT discovered.ebayId, discovered.sku, discovered.productId,
                       NULL, NULL, product.id, product.reference, product.url
                FROM ebayDiscoveredListings discovered
                LEFT JOIN listings listing
                  ON listing.shopId=discovered.shopId
                 AND CAST(listing.ebayId AS TEXT)=discovered.ebayId
                LEFT JOIN products product
                  ON product.id=COALESCE(listing.productId, discovered.productId)
                WHERE discovered.shopId=? AND discovered.remoteState='active'
                """,
                (int(shop_id),),
            ).fetchall()


def _source_url_identifiers(source_url: str) -> set[str]:
    if not source_url:
        return set()
    parsed = urlparse(unquote(source_url))
    searchable = parsed.path + (f"?{parsed.query}" if parsed.query else "")
    return {
        match.group(1)
        for pattern in _SOURCE_ID_PATTERNS
        for match in pattern.finditer(searchable)
    }
