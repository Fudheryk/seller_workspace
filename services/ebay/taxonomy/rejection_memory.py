from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path

from projects.seller_workspace.core.database import DATABASE, connect_database, sqlite3
from projects.seller_workspace.services.ebay.taxonomy.resolver import normalize_taxonomy_query


UNVERSIONED_TREE = "__unversioned__"

TAXONOMY_REJECTION_MEMORY_SCHEMA = """
CREATE TABLE IF NOT EXISTS ebayTaxonomyQueryRejections (
    marketplaceId TEXT NOT NULL,
    categoryTreeVersion TEXT NOT NULL,
    normalizedQuery TEXT NOT NULL,
    sourceType TEXT NOT NULL,
    sourceId TEXT NOT NULL,
    categoryIdsJson TEXT NOT NULL,
    rejectionCount INTEGER NOT NULL DEFAULT 1 CHECK(rejectionCount > 0),
    firstRejectedAt INTEGER NOT NULL,
    lastRejectedAt INTEGER NOT NULL,
    lastProductDraftId INTEGER,
    PRIMARY KEY (
        marketplaceId, categoryTreeVersion, normalizedQuery, sourceType, sourceId
    )
);

CREATE INDEX IF NOT EXISTS idx_ebayTaxonomyQueryRejections_query
    ON ebayTaxonomyQueryRejections(
        marketplaceId, categoryTreeVersion, normalizedQuery
    );

CREATE INDEX IF NOT EXISTS idx_ebayTaxonomyQueryRejections_source
    ON ebayTaxonomyQueryRejections(
        marketplaceId, categoryTreeVersion, sourceType, sourceId, lastRejectedAt
    );
"""


@dataclass(frozen=True)
class RejectedTaxonomyQuery:
    marketplace_id: str
    category_tree_version: str
    normalized_query: str
    category_ids: tuple[str, ...]
    rejection_count: int
    last_rejected_at: int


