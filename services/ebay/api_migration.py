from __future__ import annotations
from projects.seller_workspace.core.database import connect_database

import json
import time
from dataclasses import dataclass
from pathlib import Path

from projects.seller_workspace.core.database import DATABASE, sqlite3
from projects.seller_workspace.services.ebay.accounts import get_shop_connection
from projects.seller_workspace.services.ebay.discovered_listings import initialize_discovered_listings_table
from projects.seller_workspace.services.ebay.review_queue import (
    API_MIGRATION_SOURCE,
    ReviewFinding,
    sync_review_findings,
)
from projects.seller_workspace.services.ebay.shop_mode import MANUAL_CSV, get_shop_integration_mode

MIGRATION_STATES = {
    "manual_csv",
    "api_pending_oauth",
    "reconciling",
    "ready_for_cutover",
    "api",
    "rollback_required",
}
DEFAULT_MAX_BASELINE_AGE_SECONDS = 24 * 60 * 60
SUPPORTED_MARKETPLACES = {"EBAY_DE", "EBAY_FR", "EBAY_GB", "EBAY_US"}


class ApiMigrationError(ValueError):
    pass


@dataclass(frozen=True)
class ApiMigrationState:
    shop_id: int
    state: str = "manual_csv"
    baseline_imported_at: int | None = None
    baseline_listing_count: int = 0
    api_observed_at: int | None = None
    api_listing_count: int = 0
    matched_count: int = 0
    csv_only_count: int = 0
    api_only_count: int = 0
    conflict_count: int = 0
    duplicate_count: int = 0
    ended_count: int = 0
    report: dict | None = None
    updated_at: int | None = None

    @property
    def ready(self) -> bool:
        return self.state == "ready_for_cutover"

    def to_dict(self) -> dict:
        return {
            "shopId": self.shop_id,
            "state": self.state,
            "baselineImportedAt": self.baseline_imported_at,
            "baselineListingCount": self.baseline_listing_count,
            "apiObservedAt": self.api_observed_at,
            "apiListingCount": self.api_listing_count,
            "matchedCount": self.matched_count,
            "csvOnlyCount": self.csv_only_count,
            "apiOnlyCount": self.api_only_count,
            "conflictCount": self.conflict_count,
            "duplicateCount": self.duplicate_count,
            "endedCount": self.ended_count,
            "readyForCutover": self.ready,
            "report": self.report,
            "updatedAt": self.updated_at,
        }


