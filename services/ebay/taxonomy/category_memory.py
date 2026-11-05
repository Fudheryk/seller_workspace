from __future__ import annotations
from projects.seller_workspace.core.database import connect_database

import json
import re
import time
from dataclasses import dataclass
from pathlib import Path

from projects.seller_workspace.core.database import DATABASE, sqlite3
from projects.seller_workspace.services.ebay.taxonomy.rejection_memory import UNVERSIONED_TREE
from projects.seller_workspace.services.ebay.taxonomy.resolver import normalize_taxonomy_query


CATEGORY_MEMORY_SCHEMA = """
CREATE TABLE IF NOT EXISTS ebayTaxonomyCategoryMemory (
    marketplaceId TEXT NOT NULL,
    categoryTreeVersion TEXT NOT NULL,
    familyKey TEXT NOT NULL,
    categoryId TEXT NOT NULL,
    winningQuery TEXT NOT NULL,
    sourceIdsJson TEXT NOT NULL,
    successCount INTEGER NOT NULL DEFAULT 1 CHECK(successCount > 0),
    firstAcceptedAt INTEGER NOT NULL,
    lastAcceptedAt INTEGER NOT NULL,
    PRIMARY KEY (marketplaceId, categoryTreeVersion, familyKey, categoryId)
);

CREATE INDEX IF NOT EXISTS idx_ebayTaxonomyCategoryMemory_lookup
    ON ebayTaxonomyCategoryMemory(
        marketplaceId, categoryTreeVersion, familyKey, lastAcceptedAt
    );
"""

_UNIT_TOKEN = re.compile(
    r"^(?:mm|cm|m|km|g|kg|lb|lbs|oz|ml|l|w|kw|v|a|n|nm|mah|ah|hz|psi|bar|cfm|btu|rpm|u/min|zoll|inch|in)$",
    re.IGNORECASE,
)


def product_family_signature(title: str, *, max_tokens: int = 6) -> str:
    """Return a conservative family key while ignoring common variant data."""

    normalized = normalize_taxonomy_query(title)
    tokens = []
    for token in normalized.split():
        compact = token.strip("-_/.,:;()[]{}")
        # Dimensions, power, capacities and model references distinguish variants,
        # not product families. Compound values such as 1450-w or 20x30cm must
        # therefore be ignored as well.
        if (
            not compact
            or any(character.isdigit() for character in compact)
            or _UNIT_TOKEN.fullmatch(compact)
        ):
            continue
        tokens.append(compact)
        if len(tokens) >= max_tokens:
            break
    return " ".join(tokens)


@dataclass(frozen=True)
class RememberedCategory:
    marketplace_id: str
    category_tree_version: str
    family_key: str
    category_id: str
    winning_query: str
    success_count: int
    distinct_source_count: int
    last_accepted_at: int


