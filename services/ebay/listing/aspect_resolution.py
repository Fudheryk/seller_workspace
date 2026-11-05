from __future__ import annotations

import json
import re
import time
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path

from projects.seller_workspace.core.database import DATABASE, connect_database, sqlite3
from projects.seller_workspace.services.ebay.listing.models import AspectDefinition, ListingContractError


ASPECT_RESOLUTION_SCHEMA = """
CREATE TABLE IF NOT EXISTS ebayAspectConceptAliases (
    concept TEXT NOT NULL,
    marketplaceId TEXT NOT NULL,
    alias TEXT NOT NULL,
    normalizedAlias TEXT NOT NULL,
    priority INTEGER NOT NULL DEFAULT 100,
    enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0, 1)),
    created INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    updated INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    PRIMARY KEY (concept, marketplaceId, normalizedAlias)
);
CREATE TABLE IF NOT EXISTS ebayAspectResolutionEvents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    shopId INTEGER,
    ebayId TEXT NOT NULL DEFAULT '',
    marketplaceId TEXT NOT NULL,
    categoryId TEXT NOT NULL,
    concept TEXT NOT NULL,
    aspectName TEXT,
    outcome TEXT NOT NULL CHECK(outcome IN
        ('resolved', 'aspect_absent', 'value_mismatch', 'required_missing')),
    required INTEGER NOT NULL DEFAULT 0 CHECK(required IN (0, 1)),
    requestedValue TEXT,
    resolvedValue TEXT,
    detailsJson TEXT NOT NULL DEFAULT '{}',
    created INTEGER NOT NULL DEFAULT (strftime('%s', 'now'))
);
CREATE INDEX IF NOT EXISTS idx_ebayAspectResolutionEvents_metrics
    ON ebayAspectResolutionEvents(marketplaceId, categoryId, concept, outcome, created);
"""

DEFAULT_ALIAS_CONFIG = Path(__file__).with_name("aspect_aliases.json")


@dataclass(frozen=True)
class AspectResolution:
    concept: str
    definition: AspectDefinition | None
    requested_value: str | None
    value: str | None
    outcome: str
    message: str = ""


def initialize_aspect_resolution_schema(database: str | Path = DATABASE) -> None:
    aliases = _default_concept_aliases()
    with connect_database(database) as conn:
        conn.executescript(ASPECT_RESOLUTION_SCHEMA)
        conn.executemany(
            """INSERT OR IGNORE INTO ebayAspectConceptAliases
                   (concept, marketplaceId, alias, normalizedAlias, priority)
               VALUES (?, ?, ?, ?, ?)""",
            [
                (concept, marketplace, alias, normalize_aspect_text(alias), priority)
                for concept, marketplace, alias, priority in aliases
            ],
        )


def configure_concept_alias(
    concept: str,
    marketplace_id: str,
    alias: str,
    *,
    priority: int = 100,
    enabled: bool = True,
    database: str | Path = DATABASE,
) -> None:
    normalized_concept = _required(concept, "concept").casefold()
    marketplace = _required(marketplace_id, "marketplace_id").upper()
    label = _required(alias, "alias")
    initialize_aspect_resolution_schema(database)
    with connect_database(database) as conn:
        conn.execute(
            """INSERT INTO ebayAspectConceptAliases
                   (concept, marketplaceId, alias, normalizedAlias, priority, enabled)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(concept, marketplaceId, normalizedAlias) DO UPDATE SET
                   alias=excluded.alias, priority=excluded.priority,
                   enabled=excluded.enabled, updated=strftime('%s', 'now')""",
            (
                normalized_concept,
                marketplace,
                label,
                normalize_aspect_text(label),
                int(priority),
                int(bool(enabled)),
            ),
        )


