from __future__ import annotations
from projects.seller_workspace.core.database import connect_database

import json
import time
from dataclasses import dataclass
from pathlib import Path

from projects.seller_workspace.core.database import DATABASE, sqlite3

REVIEW_STATUSES = frozenset({"open", "resolved", "dismissed"})
REVIEW_SEVERITIES = frozenset({"blocking", "warning"})
API_MIGRATION_SOURCE = "api_migration"


class ReviewQueueError(ValueError):
    pass


@dataclass(frozen=True)
class ReviewFinding:
    kind: str
    subject_id: str
    title: str
    marketplace_id: str = ""
    severity: str = "blocking"
    details: dict | None = None


@dataclass(frozen=True)
class ReviewItem:
    review_id: int
    shop_id: int
    source: str
    kind: str
    subject_id: str
    marketplace_id: str
    severity: str
    status: str
    title: str
    details: dict | None
    created_at: int
    updated_at: int
    resolved_at: int | None

    def to_dict(self) -> dict:
        return {
            "reviewId": self.review_id,
            "shopId": self.shop_id,
            "source": self.source,
            "kind": self.kind,
            "subjectId": self.subject_id,
            "marketplaceId": self.marketplace_id,
            "severity": self.severity,
            "status": self.status,
            "title": self.title,
            "details": self.details,
            "createdAt": self.created_at,
            "updatedAt": self.updated_at,
            "resolvedAt": self.resolved_at,
        }


REVIEW_QUEUE_SCHEMA = """
CREATE TABLE IF NOT EXISTS ebayReviewItems (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    shopId INTEGER NOT NULL,
    source TEXT NOT NULL,
    kind TEXT NOT NULL,
    subjectId TEXT NOT NULL,
    marketplaceId TEXT NOT NULL DEFAULT '',
    severity TEXT NOT NULL DEFAULT 'blocking'
        CHECK(severity IN ('blocking', 'warning')),
    status TEXT NOT NULL DEFAULT 'open'
        CHECK(status IN ('open', 'resolved', 'dismissed')),
    title TEXT NOT NULL,
    detailsJson TEXT,
    created INTEGER NOT NULL,
    updated INTEGER NOT NULL,
    resolvedAt INTEGER,
    UNIQUE(shopId, source, kind, subjectId, marketplaceId),
    FOREIGN KEY(shopId) REFERENCES shops(id)
);
CREATE INDEX IF NOT EXISTS idx_ebayReviewItems_queue
    ON ebayReviewItems(shopId, status, severity, updated DESC);
"""


def initialize_review_queue(database: str | Path = DATABASE) -> None:
    with connect_database(database) as conn:
        conn.executescript(REVIEW_QUEUE_SCHEMA)


def sync_review_findings(
    shop_id: int,
    source: str,
    findings: list[ReviewFinding],
    *,
    observed_at: int | None = None,
    database: str | Path = DATABASE,
) -> list[ReviewItem]:
    """Replace one source's open findings without touching other Review sources."""

    if shop_id <= 0:
        raise ReviewQueueError("shop_id must be greater than zero")
    normalized_source = source.strip()
    if not normalized_source:
        raise ReviewQueueError("source must be a non-empty string")
    for finding in findings:
        _validate_finding(finding)
    initialize_review_queue(database)
    timestamp = int(time.time()) if observed_at is None else int(observed_at)
    active_keys = {(finding.kind, finding.subject_id, finding.marketplace_id) for finding in findings}
    with connect_database(database) as conn:
        existing = conn.execute(
            """
            SELECT kind, subjectId, marketplaceId
            FROM ebayReviewItems
            WHERE shopId=? AND source=? AND status='open'
            """,
            (shop_id, normalized_source),
        ).fetchall()
        for kind, subject_id, marketplace_id in existing:
            if (str(kind), str(subject_id), str(marketplace_id)) in active_keys:
                continue
            conn.execute(
                """
                UPDATE ebayReviewItems
                SET status='resolved', resolvedAt=?, updated=?
                WHERE shopId=? AND source=? AND kind=? AND subjectId=?
                  AND marketplaceId=? AND status='open'
                """,
                (
                    timestamp,
                    timestamp,
                    shop_id,
                    normalized_source,
                    kind,
                    subject_id,
                    marketplace_id,
                ),
            )
        for finding in findings:
            details_json = json.dumps(finding.details or {}, ensure_ascii=False, sort_keys=True)
            conn.execute(
                """
                INSERT INTO ebayReviewItems (
                    shopId, source, kind, subjectId, marketplaceId, severity,
                    status, title, detailsJson, created, updated, resolvedAt
                ) VALUES (?, ?, ?, ?, ?, ?, 'open', ?, ?, ?, ?, NULL)
                ON CONFLICT(shopId, source, kind, subjectId, marketplaceId)
                DO UPDATE SET
                    severity=excluded.severity, status='open',
                    title=excluded.title, detailsJson=excluded.detailsJson,
                    updated=excluded.updated, resolvedAt=NULL
                """,
                (
                    shop_id,
                    normalized_source,
                    finding.kind,
                    finding.subject_id,
                    finding.marketplace_id,
                    finding.severity,
                    finding.title,
                    details_json,
                    timestamp,
                    timestamp,
                ),
            )
    items, _ = list_review_items(
        shop_id,
        source=normalized_source,
        status="open",
        limit=200,
        database=database,
    )
    return items


