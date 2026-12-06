from __future__ import annotations
from projects.seller_workspace.core.database import connect_database

import json
from dataclasses import dataclass
from pathlib import Path

from projects.seller_workspace.core.database import DATABASE, sqlite3
from projects.seller_workspace.services.ebay.listing.models import (
    DEFAULT_ASPECT_VALUE_MAX_LENGTH,
    AspectDefinition,
    CategoryCandidate,
    ListingContractError,
)


@dataclass(frozen=True)
class CategoryTreeMetadata:
    marketplace_id: str
    category_tree_id: str
    category_tree_version: str
    checked_at: int


@dataclass(frozen=True)
class CachedCategoryQuery:
    category_ids: tuple[str, ...]
    result_count: int
    fetched_at: int


@dataclass(frozen=True)
class TaxonomyCategoryRecord:
    category_id: str
    parent_category_id: str | None
    name: str
    path: tuple[str, ...]
    level: int
    leaf: bool


@dataclass(frozen=True)
class TaxonomyApiCallCounter:
    operation: str
    call_count: int
    last_called_at: int


@dataclass(frozen=True)
class TaxonomyCacheStats:
    marketplace_id: str
    category_tree_id: str
    category_tree_version: str
    checked_at: int
    current_categories: int
    all_categories: int
    current_queries: int
    all_queries: int
    positive_queries: int
    negative_queries: int
    api_calls: tuple[TaxonomyApiCallCounter, ...]


@dataclass(frozen=True)
class CategoryMappingRecord:
    source_type: str
    source_product_type: str
    marketplace_id: str
    category_id: str
    category_tree_version: str
    validated_count: int
    last_validated_at: int


@dataclass(frozen=True)
class TaxonomyAspectRecord:
    definition: AspectDefinition
    usage: str
    data_type: str
    variation_specific: bool


@dataclass(frozen=True)
class CachedTaxonomyAspects:
    definitions: tuple[AspectDefinition, ...]
    cached_at: int