class TaxonomyCategoryMemory:
    """Remember accepted product-family/category mappings without prompt bloat."""

    def __init__(self, database: str | Path = DATABASE, *, clock=time.time):
        self.database = database
        self.clock = clock

    def remember(
        self,
        marketplace_id: str,
        category_id: str,
        winning_query: str,
        *,
        source_type: str,
        source_id: str,
        source_title: str,
    ) -> None:
        normalized_query = normalize_taxonomy_query(winning_query)
        title_family = product_family_signature(source_title)
        keys = []
        if normalized_query:
            keys.append(f"query:{normalized_query}")
        if title_family:
            keys.append(f"title:{title_family}")
        if not keys or not str(category_id).strip():
            return
        source_key = f"{str(source_type or 'unknown').casefold()}:{str(source_id or 'unknown')}"
        now = int(self.clock())
        with connect_database(self.database) as conn:
            self._ensure_schema(conn)
            tree_version = self._tree_version(conn, marketplace_id)
            for family_key in dict.fromkeys(keys):
                row = conn.execute(
                    """
                    SELECT sourceIdsJson
                    FROM ebayTaxonomyCategoryMemory
                    WHERE marketplaceId=? AND categoryTreeVersion=?
                      AND familyKey=? AND categoryId=?
                    """,
                    (marketplace_id, tree_version, family_key, str(category_id)),
                ).fetchone()
                source_ids = list(self._decode_sources(row[0])) if row else []
                is_new_source = source_key not in source_ids
                if source_key not in source_ids:
                    source_ids.append(source_key)
                source_ids = source_ids[-50:]
                conn.execute(
                    """
                    INSERT INTO ebayTaxonomyCategoryMemory (
                        marketplaceId, categoryTreeVersion, familyKey, categoryId,
                        winningQuery, sourceIdsJson, successCount,
                        firstAcceptedAt, lastAcceptedAt
                    ) VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?)
                    ON CONFLICT(
                        marketplaceId, categoryTreeVersion, familyKey, categoryId
                    ) DO UPDATE SET
                        winningQuery=excluded.winningQuery,
                        sourceIdsJson=excluded.sourceIdsJson,
                        successCount=successCount + ?,
                        lastAcceptedAt=excluded.lastAcceptedAt
                    """,
                    (
                        marketplace_id,
                        tree_version,
                        family_key,
                        str(category_id),
                        normalized_query,
                        json.dumps(source_ids, ensure_ascii=False),
                        now,
                        now,
                        1 if is_new_source else 0,
                    ),
                )

    def recommend(
        self,
        marketplace_id: str,
        query: str,
        *,
        source_title: str,
    ) -> RememberedCategory | None:
        normalized_query = normalize_taxonomy_query(query)
        title_family = product_family_signature(source_title)
        keys = []
        if normalized_query:
            keys.append(f"query:{normalized_query}")
        if title_family:
            keys.append(f"title:{title_family}")
        if not keys:
            return None
        with connect_database(self.database) as conn:
            self._ensure_schema(conn)
            tree_version = self._tree_version(conn, marketplace_id)
            placeholders = ",".join("?" for _ in keys)
            rows = conn.execute(
                f"""
                SELECT familyKey, categoryId, winningQuery, sourceIdsJson,
                       successCount, lastAcceptedAt
                FROM ebayTaxonomyCategoryMemory
                WHERE marketplaceId=? AND categoryTreeVersion=?
                  AND familyKey IN ({placeholders})
                ORDER BY
                  CASE WHEN familyKey=? THEN 0 ELSE 1 END,
                  successCount DESC,
                  lastAcceptedAt DESC
                LIMIT 1
                """,
                (marketplace_id, tree_version, *keys, keys[0]),
            ).fetchall()
        if not rows:
            return None
        family_key, category_id, winning_query, raw_sources, success_count, accepted_at = rows[0]
        return RememberedCategory(
            marketplace_id=marketplace_id,
            category_tree_version=tree_version,
            family_key=str(family_key),
            category_id=str(category_id),
            winning_query=str(winning_query),
            success_count=int(success_count),
            distinct_source_count=len(self._decode_sources(raw_sources)),
            last_accepted_at=int(accepted_at),
        )

    @staticmethod
    def _ensure_schema(conn) -> None:
        conn.executescript(CATEGORY_MEMORY_SCHEMA)

    @staticmethod
    def _tree_version(conn, marketplace_id: str) -> str:
        try:
            row = conn.execute(
                "SELECT categoryTreeVersion FROM ebayTaxonomyTrees WHERE marketplaceId=?",
                (marketplace_id,),
            ).fetchone()
        except sqlite3.OperationalError:
            row = None
        return str(row[0]) if row and str(row[0]).strip() else UNVERSIONED_TREE

    @staticmethod
    def _decode_sources(raw: str) -> tuple[str, ...]:
        try:
            values = json.loads(raw)
        except (TypeError, json.JSONDecodeError):
            return ()
        if not isinstance(values, list):
            return ()
        return tuple(str(value) for value in values if str(value).strip())