def get_concept_aliases(
    concept: str,
    marketplace_id: str,
    *,
    database: str | Path = DATABASE,
) -> tuple[str, ...]:
    if str(database) == ":memory:":
        marketplace = str(marketplace_id).strip().upper()
        return tuple(
            alias
            for stored_concept, stored_marketplace, alias, _priority in _default_concept_aliases()
            if stored_concept == str(concept).strip().casefold()
            and stored_marketplace in {marketplace, "*"}
        )
    initialize_aspect_resolution_schema(database)
    with connect_database(database) as conn:
        rows = conn.execute(
            """SELECT alias FROM ebayAspectConceptAliases
               WHERE concept=? AND marketplaceId IN (?, '*') AND enabled=1
               ORDER BY CASE WHEN marketplaceId=? THEN 0 ELSE 1 END, priority, alias""",
            (str(concept).strip().casefold(), str(marketplace_id).strip().upper(),
             str(marketplace_id).strip().upper()),
        ).fetchall()
    return tuple(str(row[0]) for row in rows)


def find_concept_aspect(
    concept: str,
    marketplace_id: str,
    definitions: tuple[AspectDefinition, ...],
    *,
    database: str | Path = DATABASE,
) -> AspectDefinition | None:
    if not definitions:
        return None
    aliases = {
        normalize_aspect_text(alias)
        for alias in get_concept_aliases(concept, marketplace_id, database=database)
    }
    return next(
        (definition for definition in definitions if normalize_aspect_text(definition.name) in aliases),
        None,
    )


def resolve_concept_value(
    concept: str,
    marketplace_id: str,
    definitions: tuple[AspectDefinition, ...],
    candidates,
    *,
    database: str | Path = DATABASE,
) -> AspectResolution:
    definition = find_concept_aspect(
        concept, marketplace_id, definitions, database=database
    )
    requested = next((str(value).strip() for value in candidates if str(value).strip()), None)
    if definition is None:
        names = ", ".join(definition.name for definition in definitions[:10])
        return AspectResolution(
            concept, None, requested, None, "aspect_absent",
            f"no configured alias matched Taxonomy aspects: {names}" if names else "category exposes no aspects",
        )
    if requested is None:
        outcome = "required_missing" if definition.required else "value_mismatch"
        return AspectResolution(concept, definition, None, None, outcome, "no product value")
    if definition.mode == "FREE_TEXT":
        return AspectResolution(
            concept, definition, requested, requested[: definition.max_length], "resolved"
        )
    value = closest_allowed_value(candidates, definition.allowed_values)
    if value is not None:
        return AspectResolution(concept, definition, requested, value, "resolved")
    outcome = "required_missing" if definition.required else "value_mismatch"
    return AspectResolution(
        concept,
        definition,
        requested,
        None,
        outcome,
        f"no compatible value among {len(definition.allowed_values)} allowed values",
    )


def closest_allowed_value(candidates, allowed_values) -> str | None:
    allowed = tuple(str(value) for value in allowed_values if str(value).strip())
    requested = tuple(str(value) for value in candidates if str(value).strip())
    if not allowed or not requested:
        return None
    folded_allowed = {normalize_aspect_text(value): value for value in allowed}
    for candidate in requested:
        exact = folded_allowed.get(normalize_aspect_text(candidate))
        if exact is not None:
            return exact
    best: tuple[float, str] | None = None
    for candidate in requested:
        normalized_candidate = normalize_aspect_text(candidate)
        candidate_tokens = set(normalized_candidate.split())
        for allowed_value in allowed:
            normalized_allowed = normalize_aspect_text(allowed_value)
            allowed_tokens = set(normalized_allowed.split())
            overlap = len(candidate_tokens & allowed_tokens) / max(1, len(candidate_tokens | allowed_tokens))
            similarity = max(overlap, SequenceMatcher(None, normalized_candidate, normalized_allowed).ratio())
            if best is None or similarity > best[0]:
                best = (similarity, allowed_value)
    return best[1] if best is not None and best[0] >= 0.72 else None