def initialize_api_migration_table(database: str | Path = DATABASE) -> None:
    with connect_database(database) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS ebayShopApiMigrations (
                shopId INTEGER PRIMARY KEY,
                state TEXT NOT NULL DEFAULT 'manual_csv'
                    CHECK(state IN (
                        'manual_csv', 'api_pending_oauth', 'reconciling',
                        'ready_for_cutover', 'api', 'rollback_required'
                    )),
                baselineImportedAt INTEGER,
                baselineListingCount INTEGER NOT NULL DEFAULT 0,
                apiObservedAt INTEGER,
                apiListingCount INTEGER NOT NULL DEFAULT 0,
                matchedCount INTEGER NOT NULL DEFAULT 0,
                csvOnlyCount INTEGER NOT NULL DEFAULT 0,
                apiOnlyCount INTEGER NOT NULL DEFAULT 0,
                conflictCount INTEGER NOT NULL DEFAULT 0,
                duplicateCount INTEGER NOT NULL DEFAULT 0,
                endedCount INTEGER NOT NULL DEFAULT 0,
                reportJson TEXT,
                created INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
                updated INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
                FOREIGN KEY(shopId) REFERENCES shops(id)
            )
            """
        )
        _ensure_column(
            conn,
            "ebayShopApiMigrations",
            "duplicateCount",
            "INTEGER NOT NULL DEFAULT 0",
        )


def get_api_migration_state(
    shop_id: int, *, database: str | Path = DATABASE
) -> ApiMigrationState:
    initialize_api_migration_table(database)
    with connect_database(database) as conn:
        row = conn.execute(
            """
            SELECT shopId, state, baselineImportedAt, baselineListingCount,
                   apiObservedAt, apiListingCount, matchedCount, csvOnlyCount,
                   apiOnlyCount, conflictCount, duplicateCount, endedCount,
                   reportJson, updated
            FROM ebayShopApiMigrations WHERE shopId=?
            """,
            (shop_id,),
        ).fetchone()
    if row is None:
        return ApiMigrationState(shop_id)
    report = _json_object(row[12])
    return ApiMigrationState(
        shop_id=int(row[0]), state=str(row[1]),
        baseline_imported_at=_optional_int(row[2]), baseline_listing_count=int(row[3]),
        api_observed_at=_optional_int(row[4]), api_listing_count=int(row[5]),
        matched_count=int(row[6]), csv_only_count=int(row[7]),
        api_only_count=int(row[8]), conflict_count=int(row[9]),
        duplicate_count=int(row[10]), ended_count=int(row[11]),
        report=report or None, updated_at=_optional_int(row[13]),
    )


def start_api_migration(
    shop_id: int,
    *,
    now: int | None = None,
    max_baseline_age_seconds: int = DEFAULT_MAX_BASELINE_AGE_SECONDS,
    database: str | Path = DATABASE,
) -> ApiMigrationState:
    if shop_id <= 0:
        raise ApiMigrationError("shop_id must be greater than zero")
    if max_baseline_age_seconds < 60:
        raise ApiMigrationError("max baseline age must be at least 60 seconds")
    current_time = int(time.time()) if now is None else int(now)
    connection = get_shop_connection(shop_id, database=str(database))
    mode = get_shop_integration_mode(
        shop_id, has_oauth_connection=connection is not None, database=database
    )
    if mode.mode != MANUAL_CSV:
        raise ApiMigrationError("shop must still use manual_csv before migration starts")
    if connection is not None and connection.enabled:
        raise ApiMigrationError("eBay API updates are already enabled for this shop")
    initialize_discovered_listings_table(database)
    initialize_api_migration_table(database)
    with connect_database(database) as conn:
        row = conn.execute(
            """
            SELECT COUNT(*), MAX(lastSeenCsvAt)
            FROM ebayDiscoveredListings
            WHERE shopId=? AND seenViaCsv=1 AND remoteState='active'
            """,
            (shop_id,),
        ).fetchone()
        baseline_count = int(row[0])
        baseline_at = _optional_int(row[1])
        if baseline_count == 0 or baseline_at is None:
            raise ApiMigrationError(
                "a Seller Hub CSV baseline must be imported before migration"
            )
        if current_time - baseline_at > max_baseline_age_seconds:
            raise ApiMigrationError("the Seller Hub CSV baseline is too old")
        next_state = "reconciling" if connection is not None else "api_pending_oauth"
        conn.execute(
            """
            INSERT INTO ebayShopApiMigrations (
                shopId, state, baselineImportedAt, baselineListingCount
            ) VALUES (?, ?, ?, ?)
            ON CONFLICT(shopId) DO UPDATE SET
                state=excluded.state,
                baselineImportedAt=excluded.baselineImportedAt,
                baselineListingCount=excluded.baselineListingCount,
                apiObservedAt=NULL, apiListingCount=0, matchedCount=0,
                csvOnlyCount=0, apiOnlyCount=0, conflictCount=0,
                duplicateCount=0, endedCount=0,
                reportJson=NULL, updated=strftime('%s', 'now')
            """,
            (shop_id, next_state, baseline_at, baseline_count),
        )
    return get_api_migration_state(shop_id, database=database)


def evaluate_api_migration(
    shop_id: int,
    *,
    database: str | Path = DATABASE,
) -> ApiMigrationState:
    current = get_api_migration_state(shop_id, database=database)
    if current.state not in {"api_pending_oauth", "reconciling", "ready_for_cutover"}:
        raise ApiMigrationError("API migration has not been started for this shop")
    connection = get_shop_connection(shop_id, database=str(database))
    if connection is None:
        raise ApiMigrationError("seller OAuth consent is not connected yet")
    initialize_discovered_listings_table(database)
    with connect_database(database) as conn:
        rows = conn.execute(
            """
            SELECT ebayId, marketplaceId, seenViaCsv, seenViaApi, linkStatus,
                   remoteState, lastSeenApiAt, conflictJson
            FROM ebayDiscoveredListings WHERE shopId=?
            ORDER BY marketplaceId, ebayId
            """,
            (shop_id,),
        ).fetchall()
        supported_rows = [row for row in rows if row[1] in SUPPORTED_MARKETPLACES]
        unsupported_ids = sorted(
            str(row[0]) for row in rows
            if row[1] not in SUPPORTED_MARKETPLACES and row[5] == "active"
        )
        csv_ids = {str(row[0]) for row in supported_rows if row[2]}
        api_ids = {
            str(row[0]) for row in supported_rows if row[3] and row[5] == "active"
        }
        csv_only = sorted(csv_ids - api_ids)
        api_only = sorted(api_ids - csv_ids)
        conflict_ids = sorted(
            str(row[0]) for row in supported_rows if row[4] == "conflict"
        )
        duplicate_ids = _duplicate_manual_item_ids(conn, shop_id)
        ended_ids = sorted(
            str(row[0]) for row in supported_rows
            if row[2] and row[3] and row[5] == "ended"
        )
        matched = sorted((csv_ids & api_ids) - set(conflict_ids))
        api_observed_at = max(
            (_optional_int(row[6]) or 0 for row in rows if row[3]), default=0
        ) or None
        ready = not (
            csv_only or api_only or conflict_ids or duplicate_ids or ended_ids
        ) and bool(matched)
        report = {
            "matchedItemIds": matched[:100],
            "csvOnlyItemIds": csv_only[:100],
            "apiOnlyItemIds": api_only[:100],
            "conflictItemIds": conflict_ids[:100],
            "duplicateItemIds": duplicate_ids[:100],
            "endedItemIds": ended_ids[:100],
            "unsupportedMarketplaceItemIds": unsupported_ids[:100],
            "truncated": any(
                len(values) > 100
                for values in (
                    matched, csv_only, api_only, conflict_ids, duplicate_ids,
                    ended_ids, unsupported_ids,
                )
            ),
        }
        findings = _migration_review_findings(
            rows, csv_only, api_only, conflict_ids, duplicate_ids, ended_ids
        )
        conn.execute(
            """
            UPDATE ebayShopApiMigrations
            SET state=?, apiObservedAt=?, apiListingCount=?, matchedCount=?,
                csvOnlyCount=?, apiOnlyCount=?, conflictCount=?, duplicateCount=?,
                endedCount=?,
                reportJson=?, updated=strftime('%s', 'now')
            WHERE shopId=?
            """,
            (
                "ready_for_cutover" if ready else "reconciling",
                api_observed_at, len(api_ids), len(matched), len(csv_only),
                len(api_only), len(conflict_ids), len(duplicate_ids),
                len(ended_ids),
                json.dumps(report, ensure_ascii=False), shop_id,
            ),
        )
    sync_review_findings(
        shop_id, API_MIGRATION_SOURCE, findings, database=database
    )
    return get_api_migration_state(shop_id, database=database)


def ensure_api_activation_allowed(
    shop_id: int, *, database: str | Path = DATABASE
) -> None:
    """Block legacy activation while a NO API migration is not reconciled."""

    state = get_api_migration_state(shop_id, database=database)
    if state.state in {"api_pending_oauth", "reconciling", "rollback_required"}:
        raise ApiMigrationError(
            f"shop {shop_id} API migration is {state.state}; "
            "resolve it before API activation"
        )


def _json_object(value) -> dict:
    if not value:
        return {}
    try:
        parsed = json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _optional_int(value) -> int | None:
    return int(value) if value is not None else None


def _duplicate_manual_item_ids(conn, shop_id: int) -> list[str]:
    table = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='ebayManualListings'"
    ).fetchone()
    if table is None:
        return []
    return [
        str(row[0])
        for row in conn.execute(
            """
            SELECT ebayId
            FROM ebayManualListings
            WHERE shopId=?
            GROUP BY ebayId
            HAVING COUNT(DISTINCT marketplaceId) > 1
            ORDER BY ebayId
            """,
            (shop_id,),
        ).fetchall()
    ]


def _migration_review_findings(
    rows,
    csv_only: list[str],
    api_only: list[str],
    conflict_ids: list[str],
    duplicate_ids: list[str],
    ended_ids: list[str],
) -> list[ReviewFinding]:
    by_id = {str(row[0]): row for row in rows}
    findings = []
    definitions = (
        (
            "missing_from_api", csv_only,
            "Annonce du baseline CSV absente de la découverte API",
        ),
        (
            "missing_from_csv", api_only,
            "Annonce API absente du baseline CSV",
        ),
        (
            "marketplace_conflict", conflict_ids,
            "Marketplace incohérente entre CSV et API",
        ),
        (
            "duplicate_item_id", duplicate_ids,
            "Item ID présent sur plusieurs marketplaces du baseline",
        ),
        (
            "ended_listing", ended_ids,
            "Annonce du baseline terminée ou absente sur eBay",
        ),
    )
    for kind, item_ids, title in definitions:
        for ebay_id in item_ids:
            row = by_id.get(ebay_id)
            marketplace = str(row[1]) if row else ""
            details = {
                "ebayId": ebay_id,
                "migrationIssue": kind,
            }
            if row and row[7]:
                details["conflict"] = _json_object(row[7])
            findings.append(
                ReviewFinding(
                    kind=kind, subject_id=ebay_id, title=title,
                    marketplace_id=marketplace, details=details,
                )
            )
    return findings


def _ensure_column(conn, table: str, column: str, definition: str) -> None:
    columns = {str(row[1]) for row in conn.execute(f"PRAGMA table_info({table})")}
    if column not in columns:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