class TaxonomyQueryRejectionMemory:
    """Persist deterministic Taxonomy searches that the category model rejected.

    eBay returns the same suggestions for an exact normalized query while the
    category tree version is unchanged. Remembering the rejection avoids
    replaying the same Taxonomy/LLM cycle for the same source product and for
    another model that proposes the same product-family term.
    """

    def __init__(self, database: str | Path = DATABASE, *, clock=time.time):
        self.database = database
        self.clock = clock

    def record_rejection(
        self,
        marketplace_id: str,
        query: str,
        category_ids: tuple[str, ...],
        *,
        source_type: str,
        source_id: str,
        product_draft_id: int | None = None,
    ) -> RejectedTaxonomyQuery | None:
        normalized_query = normalize_taxonomy_query(query)
        normalized_ids = tuple(
            dict.fromkeys(str(category_id).strip() for category_id in category_ids)
        )
        normalized_ids = tuple(category_id for category_id in normalized_ids if category_id)
        if not normalized_query or not normalized_ids:
            return None
        source_type = str(source_type or "unknown").strip().casefold() or "unknown"
        source_id = str(source_id or "unknown").strip() or "unknown"
        now = int(self.clock())
        with connect_database(self.database) as conn:
            self._ensure_schema(conn)
            tree_version = self._tree_version(conn, marketplace_id)
            row = conn.execute(
                """
                SELECT categoryIdsJson
                FROM ebayTaxonomyQueryRejections
                WHERE marketplaceId = ? AND categoryTreeVersion = ?
                  AND normalizedQuery = ? AND sourceType = ? AND sourceId = ?
                """,
                (
                    marketplace_id,
                    tree_version,
                    normalized_query,
                    source_type,
                    source_id,
                ),
            ).fetchone()
            previous_ids = self._decode_category_ids(row[0]) if row else ()
            merged_ids = tuple(dict.fromkeys((*previous_ids, *normalized_ids)))
            conn.execute(
                """
                INSERT INTO ebayTaxonomyQueryRejections (
                    marketplaceId, categoryTreeVersion, normalizedQuery,
                    sourceType, sourceId, categoryIdsJson, rejectionCount,
                    firstRejectedAt, lastRejectedAt, lastProductDraftId
                ) VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?, ?)
                ON CONFLICT(
                    marketplaceId, categoryTreeVersion, normalizedQuery,
                    sourceType, sourceId
                ) DO UPDATE SET
                    categoryIdsJson = excluded.categoryIdsJson,
                    rejectionCount = rejectionCount + 1,
                    lastRejectedAt = excluded.lastRejectedAt,
                    lastProductDraftId = excluded.lastProductDraftId
                """,
                (
                    marketplace_id,
                    tree_version,
                    normalized_query,
                    source_type,
                    source_id,
                    json.dumps(list(merged_ids)),
                    now,
                    now,
                    product_draft_id,
                ),
            )
        return self.get_rejection(marketplace_id, normalized_query)

    def get_rejection(
        self,
        marketplace_id: str,
        query: str,
    ) -> RejectedTaxonomyQuery | None:
        normalized_query = normalize_taxonomy_query(query)
        if not normalized_query:
            return None
        with connect_database(self.database) as conn:
            self._ensure_schema(conn)
            tree_version = self._tree_version(conn, marketplace_id)
            rows = conn.execute(
                """
                SELECT categoryIdsJson, rejectionCount, lastRejectedAt
                FROM ebayTaxonomyQueryRejections
                WHERE marketplaceId = ? AND categoryTreeVersion = ?
                  AND normalizedQuery = ?
                ORDER BY lastRejectedAt DESC
                """,
                (marketplace_id, tree_version, normalized_query),
            ).fetchall()
        if not rows:
            return None
        category_ids: list[str] = []
        for raw_ids, _, _ in rows:
            category_ids.extend(self._decode_category_ids(raw_ids))
        return RejectedTaxonomyQuery(
            marketplace_id=marketplace_id,
            category_tree_version=tree_version,
            normalized_query=normalized_query,
            category_ids=tuple(dict.fromkeys(category_ids)),
            rejection_count=sum(int(row[1]) for row in rows),
            last_rejected_at=max(int(row[2]) for row in rows),
        )

    def list_source_queries(
        self,
        marketplace_id: str,
        *,
        source_type: str,
        source_id: str,
        limit: int = 12,
    ) -> tuple[str, ...]:
        source_type = str(source_type or "unknown").strip().casefold() or "unknown"
        source_id = str(source_id or "unknown").strip() or "unknown"
        with connect_database(self.database) as conn:
            self._ensure_schema(conn)
            tree_version = self._tree_version(conn, marketplace_id)
            rows = conn.execute(
                """
                SELECT normalizedQuery
                FROM ebayTaxonomyQueryRejections
                WHERE marketplaceId = ? AND categoryTreeVersion = ?
                  AND sourceType = ? AND sourceId = ?
                ORDER BY lastRejectedAt DESC
                LIMIT ?
                """,
                (marketplace_id, tree_version, source_type, source_id, max(1, limit)),
            ).fetchall()
        return tuple(str(row[0]) for row in rows)

    def list_source_category_ids(
        self,
        marketplace_id: str,
        *,
        source_type: str,
        source_id: str,
    ) -> tuple[str, ...]:
        """Return categories already rejected for one exact supplier product."""

        source_type = str(source_type or "unknown").strip().casefold() or "unknown"
        source_id = str(source_id or "unknown").strip() or "unknown"
        with connect_database(self.database) as conn:
            self._ensure_schema(conn)
            tree_version = self._tree_version(conn, marketplace_id)
            rows = conn.execute(
                """
                SELECT categoryIdsJson
                FROM ebayTaxonomyQueryRejections
                WHERE marketplaceId = ? AND categoryTreeVersion = ?
                  AND sourceType = ? AND sourceId = ?
                ORDER BY lastRejectedAt DESC
                """,
                (marketplace_id, tree_version, source_type, source_id),
            ).fetchall()
        category_ids: list[str] = []
        for row in rows:
            category_ids.extend(self._decode_category_ids(row[0]))
        return tuple(dict.fromkeys(category_ids))

    def record_acceptance(self, marketplace_id: str, query: str) -> None:
        """A successful selection takes precedence over historical rejection."""

        normalized_query = normalize_taxonomy_query(query)
        if not normalized_query:
            return
        with connect_database(self.database) as conn:
            self._ensure_schema(conn)
            tree_version = self._tree_version(conn, marketplace_id)
            conn.execute(
                """
                DELETE FROM ebayTaxonomyQueryRejections
                WHERE marketplaceId = ? AND categoryTreeVersion = ?
                  AND normalizedQuery = ?
                """,
                (marketplace_id, tree_version, normalized_query),
            )

    @staticmethod
    def _ensure_schema(conn) -> None:
        conn.executescript(TAXONOMY_REJECTION_MEMORY_SCHEMA)

    @staticmethod
    def _tree_version(conn, marketplace_id: str) -> str:
        try:
            row = conn.execute(
                "SELECT categoryTreeVersion FROM ebayTaxonomyTrees WHERE marketplaceId = ?",
                (marketplace_id,),
            ).fetchone()
        except sqlite3.OperationalError:
            row = None
        return str(row[0]) if row and str(row[0]).strip() else UNVERSIONED_TREE

    @staticmethod
    def _decode_category_ids(raw: str) -> tuple[str, ...]:
        try:
            values = json.loads(raw)
        except (TypeError, json.JSONDecodeError):
            return ()
        if not isinstance(values, list):
            return ()
        return tuple(str(value) for value in values if str(value).strip())