class TaxonomyRepository:
    def __init__(self, database: str | Path = DATABASE):
        self.database = database

    def get_tree_metadata(self, marketplace_id: str) -> CategoryTreeMetadata | None:
        with connect_database(self.database) as conn:
            row = conn.execute(
                """
                SELECT marketplaceId, categoryTreeId, categoryTreeVersion, checkedAt
                FROM ebayTaxonomyTrees WHERE marketplaceId = ?
                """,
                (marketplace_id,),
            ).fetchone()
        if not row:
            return None
        return CategoryTreeMetadata(str(row[0]), str(row[1]), str(row[2]), int(row[3]))

    def save_tree_metadata(self, metadata: CategoryTreeMetadata) -> None:
        with connect_database(self.database) as conn:
            conn.execute(
                """
                INSERT INTO ebayTaxonomyTrees (
                    marketplaceId, categoryTreeId, categoryTreeVersion, checkedAt
                ) VALUES (?, ?, ?, ?)
                ON CONFLICT(marketplaceId) DO UPDATE SET
                    categoryTreeId = excluded.categoryTreeId,
                    categoryTreeVersion = excluded.categoryTreeVersion,
                    checkedAt = excluded.checkedAt
                """,
                (
                    metadata.marketplace_id,
                    metadata.category_tree_id,
                    metadata.category_tree_version,
                    metadata.checked_at,
                ),
            )

    def get_category_mapping(
        self,
        source_type: str,
        source_product_type: str,
        marketplace_id: str,
    ) -> CategoryMappingRecord | None:
        """Return the exact provider/product-type mapping, if one exists."""

        with connect_database(self.database) as conn:
            row = conn.execute(
                """
                SELECT sourceType, sourceProductType, marketplaceId, categoryId,
                       categoryTreeVersion, validatedCount, lastValidatedAt
                FROM ebayCategoryMappings
                WHERE sourceType = ? AND sourceProductType = ? AND marketplaceId = ?
                """,
                (source_type, source_product_type, marketplace_id),
            ).fetchone()
        if not row:
            return None
        return CategoryMappingRecord(
            source_type=str(row[0]),
            source_product_type=str(row[1]),
            marketplace_id=str(row[2]),
            category_id=str(row[3]),
            category_tree_version=str(row[4]),
            validated_count=int(row[5]),
            last_validated_at=int(row[6]),
        )

    def validate_category_mapping(
        self,
        source_type: str,
        source_product_type: str,
        marketplace_id: str,
        category_id: str,
        tree_version: str,
        validated_at: int,
    ) -> CategoryMappingRecord:
        """Record one explicit human validation; conflicting categories reset confidence."""

        with connect_database(self.database) as conn:
            conn.execute(
                """
                INSERT INTO ebayCategoryMappings (
                    sourceType, sourceProductType, marketplaceId, categoryId,
                    categoryTreeVersion, validatedCount, lastValidatedAt
                ) VALUES (?, ?, ?, ?, ?, 1, ?)
                ON CONFLICT(sourceType, sourceProductType, marketplaceId) DO UPDATE SET
                    categoryId = excluded.categoryId,
                    categoryTreeVersion = excluded.categoryTreeVersion,
                    validatedCount = CASE
                        WHEN ebayCategoryMappings.categoryId = excluded.categoryId
                         AND ebayCategoryMappings.categoryTreeVersion = excluded.categoryTreeVersion
                        THEN ebayCategoryMappings.validatedCount + 1
                        ELSE 1
                    END,
                    lastValidatedAt = excluded.lastValidatedAt
                """,
                (
                    source_type,
                    source_product_type,
                    marketplace_id,
                    category_id,
                    tree_version,
                    validated_at,
                ),
            )
        mapping = self.get_category_mapping(source_type, source_product_type, marketplace_id)
        if mapping is None:
            raise ListingContractError("unable to reload validated category mapping")
        return mapping

    def list_category_mappings(self) -> tuple[CategoryMappingRecord, ...]:
        with connect_database(self.database) as conn:
            rows = conn.execute(
                """
                SELECT sourceType, sourceProductType, marketplaceId, categoryId,
                       categoryTreeVersion, validatedCount, lastValidatedAt
                FROM ebayCategoryMappings
                ORDER BY marketplaceId, sourceType, sourceProductType
                """
            ).fetchall()
        return tuple(
            CategoryMappingRecord(
                source_type=str(row[0]),
                source_product_type=str(row[1]),
                marketplace_id=str(row[2]),
                category_id=str(row[3]),
                category_tree_version=str(row[4]),
                validated_count=int(row[5]),
                last_validated_at=int(row[6]),
            )
            for row in rows
        )

    def record_api_call(self, marketplace_id: str, operation: str, called_at: int) -> None:
        with connect_database(self.database) as conn:
            conn.execute(
                """
                INSERT INTO ebayTaxonomyApiCalls (
                    marketplaceId, operation, callCount, lastCalledAt
                ) VALUES (?, ?, 1, ?)
                ON CONFLICT(marketplaceId, operation) DO UPDATE SET
                    callCount = callCount + 1,
                    lastCalledAt = excluded.lastCalledAt
                """,
                (marketplace_id, operation, called_at),
            )

    def get_cache_stats(self, marketplace_id: str | None = None) -> tuple[TaxonomyCacheStats, ...]:
        parameters: tuple[str, ...] = ()
        marketplace_filter = ""
        if marketplace_id:
            marketplace_filter = "WHERE marketplaceId = ?"
            parameters = (marketplace_id,)
        with connect_database(self.database) as conn:
            trees = conn.execute(
                f"""
                SELECT marketplaceId, categoryTreeId, categoryTreeVersion, checkedAt
                FROM ebayTaxonomyTrees
                {marketplace_filter}
                ORDER BY marketplaceId
                """,
                parameters,
            ).fetchall()
            stats = []
            for raw_marketplace, tree_id, tree_version, checked_at in trees:
                counts = conn.execute(
                    """
                    SELECT
                        (SELECT COUNT(*) FROM ebayTaxonomyCategories
                         WHERE marketplaceId = ? AND categoryTreeVersion = ?),
                        (SELECT COUNT(*) FROM ebayTaxonomyCategories
                         WHERE marketplaceId = ?),
                        (SELECT COUNT(*) FROM ebayTaxonomyQueries
                         WHERE marketplaceId = ? AND categoryTreeVersion = ?),
                        (SELECT COUNT(*) FROM ebayTaxonomyQueries
                         WHERE marketplaceId = ?),
                        (SELECT COUNT(*) FROM ebayTaxonomyQueries
                         WHERE marketplaceId = ? AND categoryTreeVersion = ? AND resultCount > 0),
                        (SELECT COUNT(*) FROM ebayTaxonomyQueries
                         WHERE marketplaceId = ? AND categoryTreeVersion = ? AND resultCount = 0)
                    """,
                    (
                        raw_marketplace,
                        tree_version,
                        raw_marketplace,
                        raw_marketplace,
                        tree_version,
                        raw_marketplace,
                        raw_marketplace,
                        tree_version,
                        raw_marketplace,
                        tree_version,
                    ),
                ).fetchone()
                counter_rows = conn.execute(
                    """
                    SELECT operation, callCount, lastCalledAt
                    FROM ebayTaxonomyApiCalls
                    WHERE marketplaceId = ?
                    ORDER BY operation
                    """,
                    (raw_marketplace,),
                ).fetchall()
                stats.append(
                    TaxonomyCacheStats(
                        marketplace_id=str(raw_marketplace),
                        category_tree_id=str(tree_id),
                        category_tree_version=str(tree_version),
                        checked_at=int(checked_at),
                        current_categories=int(counts[0]),
                        all_categories=int(counts[1]),
                        current_queries=int(counts[2]),
                        all_queries=int(counts[3]),
                        positive_queries=int(counts[4]),
                        negative_queries=int(counts[5]),
                        api_calls=tuple(
                            TaxonomyApiCallCounter(str(row[0]), int(row[1]), int(row[2])) for row in counter_rows
                        ),
                    )
                )
        return tuple(stats)

    def get_query(
        self,
        marketplace_id: str,
        normalized_query: str,
        tree_version: str,
    ) -> CachedCategoryQuery | None:
        with connect_database(self.database) as conn:
            row = conn.execute(
                """
                SELECT categoryIdsJson, resultCount, fetchedAt
                FROM ebayTaxonomyQueries
                WHERE marketplaceId = ? AND normalizedQuery = ?
                  AND categoryTreeVersion = ?
                """,
                (marketplace_id, normalized_query, tree_version),
            ).fetchone()
        if not row:
            return None
        category_ids = json.loads(row[0])
        if not isinstance(category_ids, list) or any(not isinstance(value, str) for value in category_ids):
            raise ListingContractError("cached Taxonomy query category IDs are invalid")
        return CachedCategoryQuery(tuple(category_ids), int(row[1]), int(row[2]))

    def save_query_and_categories(
        self,
        marketplace_id: str,
        normalized_query: str,
        tree_version: str,
        categories: tuple[TaxonomyCategoryRecord, ...],
        result_category_ids: tuple[str, ...],
        fetched_at: int,
    ) -> None:
        with connect_database(self.database) as conn:
            for category in categories:
                self._upsert_category(conn, marketplace_id, tree_version, category, fetched_at)
            conn.execute(
                """
                INSERT INTO ebayTaxonomyQueries (
                    marketplaceId, normalizedQuery, categoryTreeVersion,
                    categoryIdsJson, resultCount, fetchedAt
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(marketplaceId, normalizedQuery, categoryTreeVersion) DO UPDATE SET
                    categoryIdsJson = excluded.categoryIdsJson,
                    resultCount = excluded.resultCount,
                    fetchedAt = excluded.fetchedAt
                """,
                (
                    marketplace_id,
                    normalized_query,
                    tree_version,
                    json.dumps(list(result_category_ids)),
                    len(result_category_ids),
                    fetched_at,
                ),
            )

    def save_categories(
        self,
        marketplace_id: str,
        tree_version: str,
        categories: tuple[TaxonomyCategoryRecord, ...],
        cached_at: int,
    ) -> None:
        with connect_database(self.database) as conn:
            for category in categories:
                self._upsert_category(conn, marketplace_id, tree_version, category, cached_at)

    def replace_complete_tree_categories(
        self,
        marketplace_id: str,
        tree_version: str,
        categories: tuple[TaxonomyCategoryRecord, ...],
        cached_at: int,
    ) -> None:
        """Atomically replace a complete tree, removing partial-cache remnants."""

        if not categories or sum(category.level == 0 for category in categories) != 1:
            raise ListingContractError("a complete Taxonomy tree must contain exactly one level-0 root")
        with connect_database(self.database) as conn:
            conn.execute(
                "DELETE FROM ebayTaxonomyCategories WHERE marketplaceId=? AND categoryTreeVersion=?",
                (marketplace_id, tree_version),
            )
            for category in categories:
                self._upsert_category(conn, marketplace_id, tree_version, category, cached_at)

    def has_complete_tree(self, marketplace_id: str, tree_version: str) -> bool:
        with connect_database(self.database) as conn:
            row = conn.execute(
                """SELECT COUNT(*) FROM ebayTaxonomyCategories
                    WHERE marketplaceId=? AND categoryTreeVersion=? AND level=0""",
                (marketplace_id, tree_version),
            ).fetchone()
        return bool(row and int(row[0]) == 1)

    def invalidate_categories(
        self,
        marketplace_id: str,
        tree_version: str,
        category_ids: tuple[str, ...],
    ) -> int:
        """Remove expired categories and every cached query that references them."""

        if not category_ids:
            return 0
        expired_ids = set(category_ids)
        placeholders = ",".join("?" for _ in category_ids)
        with connect_database(self.database) as conn:
            query_rows = conn.execute(
                """
                SELECT normalizedQuery, categoryIdsJson
                FROM ebayTaxonomyQueries
                WHERE marketplaceId = ? AND categoryTreeVersion = ?
                """,
                (marketplace_id, tree_version),
            ).fetchall()
            invalid_queries = []
            for normalized_query, raw_category_ids in query_rows:
                cached_ids = json.loads(raw_category_ids)
                if not isinstance(cached_ids, list) or any(not isinstance(value, str) for value in cached_ids):
                    raise ListingContractError("cached Taxonomy query category IDs are invalid")
                if expired_ids.intersection(cached_ids):
                    invalid_queries.append(str(normalized_query))
            conn.executemany(
                """
                DELETE FROM ebayTaxonomyQueries
                WHERE marketplaceId = ? AND normalizedQuery = ?
                  AND categoryTreeVersion = ?
                """,
                [(marketplace_id, query, tree_version) for query in invalid_queries],
            )
            cursor = conn.execute(
                f"""
                DELETE FROM ebayTaxonomyCategories
                WHERE marketplaceId = ? AND categoryTreeVersion = ?
                  AND categoryId IN ({placeholders})
                """,
                (marketplace_id, tree_version, *category_ids),
            )
            conn.execute(
                f"""
                DELETE FROM ebayTaxonomyCategoryAspects
                WHERE marketplaceId = ? AND categoryTreeVersion = ?
                  AND categoryId IN ({placeholders})
                """,
                (marketplace_id, tree_version, *category_ids),
            )
            conn.execute(
                f"""
                DELETE FROM ebayTaxonomyAspectCaches
                WHERE marketplaceId = ? AND categoryTreeVersion = ?
                  AND categoryId IN ({placeholders})
                """,
                (marketplace_id, tree_version, *category_ids),
            )
        return cursor.rowcount

    def get_category_aspects(
        self,
        marketplace_id: str,
        tree_version: str,
        category_id: str,
    ) -> CachedTaxonomyAspects | None:
        with connect_database(self.database) as conn:
            cache_row = conn.execute(
                """
                SELECT cachedAt FROM ebayTaxonomyAspectCaches
                WHERE marketplaceId = ? AND categoryId = ?
                  AND categoryTreeVersion = ?
                """,
                (marketplace_id, category_id, tree_version),
            ).fetchone()
            if not cache_row:
                return None
            rows = conn.execute(
                """
                SELECT name, required, mode, cardinality, maxLength, allowedValuesJson,
                       usage, dataType, variationSpecific
                FROM ebayTaxonomyCategoryAspects
                WHERE marketplaceId = ? AND categoryId = ?
                  AND categoryTreeVersion = ?
                ORDER BY name
                """,
                (marketplace_id, category_id, tree_version),
            ).fetchall()
        definitions = []
        for (
            name, required, mode, cardinality, max_length, raw_allowed_values,
            usage, data_type, variation_specific,
        ) in rows:
            allowed_values = json.loads(raw_allowed_values)
            if not isinstance(allowed_values, list) or any(not isinstance(value, str) for value in allowed_values):
                raise ListingContractError("cached Taxonomy aspect allowed values are invalid")
            definitions.append(
                AspectDefinition(
                    name=str(name),
                    required=bool(required),
                    mode=str(mode),
                    cardinality=str(cardinality),
                    allowed_values=tuple(allowed_values),
                    max_length=int(max_length) if max_length is not None else DEFAULT_ASPECT_VALUE_MAX_LENGTH,
                    usage=str(usage or ("REQUIRED" if required else "OPTIONAL")),
                    data_type=str(data_type or "STRING"),
                    variation_specific=bool(variation_specific),
                )
            )
        return CachedTaxonomyAspects(tuple(definitions), int(cache_row[0]))

    def replace_category_aspects(
        self,
        marketplace_id: str,
        tree_version: str,
        category_id: str,
        aspects: tuple[TaxonomyAspectRecord, ...],
        cached_at: int,
    ) -> None:
        with connect_database(self.database) as conn:
            conn.execute(
                """
                DELETE FROM ebayTaxonomyCategoryAspects
                WHERE marketplaceId = ? AND categoryId = ?
                  AND categoryTreeVersion = ?
                """,
                (marketplace_id, category_id, tree_version),
            )
            conn.executemany(
                """
                INSERT INTO ebayTaxonomyCategoryAspects (
                    marketplaceId, categoryId, categoryTreeVersion, name,
                    required, usage, dataType, mode, cardinality,
                    maxLength, allowedValuesJson, variationSpecific, cachedAt
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        marketplace_id,
                        category_id,
                        tree_version,
                        aspect.definition.name,
                        int(aspect.definition.required),
                        aspect.usage,
                        aspect.data_type,
                        aspect.definition.mode,
                        aspect.definition.cardinality,
                        aspect.definition.max_length,
                        json.dumps(list(aspect.definition.allowed_values), ensure_ascii=False),
                        int(aspect.variation_specific),
                        cached_at,
                    )
                    for aspect in aspects
                ],
            )
            conn.execute(
                """
                INSERT INTO ebayTaxonomyAspectCaches (
                    marketplaceId, categoryId, categoryTreeVersion, cachedAt
                ) VALUES (?, ?, ?, ?)
                ON CONFLICT(marketplaceId, categoryId, categoryTreeVersion) DO UPDATE SET
                    cachedAt = excluded.cachedAt
                """,
                (marketplace_id, category_id, tree_version, cached_at),
            )

    def invalidate_category_aspects(
        self,
        marketplace_id: str,
        tree_version: str,
        category_id: str,
    ) -> None:
        with connect_database(self.database) as conn:
            conn.execute(
                """
                DELETE FROM ebayTaxonomyCategoryAspects
                WHERE marketplaceId = ? AND categoryId = ?
                  AND categoryTreeVersion = ?
                """,
                (marketplace_id, category_id, tree_version),
            )
            conn.execute(
                """
                DELETE FROM ebayTaxonomyAspectCaches
                WHERE marketplaceId = ? AND categoryId = ?
                  AND categoryTreeVersion = ?
                """,
                (marketplace_id, category_id, tree_version),
            )

    def get_category(
        self,
        marketplace_id: str,
        tree_version: str,
        category_id: str,
    ) -> CategoryCandidate | None:
        values = self.get_categories(marketplace_id, tree_version, (category_id,))
        return values[0] if values else None

    def get_categories(
        self,
        marketplace_id: str,
        tree_version: str,
        category_ids: tuple[str, ...],
    ) -> tuple[CategoryCandidate, ...]:
        if not category_ids:
            return ()
        placeholders = ",".join("?" for _ in category_ids)
        with connect_database(self.database) as conn:
            rows = conn.execute(
                f"""
                SELECT categoryId, name, pathJson, leaf
                FROM ebayTaxonomyCategories
                WHERE marketplaceId = ? AND categoryTreeVersion = ?
                  AND categoryId IN ({placeholders})
                """,
                (marketplace_id, tree_version, *category_ids),
            ).fetchall()
        by_id = {str(row[0]): self._candidate_from_row(row) for row in rows}
        return tuple(by_id[category_id] for category_id in category_ids if category_id in by_id)

    def list_leaf_categories(
        self,
        marketplace_id: str,
        tree_version: str,
    ) -> tuple[CategoryCandidate, ...]:
        """Return the complete local leaf corpus for deterministic retrieval."""

        with connect_database(self.database) as conn:
            rows = conn.execute(
                """
                SELECT categoryId, name, pathJson, leaf
                FROM ebayTaxonomyCategories
                WHERE marketplaceId = ? AND categoryTreeVersion = ? AND leaf = 1
                ORDER BY categoryId
                """,
                (marketplace_id, tree_version),
            ).fetchall()
        return tuple(self._candidate_from_row(row) for row in rows)

    @staticmethod
    def _upsert_category(conn, marketplace_id, tree_version, category, cached_at) -> None:
        conn.execute(
            """
            INSERT INTO ebayTaxonomyCategories (
                marketplaceId, categoryId, categoryTreeVersion, parentCategoryId,
                name, pathJson, level, leaf, confirmed, cachedAt
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
            ON CONFLICT(marketplaceId, categoryId, categoryTreeVersion) DO UPDATE SET
                parentCategoryId = CASE
                    WHEN json_array_length(excluded.pathJson) >
                         json_array_length(ebayTaxonomyCategories.pathJson)
                    THEN excluded.parentCategoryId
                    ELSE ebayTaxonomyCategories.parentCategoryId END,
                name = excluded.name,
                pathJson = CASE
                    WHEN json_array_length(excluded.pathJson) >
                         json_array_length(ebayTaxonomyCategories.pathJson)
                    THEN excluded.pathJson
                    ELSE ebayTaxonomyCategories.pathJson END,
                level = MAX(ebayTaxonomyCategories.level, excluded.level),
                leaf = CASE
                    WHEN json_array_length(excluded.pathJson) >
                         json_array_length(ebayTaxonomyCategories.pathJson)
                    THEN excluded.leaf
                    ELSE ebayTaxonomyCategories.leaf END,
                confirmed = 1,
                cachedAt = excluded.cachedAt
            """,
            (
                marketplace_id,
                category.category_id,
                tree_version,
                category.parent_category_id,
                category.name,
                json.dumps(list(category.path), ensure_ascii=False),
                category.level,
                int(category.leaf),
                cached_at,
            ),
        )

    @staticmethod
    def _candidate_from_row(row) -> CategoryCandidate:
        path = json.loads(row[2])
        if not isinstance(path, list) or any(not isinstance(value, str) for value in path):
            raise ListingContractError("cached Taxonomy category path is invalid")
        return CategoryCandidate(str(row[0]), str(row[1]), tuple(path), bool(row[3]))
