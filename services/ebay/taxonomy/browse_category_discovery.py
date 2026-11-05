from __future__ import annotations
from projects.seller_workspace.core.database import connect_database

import json
import re
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from projects.seller_workspace.core.database import DATABASE, sqlite3
from projects.seller_workspace.services.ebay.app_tokens import get_ebay_application_token
from projects.seller_workspace.services.ebay.listing.models import CanonicalProduct
from projects.seller_workspace.services.ebay.rest_client import EbayRestClient
from projects.seller_workspace.services.ebay.taxonomy.category_memory import product_family_signature
from projects.seller_workspace.services.ebay.taxonomy.resolver import normalize_taxonomy_query

BROWSE_API_PATH = "/buy/browse/v1/item_summary/search"
POSITIVE_TTL_SECONDS = 30 * 24 * 60 * 60
NEGATIVE_TTL_SECONDS = 6 * 60 * 60
MAX_SEARCH_PLANS = 2
MAX_CATEGORIES = 10

BROWSE_CATEGORY_SCHEMA = """
CREATE TABLE IF NOT EXISTS ebayBrowseCategoryDiscoveries (
    marketplaceId TEXT NOT NULL,
    queryKind TEXT NOT NULL,
    normalizedQuery TEXT NOT NULL,
    categoriesJson TEXT NOT NULL,
    resultCount INTEGER NOT NULL DEFAULT 0,
    fetchedAt INTEGER NOT NULL,
    PRIMARY KEY (marketplaceId, queryKind, normalizedQuery)
);

CREATE INDEX IF NOT EXISTS idx_ebayBrowseCategoryDiscoveries_fetched
    ON ebayBrowseCategoryDiscoveries(marketplaceId, fetchedAt);
"""


@dataclass(frozen=True)
class BrowseCategory:
    category_id: str
    name: str
    matching_items: int


@dataclass(frozen=True)
class BrowseCategoryDiscovery:
    marketplace_id: str
    query_kind: str
    query: str
    result_count: int
    categories: tuple[BrowseCategory, ...]
    cached: bool


class EbayBrowseClient:
    def __init__(self, rest_client: EbayRestClient | None = None):
        self.rest = rest_client or EbayRestClient(get_ebay_application_token)

    def search_categories(
        self,
        marketplace_id: str,
        *,
        query: str | None = None,
        gtin: str | None = None,
    ) -> dict:
        params: dict[str, object] = {
            "limit": 200,
            # MATCHING_ITEMS exposes each comparable listing's leafCategoryIds.
            # CATEGORY_REFINEMENTS is intentionally not used here: its
            # distributions can contain parent categories, which cannot be used
            # to create an Inventory offer.
            "fieldgroups": "MATCHING_ITEMS",
        }
        if gtin:
            params["gtin"] = gtin
        else:
            params["q"] = str(query or "").strip()
        return self.rest.get_json(
            BROWSE_API_PATH,
            params=params,
            marketplace_id=marketplace_id,
        )


