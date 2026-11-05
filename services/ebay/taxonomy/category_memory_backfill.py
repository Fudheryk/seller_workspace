from __future__ import annotations
from projects.seller_workspace.core.database import connect_database

from dataclasses import dataclass
from pathlib import Path

from projects.seller_workspace.core.database import DATABASE, sqlite3
from projects.seller_workspace.services.ebay.listing.url_identity import known_source_keys
from projects.seller_workspace.services.ebay.taxonomy.category_memory import TaxonomyCategoryMemory


@dataclass(frozen=True)
class CategoryMemoryBackfillResult:
    shop_id: int
    scanned: int
    remembered: int
    skipped: int
    marketplaces: tuple[str, ...]
    categories: int


def backfill_shop_category_memory(
    shop_id: int,
    *,
    database: str | Path = DATABASE,
    memory: TaxonomyCategoryMemory | None = None,
) -> CategoryMemoryBackfillResult:
    """Learn from active, linked listings already present in one seller shop."""

    if isinstance(shop_id, bool) or not isinstance(shop_id, int) or shop_id <= 0:
        raise ValueError("shop_id must be a positive integer")
    with connect_database(database) as conn:
        rows = conn.execute(
            """
            SELECT d.marketplaceId, d.categoryId, d.ebayId,
                   p.reference, p.url, p.title, pr.label
            FROM ebayDiscoveredListings d
            JOIN products p ON p.id = d.productId
            LEFT JOIN providers pr ON pr.id = p.providerId
            WHERE d.shopId = ?
              AND lower(trim(COALESCE(d.remoteState, ''))) = 'active'
              AND lower(trim(COALESCE(d.linkStatus, ''))) = 'linked'
              AND d.productId IS NOT NULL
              AND trim(COALESCE(d.categoryId, '')) <> ''
              AND trim(COALESCE(p.title, '')) <> ''
            ORDER BY d.marketplaceId, d.ebayId
            """,
            (shop_id,),
        ).fetchall()
    category_memory = memory or TaxonomyCategoryMemory(database)
    remembered = 0
    skipped = 0
    marketplaces = set()
    categories = set()
    for marketplace_id, category_id, ebay_id, reference, url, title, provider in rows:
        source_type = _source_type(provider, url)
        source_id = _source_id(source_type, reference, url, ebay_id)
        if not source_type or not source_id:
            skipped += 1
            continue
        category_memory.remember(
            str(marketplace_id),
            str(category_id),
            str(title),
            source_type=source_type,
            source_id=source_id,
            source_title=str(title),
        )
        remembered += 1
        marketplaces.add(str(marketplace_id))
        categories.add((str(marketplace_id), str(category_id)))
    return CategoryMemoryBackfillResult(
        shop_id=shop_id,
        scanned=len(rows),
        remembered=remembered,
        skipped=skipped,
        marketplaces=tuple(sorted(marketplaces)),
        categories=len(categories),
    )


def _source_type(provider: object, url: object) -> str:
    value = str(provider or "").strip().casefold().replace(" ", "")
    aliases = {
        "vevor": "vevor",
        "amazon": "amazon",
        "aliexpress": "aliexpress",
        "aosom": "aosom",
        "tbtrade": "tbtrade",
    }
    if value in aliases:
        return aliases[value]
    keys = known_source_keys(source_url=str(url or ""))
    return keys[0].partition(":")[0] if keys else value


def _source_id(source_type: str, reference: object, url: object, ebay_id: object) -> str:
    keys = known_source_keys(source_type=source_type, source_url=str(url or ""))
    for key in keys:
        kind, _, identifier = key.partition(":")
        if kind == source_type and identifier:
            return identifier
    return str(reference or ebay_id or "").strip()