def record_aspect_resolution(
    resolution: AspectResolution,
    *,
    marketplace_id: str,
    category_id: str,
    shop_id: int | None = None,
    ebay_id: str = "",
    details: dict | None = None,
    now: int | None = None,
    database: str | Path = DATABASE,
) -> None:
    initialize_aspect_resolution_schema(database)
    timestamp = int(time.time()) if now is None else int(now)
    definition = resolution.definition
    with connect_database(database) as conn:
        conn.execute(
            """INSERT INTO ebayAspectResolutionEvents (
                   shopId, ebayId, marketplaceId, categoryId, concept, aspectName,
                   outcome, required, requestedValue, resolvedValue, detailsJson, created
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                shop_id,
                str(ebay_id),
                str(marketplace_id).upper(),
                str(category_id),
                resolution.concept,
                definition.name if definition else None,
                resolution.outcome,
                int(bool(definition and definition.required)),
                resolution.requested_value,
                resolution.value,
                json.dumps(details or {"message": resolution.message}, ensure_ascii=False, sort_keys=True),
                timestamp,
            ),
        )
        conn.execute(
            "DELETE FROM ebayAspectResolutionEvents WHERE created < ?",
            (timestamp - 365 * 86400,),
        )
    if shop_id:
        try:
            from projects.seller_workspace.services.ebay.activity import record_activity_event

            record_activity_event(
                int(shop_id),
                "error" if resolution.outcome != "resolved" else "listing",
                f"aspect_{resolution.outcome}",
                f"eBay aspect {resolution.outcome.replace('_', ' ')}: {resolution.concept}",
                subject_type="ebay_listing",
                subject_id=str(ebay_id),
                marketplace_id=str(marketplace_id).upper(),
                source="taxonomy_aspect_resolution",
                outcome="error" if resolution.outcome == "required_missing" else (
                    "warning" if resolution.outcome != "resolved" else "success"
                ),
                details={
                    "categoryId": str(category_id),
                    "concept": resolution.concept,
                    "aspectName": definition.name if definition else None,
                    "requestedValue": resolution.requested_value,
                    "resolvedValue": resolution.value,
                    "message": resolution.message,
                },
                source_key=(
                    f"aspect_resolution:{shop_id}:{ebay_id}:{category_id}:"
                    f"{resolution.concept}:{resolution.outcome}:{timestamp}"
                ),
                created_at=timestamp,
                database=database,
            )
        except Exception:
            pass


def aspect_resolution_metrics(
    *,
    days: int = 30,
    shop_id: int | None = None,
    database: str | Path = DATABASE,
) -> tuple[dict, ...]:
    initialize_aspect_resolution_schema(database)
    cutoff = int(time.time()) - max(1, int(days)) * 86400
    with connect_database(database) as conn:
        shop_clause = " AND shopId=?" if shop_id is not None else ""
        parameters = (cutoff, int(shop_id)) if shop_id is not None else (cutoff,)
        rows = conn.execute(
            """SELECT marketplaceId, categoryId, concept,
                      COUNT(*) AS attempts,
                      SUM(CASE WHEN outcome='resolved' THEN 1 ELSE 0 END) AS resolved
               FROM ebayAspectResolutionEvents WHERE created>=?"""
            + shop_clause
            + """
               GROUP BY marketplaceId, categoryId, concept
               ORDER BY marketplaceId, categoryId, concept""",
            parameters,
        ).fetchall()
    return tuple(
        {
            "marketplaceId": row[0], "categoryId": row[1], "concept": row[2],
            "attempts": int(row[3]), "resolved": int(row[4] or 0),
            "transmissionRate": round(int(row[4] or 0) / int(row[3]), 4),
        }
        for row in rows
    )


def normalize_aspect_text(value: object) -> str:
    text = unicodedata.normalize("NFKD", str(value or "")).encode("ascii", "ignore").decode("ascii")
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text.casefold()).split())


def _required(value: object, field: str) -> str:
    normalized = str(value or "").strip()
    if not normalized:
        raise ListingContractError(f"{field} is required")
    return normalized


def _default_concept_aliases() -> tuple[tuple[str, str, str, int], ...]:
    try:
        payload = json.loads(DEFAULT_ALIAS_CONFIG.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ListingContractError(f"invalid aspect alias configuration: {exc}") from exc
    if not isinstance(payload, list):
        raise ListingContractError("aspect alias configuration must be a JSON array")
    rows = []
    for item in payload:
        if not isinstance(item, dict):
            raise ListingContractError("each aspect alias must be a JSON object")
        rows.append((
            _required(item.get("concept"), "concept").casefold(),
            _required(item.get("marketplaceId"), "marketplaceId").upper(),
            _required(item.get("alias"), "alias"),
            int(item.get("priority", 100)),
        ))
    return tuple(rows)