class EbayBrowseCategoryDiscovery:
    """Infer listing categories from comparable active items on eBay."""

    def __init__(
        self,
        database: str | Path = DATABASE,
        client: EbayBrowseClient | None = None,
        *,
        clock=time.time,
    ):
        self.database = database
        self.client = client or EbayBrowseClient()
        self.clock = clock

    def discover(
        self,
        marketplace_id: str,
        source: CanonicalProduct,
    ) -> BrowseCategoryDiscovery | None:
        for kind, query in _search_plans(source)[:MAX_SEARCH_PLANS]:
            cached = self._cached(marketplace_id, kind, query)
            if cached is not None:
                if cached.categories:
                    return cached
                continue
            payload = self.client.search_categories(
                marketplace_id,
                gtin=query if kind == "gtin" else None,
                query=query if kind != "gtin" else None,
            )
            discovery = _parse_discovery(
                marketplace_id,
                kind,
                query,
                payload,
                cached=False,
            )
            self._save(discovery)
            if discovery.categories:
                return discovery
        return None

    def _cached(
        self, marketplace_id: str, kind: str, query: str
    ) -> BrowseCategoryDiscovery | None:
        normalized = normalize_taxonomy_query(query)
        now = int(self.clock())
        with connect_database(self.database) as conn:
            self._ensure_schema(conn)
            row = conn.execute(
                """
                SELECT categoriesJson, resultCount, fetchedAt
                FROM ebayBrowseCategoryDiscoveries
                WHERE marketplaceId=? AND queryKind=? AND normalizedQuery=?
                """,
                (marketplace_id, kind, normalized),
            ).fetchone()
        if row is None:
            return None
        categories = _decode_categories(row[0])
        # A Browse response with matching items but no decoded category is not a
        # genuine negative result. Older parsers missed leafCategoryIds and
        # dominantCategoryId, so keeping such rows for the negative TTL would
        # hide useful eBay evidence after a parser fix.
        if not categories and int(row[1]) > 0:
            return None
        ttl = POSITIVE_TTL_SECONDS if categories else NEGATIVE_TTL_SECONDS
        if int(row[2]) + ttl < now:
            return None
        return BrowseCategoryDiscovery(
            marketplace_id,
            kind,
            query,
            int(row[1]),
            categories,
            True,
        )

    def _save(self, discovery: BrowseCategoryDiscovery) -> None:
        now = int(self.clock())
        payload = [
            {
                "category_id": item.category_id,
                "name": item.name,
                "matching_items": item.matching_items,
            }
            for item in discovery.categories
        ]
        with connect_database(self.database) as conn:
            self._ensure_schema(conn)
            conn.execute(
                """
                INSERT INTO ebayBrowseCategoryDiscoveries (
                    marketplaceId, queryKind, normalizedQuery,
                    categoriesJson, resultCount, fetchedAt
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(marketplaceId, queryKind, normalizedQuery)
                DO UPDATE SET categoriesJson=excluded.categoriesJson,
                              resultCount=excluded.resultCount,
                              fetchedAt=excluded.fetchedAt
                """,
                (
                    discovery.marketplace_id,
                    discovery.query_kind,
                    normalize_taxonomy_query(discovery.query),
                    json.dumps(payload, ensure_ascii=False),
                    discovery.result_count,
                    now,
                ),
            )

    @staticmethod
    def _ensure_schema(conn) -> None:
        conn.executescript(BROWSE_CATEGORY_SCHEMA)


def _search_plans(source: CanonicalProduct) -> tuple[tuple[str, str], ...]:
    facts = {
        str(key).strip().casefold(): str(value).strip()
        for key, value in source.facts.items()
        if value is not None and str(value).strip()
    }
    plans: list[tuple[str, str]] = []
    for key in ("gtin", "ean", "upc", "isbn"):
        value = re.sub(r"\D", "", facts.get(key, ""))
        if len(value) in {8, 10, 12, 13, 14}:
            plans.append(("gtin", value))
            break
    mpn = facts.get("mpn") or facts.get("manufacturer part number")
    if mpn and mpn.casefold() not in {"n/a", "na", "none", "does not apply", "nicht zutreffend"}:
        brand = facts.get("brand") or facts.get("marke") or ""
        plans.append(("mpn", " ".join(value for value in (brand, mpn) if value)))
    product_type = facts.get("product_type") or facts.get("product type") or facts.get("type")
    if product_type:
        plans.append(("product_type", product_type[:120]))
    family = product_family_signature(source.title, max_tokens=8)
    if family:
        plans.append(("title_family", family[:120]))
    unique: list[tuple[str, str]] = []
    seen = set()
    for kind, query in plans:
        key = (kind, normalize_taxonomy_query(query))
        if key[1] and key not in seen:
            unique.append((kind, query))
            seen.add(key)
    return tuple(unique)