def list_review_items(
    shop_id: int,
    *,
    source: str | None = None,
    status: str | None = "open",
    severity: str | None = None,
    limit: int = 100,
    offset: int = 0,
    database: str | Path = DATABASE,
) -> tuple[list[ReviewItem], int]:
    if shop_id <= 0:
        raise ReviewQueueError("shop_id must be greater than zero")
    if status is not None and status not in REVIEW_STATUSES:
        raise ReviewQueueError("unsupported Review status")
    if severity is not None and severity not in REVIEW_SEVERITIES:
        raise ReviewQueueError("unsupported Review severity")
    if limit < 1 or limit > 200:
        raise ReviewQueueError("limit must be between 1 and 200")
    if offset < 0:
        raise ReviewQueueError("offset cannot be negative")
    initialize_review_queue(database)
    clauses = ["shopId=?"]
    params: list[object] = [shop_id]
    if source is not None:
        clauses.append("source=?")
        params.append(source)
    if status is not None:
        clauses.append("status=?")
        params.append(status)
    if severity is not None:
        clauses.append("severity=?")
        params.append(severity)
    where = " WHERE " + " AND ".join(clauses)
    with connect_database(database) as conn:
        total = int(conn.execute("SELECT COUNT(*) FROM ebayReviewItems" + where, params).fetchone()[0])
        rows = conn.execute(
            """
            SELECT id, shopId, source, kind, subjectId, marketplaceId,
                   severity, status, title, detailsJson, created, updated,
                   resolvedAt
            FROM ebayReviewItems
            """ + where + " ORDER BY updated DESC, id DESC LIMIT ? OFFSET ?",
            (*params, limit, offset),
        ).fetchall()
    return [_row_to_review_item(row) for row in rows], total


def _validate_finding(finding: ReviewFinding) -> None:
    if not finding.kind.strip():
        raise ReviewQueueError("finding kind must be a non-empty string")
    if not finding.subject_id.strip():
        raise ReviewQueueError("finding subject_id must be a non-empty string")
    if not finding.title.strip():
        raise ReviewQueueError("finding title must be a non-empty string")
    if finding.severity not in REVIEW_SEVERITIES:
        raise ReviewQueueError("unsupported Review severity")


def _row_to_review_item(row) -> ReviewItem:
    try:
        details = json.loads(row[9]) if row[9] else None
    except (TypeError, json.JSONDecodeError):
        details = None
    return ReviewItem(
        review_id=int(row[0]),
        shop_id=int(row[1]),
        source=str(row[2]),
        kind=str(row[3]),
        subject_id=str(row[4]),
        marketplace_id=str(row[5]),
        severity=str(row[6]),
        status=str(row[7]),
        title=str(row[8]),
        details=details if isinstance(details, dict) else None,
        created_at=int(row[10]),
        updated_at=int(row[11]),
        resolved_at=int(row[12]) if row[12] is not None else None,
    )