def _parse_discovery(
    marketplace_id: str,
    kind: str,
    query: str,
    payload: dict,
    *,
    cached: bool,
) -> BrowseCategoryDiscovery:
    counts: Counter[str] = Counter()
    names: dict[str, str] = {}
    raw_items = payload.get("itemSummaries")
    items = raw_items if isinstance(raw_items, list) else []
    for item in items:
        if not isinstance(item, dict):
            continue
        raw_categories = item.get("categories")
        item_category_names: dict[str, str] = {}
        if isinstance(raw_categories, list):
            for category in raw_categories:
                if not isinstance(category, dict):
                    continue
                category_id = str(category.get("categoryId") or "").strip()
                if not category_id or category_id == "0":
                    continue
                name = str(category.get("categoryName") or "").strip()
                if name:
                    item_category_names[category_id] = name
                    names[category_id] = name
        raw_leaf_ids = item.get("leafCategoryIds")
        valid_leaf_ids = []
        if isinstance(raw_leaf_ids, list):
            valid_leaf_ids = [
                str(raw_id or "").strip()
                for raw_id in raw_leaf_ids
                if str(raw_id or "").strip() not in {"", "0"}
            ]
        if valid_leaf_ids:
            for category_id in valid_leaf_ids[:2]:
                counts[category_id] += 1
                if category_id in item_category_names:
                    names[category_id] = item_category_names[category_id]
        elif item_category_names:
            # Compatibility fallback for older Browse payloads without
            # leafCategoryIds. The last category is the most specific entry in
            # the hierarchy returned for an item.
            for category_id in list(item_category_names)[-1:]:
                counts[category_id] += 1
        elif isinstance(raw_leaf_ids, list):
            for raw_id in raw_leaf_ids[:1]:
                category_id = str(raw_id or "").strip()
                if category_id and category_id != "0":
                    counts[category_id] += 1

    dominant_id = ""
    refinement = payload.get("refinement")
    if isinstance(refinement, dict):
        dominant_id = str(refinement.get("dominantCategoryId") or "").strip()
        distributions = refinement.get("categoryDistributions")
        if isinstance(distributions, list):
            for distribution in distributions:
                if not isinstance(distribution, dict):
                    continue
                category_id = str(distribution.get("categoryId") or "").strip()
                if not category_id or category_id == "0":
                    continue
                counts[category_id] += max(
                    1, _integer(distribution.get("matchCount"))
                )
                category_name = str(
                    distribution.get("categoryName") or ""
                ).strip()
                if category_name:
                    names[category_id] = category_name
        dominant = refinement.get("dominantCategory")
        if isinstance(dominant, dict):
            dominant_id = str(dominant.get("categoryId") or dominant_id).strip()
            dominant_name = str(dominant.get("categoryName") or "").strip()
            if dominant_id and dominant_id != "0" and dominant_name:
                names[dominant_id] = dominant_name
        if dominant_id and dominant_id != "0":
            counts[dominant_id] += max(1, len(items))

    ranked = sorted(
        counts,
        key=lambda category_id: (
            category_id != dominant_id,
            -counts[category_id],
            category_id,
        ),
    )[:MAX_CATEGORIES]
    categories = tuple(
        BrowseCategory(category_id, names.get(category_id, ""), counts[category_id])
        for category_id in ranked
    )
    result_count = _integer(payload.get("total"), default=len(items))
    return BrowseCategoryDiscovery(
        marketplace_id,
        kind,
        query,
        result_count,
        categories,
        cached,
    )


def _decode_categories(raw: str) -> tuple[BrowseCategory, ...]:
    try:
        values = json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return ()
    if not isinstance(values, list):
        return ()
    result = []
    for value in values:
        if not isinstance(value, dict):
            continue
        category_id = str(value.get("category_id") or "").strip()
        if category_id:
            result.append(
                BrowseCategory(
                    category_id,
                    str(value.get("name") or ""),
                    _integer(value.get("matching_items")),
                )
            )
    return tuple(result)


def _integer(value, *, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default
