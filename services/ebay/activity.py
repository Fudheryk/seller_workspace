from __future__ import annotations

import json
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

from projects.seller_workspace.core.database import DATABASE, connect_database

ACTIVITY_CATEGORIES = frozenset(
    {"listing", "price", "stock", "import", "association", "review", "sync", "settings", "error"}
)
ACTIVITY_RETENTION_SECONDS = 365 * 24 * 60 * 60
ACTIVITY_NATURES = frozenset(
    {
        "captcha",
        "http_error",
        "supplier_scrape",
        "unconfirmed",
        "sync",
        "compliance",
        "publication",
        "operator",
    }
)
ACTIVITY_VIEWS = frozenset({"important", "all"})
_TECHNICAL_ACTIONS = frozenset(
    {
        "aspect_resolved",
        "aspect_aspect_absent",
        "price_updated",
        "stock_updated",
        "prepared",
        "offer_created",
        "inventory_item_created",
        "publish_started",
        "source_listing_linked",
    }
)

ACTIVITY_SCHEMA = """
CREATE TABLE IF NOT EXISTS ebayActivityEvents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    shopId INTEGER NOT NULL,
    category TEXT NOT NULL,
    action TEXT NOT NULL,
    title TEXT NOT NULL,
    subjectType TEXT NOT NULL DEFAULT '',
    subjectId TEXT NOT NULL DEFAULT '',
    marketplaceId TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL,
    actor TEXT NOT NULL DEFAULT 'system',
    outcome TEXT NOT NULL DEFAULT 'success',
    beforeJson TEXT,
    afterJson TEXT,
    detailsJson TEXT NOT NULL DEFAULT '{}',
    sourceKey TEXT UNIQUE,
    created INTEGER NOT NULL,
    FOREIGN KEY(shopId) REFERENCES shops(id)
);
CREATE INDEX IF NOT EXISTS idx_ebayActivityEvents_shop_created
    ON ebayActivityEvents(shopId, created DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_ebayActivityEvents_shop_category_created
    ON ebayActivityEvents(shopId, category, created DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_ebayActivityEvents_shop_action_created
    ON ebayActivityEvents(shopId, action, created DESC, id DESC);
CREATE TABLE IF NOT EXISTS ebayActivityProjectionState (
    name TEXT PRIMARY KEY,
    projectedThrough INTEGER NOT NULL DEFAULT 0,
    updated INTEGER NOT NULL DEFAULT (strftime('%s', 'now'))
);
"""


class ActivityError(ValueError):
    pass


@dataclass(frozen=True)
class ActivityEvent:
    event_id: int
    shop_id: int
    category: str
    action: str
    title: str
    subject_type: str
    subject_id: str
    marketplace_id: str
    source: str
    actor: str
    outcome: str
    before: dict | None
    after: dict | None
    details: dict
    created_at: int

    def to_dict(self) -> dict:
        return {
            "eventId": self.event_id,
            "shopId": self.shop_id,
            "category": self.category,
            "action": self.action,
            "title": self.title,
            "subjectType": self.subject_type,
            "subjectId": self.subject_id,
            "marketplaceId": self.marketplace_id,
            "source": self.source,
            "actor": self.actor,
            "outcome": self.outcome,
            "before": self.before,
            "after": self.after,
            "details": self.details,
            "createdAt": self.created_at,
        }

    def to_summary_dict(self) -> dict:
        payload = self.to_dict()
        payload.pop("before")
        payload.pop("after")
        payload.pop("details")
        payload["summary"] = _event_summary(self)
        payload["hasDetails"] = any(
            value not in (None, {}, [])
            for value in (self.before, self.after, self.details)
        )
        return payload


def initialize_activity_schema(database: str | Path = DATABASE) -> None:
    with connect_database(database) as conn:
        conn.executescript(ACTIVITY_SCHEMA)
        conn.execute(
            "DELETE FROM ebayActivityEvents WHERE created < ?",
            (int(time.time()) - ACTIVITY_RETENTION_SECONDS,),
        )


def record_product_scrape_error(
    product_id: int,
    *,
    provider: str,
    source_url: str,
    result_code: str,
    http_status: int | None,
    message: str,
    run_id: str,
    attempt: int,
    observed_at: int,
    captcha: bool = False,
    database: str | Path = DATABASE,
) -> int:
    """Attach one supplier failure to every shop listing that tracks the product."""

    database = DATABASE if database is None else database
    try:
        with connect_database(database) as conn:
            tables = {
                row[0] for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            if not {"listings", "products"} <= tables:
                return 0
            has_routes = "ebayListingRoutes" in tables
            route_join = (
                "LEFT JOIN ebayListingRoutes route ON route.shopId=listing.shopId "
                "AND route.ebayId=CAST(listing.ebayId AS TEXT)"
                if has_routes else ""
            )
            discovered_filter = (
                "AND NOT EXISTS (SELECT 1 FROM ebayDiscoveredListings discovered "
                "WHERE discovered.shopId=listing.shopId "
                "AND discovered.ebayId=CAST(listing.ebayId AS TEXT) "
                "AND discovered.remoteState<>'active')"
                if "ebayDiscoveredListings" in tables else ""
            )
            marketplace = "COALESCE(route.marketplaceId, '')" if has_routes else "''"
            rows = conn.execute(
                f"""SELECT DISTINCT listing.shopId, CAST(listing.ebayId AS TEXT),
                            COALESCE(product.title, ''), {marketplace}
                     FROM listings listing
                     JOIN products product ON product.id=listing.productId
                     {route_join}
                     WHERE listing.productId=? {discovered_filter}""",
                (int(product_id),),
            ).fetchall()
    except sqlite3.OperationalError:
        return 0
    for shop_id, ebay_id, title, marketplace_id in rows:
        record_activity_event(
            int(shop_id),
            "error",
            "supplier_scrape_failed",
            str(title or f"Supplier scrape failed for product {product_id}"),
            subject_type="product",
            subject_id=str(product_id),
            marketplace_id=str(marketplace_id or ""),
            source="supplier_scrape",
            outcome="error",
            details={
                "ebayId": str(ebay_id or ""),
                "provider": provider,
                "url": source_url,
                "resultCode": result_code,
                "httpStatus": http_status,
                "message": message,
                "attempt": attempt,
                "captcha": bool(captcha),
            },
            source_key=f"supplier_scrape:{shop_id}:{ebay_id}:{run_id}:{attempt}",
            created_at=observed_at,
            database=database,
        )
    return len(rows)


def record_activity_event(
    shop_id: int,
    category: str,
    action: str,
    title: str,
    *,
    subject_type: str = "",
    subject_id: str = "",
    marketplace_id: str = "",
    source: str,
    actor: str = "system",
    outcome: str = "success",
    before: dict | None = None,
    after: dict | None = None,
    details: dict | None = None,
    source_key: str | None = None,
    created_at: int | None = None,
    database: str | Path = DATABASE,
    _schema_ready: bool = False,
    _connection: sqlite3.Connection | None = None,
) -> None:
    if shop_id <= 0 or category not in ACTIVITY_CATEGORIES:
        raise ActivityError("invalid Activity shop or category")
    if not action.strip() or not title.strip() or not source.strip():
        raise ActivityError("Activity action, title and source are required")
    timestamp = int(time.time()) if created_at is None else int(created_at)
    if not _schema_ready:
        initialize_activity_schema(database)
    if timestamp < int(time.time()) - ACTIVITY_RETENTION_SECONDS:
        return
    statement = """
        INSERT OR IGNORE INTO ebayActivityEvents (
            shopId, category, action, title, subjectType, subjectId,
            marketplaceId, source, actor, outcome, beforeJson, afterJson,
            detailsJson, sourceKey, created
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """
    values = (
        shop_id,
        category,
        action.strip(),
        title.strip(),
        subject_type,
        subject_id,
        marketplace_id,
        source.strip(),
        actor,
        outcome,
        _encode(before),
        _encode(after),
        _encode(details or {}),
        source_key,
        timestamp,
    )
    if _connection is not None:
        _connection.execute(statement, values)
        return
    with connect_database(database) as conn:
        conn.execute(statement, values)


def list_activity_events(
    shop_id: int,
    *,
    category: str | None = None,
    nature: str | None = None,
    view: str = "all",
    search: str = "",
    limit: int = 50,
    offset: int = 0,
    database: str | Path = DATABASE,
) -> tuple[list[ActivityEvent], int]:
    if shop_id <= 0 or limit < 1 or limit > 200 or offset < 0:
        raise ActivityError("invalid Activity pagination")
    if category is not None and category not in ACTIVITY_CATEGORIES:
        raise ActivityError("unsupported Activity category")
    if nature is not None and nature not in ACTIVITY_NATURES:
        raise ActivityError("unsupported Activity nature")
    if view not in ACTIVITY_VIEWS:
        raise ActivityError("unsupported Activity view")
    # Projection imports legacy events. A concurrent supplier write must not
    # hide the activity that is already persisted and readable.
    try:
        project_existing_activity(shop_id, database=database)
    except sqlite3.OperationalError as exc:
        if "locked" not in str(exc).lower():
            raise
    clauses = ["shopId=?"]
    params: list[object] = [shop_id]
    if category:
        clauses.append("category=?")
        params.append(category)
    if nature:
        clauses.append(_nature_clause(nature))
    if view == "important" and not (category or nature or search.strip()):
        placeholders = ",".join("?" for _ in _TECHNICAL_ACTIONS)
        clauses.append(
            f"(outcome='error' OR actor<>'system' OR action NOT IN ({placeholders}))"
        )
        params.extend(sorted(_TECHNICAL_ACTIONS))
    if search.strip():
        term = f"%{search.strip()}%"
        clauses.append(
            "(title LIKE ? OR subjectId LIKE ? OR action LIKE ? OR source LIKE ? "
            "OR marketplaceId LIKE ? OR detailsJson LIKE ?)"
        )
        params.extend((term, term, term, term, term, term))
    where = " WHERE " + " AND ".join(clauses)
    with connect_database(database) as conn:
        total = int(conn.execute("SELECT COUNT(*) FROM ebayActivityEvents" + where, params).fetchone()[0])
        rows = conn.execute(
            "SELECT id, shopId, category, action, title, subjectType, subjectId, "
            "marketplaceId, source, actor, outcome, beforeJson, afterJson, detailsJson, created "
            "FROM ebayActivityEvents" + where + " ORDER BY created DESC, id DESC LIMIT ? OFFSET ?",
            (*params, limit, offset),
        ).fetchall()
    return [_from_row(row) for row in rows], total


def get_activity_event(
    shop_id: int,
    event_id: int,
    *,
    database: str | Path = DATABASE,
) -> ActivityEvent | None:
    if shop_id <= 0 or event_id <= 0:
        raise ActivityError("invalid Activity event")
    initialize_activity_schema(database)
    with connect_database(database) as conn:
        row = conn.execute(
            "SELECT id, shopId, category, action, title, subjectType, subjectId, "
            "marketplaceId, source, actor, outcome, beforeJson, afterJson, detailsJson, created "
            "FROM ebayActivityEvents WHERE shopId=? AND id=?",
            (shop_id, event_id),
        ).fetchone()
    return _from_row(row) if row else None


def activity_view_counts(shop_id: int, *, database: str | Path = DATABASE) -> dict[str, int]:
    if shop_id <= 0:
        raise ActivityError("invalid Activity shop")
    initialize_activity_schema(database)
    placeholders = ",".join("?" for _ in _TECHNICAL_ACTIONS)
    with connect_database(database) as conn:
        all_count = int(
            conn.execute(
                "SELECT COUNT(*) FROM ebayActivityEvents WHERE shopId=?", (shop_id,)
            ).fetchone()[0]
        )
        important_count = int(
            conn.execute(
                f"SELECT COUNT(*) FROM ebayActivityEvents WHERE shopId=? "
                f"AND (outcome='error' OR actor<>'system' OR action NOT IN ({placeholders}))",
                (shop_id, *sorted(_TECHNICAL_ACTIONS)),
            ).fetchone()[0]
        )
    return {"important": important_count, "all": all_count}


def activity_nature_counts(shop_id: int, *, database: str | Path = DATABASE) -> dict[str, int]:
    if shop_id <= 0:
        raise ActivityError("invalid Activity shop")
    initialize_activity_schema(database)
    cutoff = int(time.time()) - ACTIVITY_RETENTION_SECONDS
    with connect_database(database) as conn:
        return {
            nature: int(
                conn.execute(
                    f"SELECT COUNT(*) FROM ebayActivityEvents WHERE shopId=? AND created>=? AND {_nature_clause(nature)}",
                    (shop_id, cutoff),
                ).fetchone()[0]
            )
            for nature in sorted(ACTIVITY_NATURES)
        }


def activity_aspect_resolution_metrics(
    shop_id: int,
    *,
    days: int = 30,
    database: str | Path = DATABASE,
) -> tuple[dict, ...]:
    """Read aspect transmission metrics without mutating the listing schema."""
    cutoff = int(time.time()) - max(1, int(days)) * 86400
    with connect_database(database) as conn:
        table_exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='ebayAspectResolutionEvents'"
        ).fetchone()
        if table_exists is None:
            return ()
        rows = conn.execute(
            """SELECT marketplaceId, categoryId, concept,
                      COUNT(*) AS attempts,
                      SUM(CASE WHEN outcome='resolved' THEN 1 ELSE 0 END) AS resolved
               FROM ebayAspectResolutionEvents
               WHERE created>=? AND shopId=?
               GROUP BY marketplaceId, categoryId, concept
               ORDER BY marketplaceId, categoryId, concept""",
            (cutoff, int(shop_id)),
        ).fetchall()
        category_names = _aspect_category_names(conn, int(shop_id), rows)
    return tuple(
        {
            "marketplaceId": str(row[0]),
            "categoryId": str(row[1]),
            "categoryName": category_names.get((str(row[0]), str(row[1])), ""),
            "concept": str(row[2]),
            "attempts": int(row[3]),
            "resolved": int(row[4] or 0),
            "transmissionRate": round(int(row[4] or 0) / int(row[3]), 4),
        }
        for row in rows
    )


def _aspect_category_names(
    conn: sqlite3.Connection,
    shop_id: int,
    metric_rows: list[tuple] | tuple[tuple, ...],
) -> dict[tuple[str, str], str]:
    """Resolve localized category labels without requiring Taxonomy tables."""
    keys = {(str(row[0]), str(row[1])) for row in metric_rows}
    if not keys:
        return {}
    tables = {
        str(row[0])
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
    }
    names: dict[tuple[str, str], str] = {}
    if "ebayTaxonomyCategories" in tables:
        for marketplace_id in sorted({key[0] for key in keys}):
            category_ids = sorted(key[1] for key in keys if key[0] == marketplace_id)
            for offset in range(0, len(category_ids), 300):
                chunk = category_ids[offset:offset + 300]
                placeholders = ",".join("?" for _ in chunk)
                cached = conn.execute(
                    f"""SELECT categoryId, name
                        FROM ebayTaxonomyCategories
                        WHERE marketplaceId=? AND categoryId IN ({placeholders})
                              AND TRIM(name)<>''
                        ORDER BY confirmed DESC, cachedAt DESC""",
                    (marketplace_id, *chunk),
                ).fetchall()
                for category_id, name in cached:
                    names.setdefault(
                        (marketplace_id, str(category_id)), str(name).strip()
                    )
    if "ebayDiscoveredListings" in tables:
        discovered = conn.execute(
            """SELECT marketplaceId, categoryId, categoryName
               FROM ebayDiscoveredListings
               WHERE shopId=? AND TRIM(categoryName)<>''
               ORDER BY updated DESC""",
            (shop_id,),
        ).fetchall()
        for marketplace_id, category_id, name in discovered:
            key = (str(marketplace_id), str(category_id))
            if key in keys:
                names.setdefault(key, str(name).strip())
    return names


def _nature_clause(nature: str) -> str:
    return {
        "captcha": "(detailsJson LIKE '%\"captcha\": true%' OR detailsJson LIKE '%CAPTCHA%')",
        "http_error": "(source='supplier_scrape' AND detailsJson LIKE '%\"resultCode\": \"HTTP_%')",
        "supplier_scrape": "source IN ('supplier_scrape','initial_supplier_scrape')",
        "unconfirmed": (
            "(source IN ('supplier_scrape','initial_supplier_scrape') "
            "AND detailsJson LIKE '%UNCONFIRMED%')"
        ),
        "sync": "(category IN ('sync','price','stock') OR source IN ('automatic_sync','manual_sync'))",
        "compliance": "(source='listing_compliance' OR action LIKE '%compliance%')",
        "publication": "source='pending_offer'",
        "operator": "actor='user'",
    }[nature]


def project_existing_activity(shop_id: int, *, database: str | Path = DATABASE) -> None:
    initialize_activity_schema(database)
    with connect_database(database) as conn:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        pending = []
        reviews = []
        sync_runs = []
        manual_sync_jobs = []
        compliance_errors = []
        initial_scrape_errors = []
        if {"ebayPendingOfferEvents", "ebayListingDrafts"} <= tables:
            pending = conn.execute(
                """
                SELECT event.id, event.listingDraftId, event.eventType,
                       event.fromStatus, event.toStatus, event.detailsJson,
                       event.created, draft.marketplaceId
                FROM ebayPendingOfferEvents event
                JOIN ebayListingDrafts draft ON draft.id=event.listingDraftId
                WHERE draft.shopId=?
                """,
                (shop_id,),
            ).fetchall()
        if {"ebayDraftReviewEvents", "ebayListingDrafts"} <= tables:
            reviews = conn.execute(
                """
                SELECT event.id, event.listingDraftId, event.reviewer,
                       event.decision, event.resultingStatus,
                       event.correctionsJson, event.comment, event.created,
                       draft.marketplaceId
                FROM ebayDraftReviewEvents event
                JOIN ebayListingDrafts draft ON draft.id=event.listingDraftId
                WHERE draft.shopId=?
                """,
                (shop_id,),
            ).fetchall()
        if "ebaySyncRuns" in tables:
            sync_columns = {
                str(column[1])
                for column in conn.execute("PRAGMA table_info(ebaySyncRuns)")
            }
            origin_column = "origin" if "origin" in sync_columns else "'automatic_sync'"
            sync_runs = conn.execute(
                f"""
                SELECT id, mode, status, requestedCount, updatedCount,
                       failedCount, errorSummary, startedAt, finishedAt,
                       {origin_column}
                FROM ebaySyncRuns WHERE shopId=?
                """,
                (shop_id,),
            ).fetchall()
        if "ebayManualListingSyncJobs" in tables:
            manual_sync_jobs = conn.execute(
                """SELECT jobId, scope, status, resultJson, error, created, updated
                   FROM ebayManualListingSyncJobs WHERE shopId=?
                     AND status IN ('completed', 'failed')""",
                (shop_id,),
            ).fetchall()
        if "ebayListingCompliance" in tables:
            compliance_errors = conn.execute(
                """SELECT ebayId, marketplaceId, lastError, updated
                   FROM ebayListingCompliance
                   WHERE shopId=? AND lastError IS NOT NULL AND TRIM(lastError)<>''""",
                (shop_id,),
            ).fetchall()
        if "ebayInitialScrapeRequests" in tables:
            product_join = (
                "LEFT JOIN products product ON product.id=request.productId"
                if "products" in tables else ""
            )
            product_title = "COALESCE(product.title, '')" if "products" in tables else "''"
            initial_scrape_errors = conn.execute(
                f"""SELECT request.productId, request.reason, request.status,
                          request.attemptCount, request.lastError, request.updated,
                          {product_title}
                   FROM ebayInitialScrapeRequests request
                   {product_join}
                   WHERE request.shopId=?
                     AND request.status IN ('retrying', 'failed')""",
                (shop_id,),
            ).fetchall()
    projection_conn = sqlite3.connect(database, timeout=15)
    for row in pending:
        event_type = str(row[2])
        is_error = event_type == "ERROR"
        record_activity_event(
            shop_id,
            "error" if is_error else "listing",
            event_type.casefold(),
            _pending_title(event_type),
            subject_type="listing_draft",
            subject_id=str(row[1]),
            marketplace_id=str(row[7]),
            source="pending_offer",
            outcome="error" if is_error else "success",
            before={"status": row[3]} if row[3] else None,
            after={"status": row[4]},
            details=_decode(row[5]),
            source_key=f"pending_offer:{row[0]}",
            created_at=int(row[6]),
            database=database,
            _schema_ready=True,
            _connection=projection_conn,
        )
    for row in reviews:
        record_activity_event(
            shop_id,
            "review",
            str(row[3]).casefold(),
            f"Listing draft {str(row[3]).casefold()}",
            subject_type="listing_draft",
            subject_id=str(row[1]),
            marketplace_id=str(row[8]),
            source="draft_review",
            actor=str(row[2]),
            after={"status": row[4]},
            details={"corrections": _decode_value(row[5]), "comment": row[6]},
            source_key=f"draft_review:{row[0]}",
            created_at=int(row[7]),
            database=database,
            _schema_ready=True,
            _connection=projection_conn,
        )
    for row in sync_runs:
        failed = str(row[2]).casefold() in {"failed", "error"}
        partial = not failed and int(row[5]) > 0
        manual_batch = str(row[9]) == "manual_sync"
        source = "manual_sync_batch" if manual_batch else "automatic_sync"
        subject = "Manual synchronization batch" if manual_batch else "eBay synchronization"
        record_activity_event(
            shop_id,
            "error" if failed else "sync",
            "sync_run_completed",
            f"{subject} failed" if failed else (
                f"{subject} partially completed"
                if partial else f"{subject} completed"
            ),
            subject_type="sync_run",
            subject_id=str(row[0]),
            source=source,
            outcome="error" if failed else ("warning" if partial else "success"),
            after={"requested": row[3], "updated": row[4], "failed": row[5]},
            details={
                "mode": row[1],
                "status": row[2],
                "error": row[6],
                "itemErrors": (
                    _decode_value(row[6])
                    if isinstance(_decode_value(row[6]), dict)
                    else {}
                ),
            },
            source_key=f"sync_run:{row[0]}",
            created_at=int(row[8] or row[7]),
            database=database,
            _schema_ready=True,
            _connection=projection_conn,
        )
        if partial:
            projection_conn.execute(
                """UPDATE ebayActivityEvents
                   SET category='sync', title=?,
                       outcome='warning'
                   WHERE sourceKey=?""",
                (f"{subject} partially completed", f"sync_run:{row[0]}"),
            )
    for row in manual_sync_jobs:
        failed = str(row[2]) == "failed"
        result = _decode(row[3])
        record_activity_event(
            shop_id,
            "error" if failed else "sync",
            "manual_sync_failed" if failed else "manual_sync_completed",
            "Manual synchronization failed" if failed else "Manual synchronization completed",
            subject_type="sync_job",
            subject_id=str(row[0]),
            source="manual_sync",
            outcome="error" if failed else "success",
            after=result if not failed else None,
            details={"scope": row[1], "error": row[4], **result},
            source_key=f"manual_sync:{row[0]}:{row[2]}",
            created_at=int(row[6] or row[5]),
            database=database,
            _schema_ready=True,
            _connection=projection_conn,
        )
    for row in compliance_errors:
        record_activity_event(
            shop_id,
            "error",
            "listing_compliance_warning",
            "Listing compliance requires attention",
            subject_type="ebay_listing",
            subject_id=str(row[0]),
            marketplace_id=str(row[1]),
            source="listing_compliance",
            outcome="error",
            details={"error": row[2]},
            source_key=f"listing_compliance:{shop_id}:{row[0]}:{row[2]}",
            created_at=int(row[3]),
            database=database,
            _schema_ready=True,
            _connection=projection_conn,
        )
    for row in initial_scrape_errors:
        failed = str(row[2]) == "failed"
        record_activity_event(
            shop_id,
            "error",
            "initial_scrape_failed" if failed else "initial_scrape_retrying",
            str(row[6] or f"Supplier check for product {row[0]}"),
            subject_type="product",
            subject_id=str(row[0]),
            source="initial_supplier_scrape",
            outcome="error",
            details={
                "reason": row[1],
                "status": row[2],
                "attemptCount": row[3],
                "error": row[4],
            },
            source_key=f"initial_supplier_scrape:{shop_id}:{row[0]}:{row[2]}:{row[5]}",
            created_at=int(row[5]),
            database=database,
            _schema_ready=True,
            _connection=projection_conn,
        )
    projection_conn.commit()
    projection_conn.close()
    _project_crawl_errors(shop_id, database=database)


def _project_crawl_errors(shop_id: int, *, database: str | Path) -> None:
    """Incrementally copy actionable crawl diagnostics into the one-year audit."""

    try:
        if Path(database).resolve() != Path(DATABASE).resolve():
            return
        from projects.seller_workspace.product.crawl_history import HISTORY_DATABASE

        history_database = Path(HISTORY_DATABASE)
        if not history_database.exists():
            return
        projection_name = f"crawl_errors:{shop_id}"
        with sqlite3.connect(database, timeout=15) as conn:
            watermark_row = conn.execute(
                "SELECT projectedThrough FROM ebayActivityProjectionState WHERE name=?",
                (projection_name,),
            ).fetchone()
            watermark = int(watermark_row[0]) if watermark_row else 0
            tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if not {"listings", "products"} <= tables:
                return
            product_columns = {row[1] for row in conn.execute("PRAGMA table_info(products)")}
            has_routes = "ebayListingRoutes" in tables
            title_expr = "COALESCE(product.title, '')" if "title" in product_columns else "''"
            url_expr = "COALESCE(product.url, '')" if "url" in product_columns else "''"
            route_join = (
                "LEFT JOIN ebayListingRoutes route ON route.shopId=listing.shopId "
                "AND route.ebayId=CAST(listing.ebayId AS TEXT)"
                if has_routes else ""
            )
            marketplace_expr = "COALESCE(route.marketplaceId, '')" if has_routes else "''"
            listing_rows = conn.execute(
                f"""SELECT listing.productId, CAST(listing.ebayId AS TEXT),
                           {title_expr}, {url_expr}, {marketplace_expr}
                    FROM listings listing
                    JOIN products product ON product.id=listing.productId
                    {route_join}
                    WHERE listing.shopId=?""",
                (shop_id,),
            ).fetchall()
        listings_by_product: dict[int, list[tuple[str, str, str, str]]] = {}
        for product_id, ebay_id, title, url, marketplace_id in listing_rows:
            listings_by_product.setdefault(int(product_id), []).append(
                (str(ebay_id or ""), str(title or ""), str(url or ""), str(marketplace_id or ""))
            )
        if not listings_by_product:
            return

        with sqlite3.connect(history_database, timeout=15) as history:
            latest = int(history.execute("SELECT COALESCE(MAX(id), 0) FROM crawl_observations").fetchone()[0])
            if latest <= watermark:
                return
            crawl_rows = history.execute(
                """SELECT run_id, product_id, provider, attempt, observed_at,
                          result_code, http_status, captcha, decision_reason
                   FROM crawl_observations
                   WHERE id>? AND id<=? AND observed_at>=?
                     AND (captcha=1 OR http_status>=400 OR result_code IN
                         ('FETCH_FAILED','PARSE_ERROR','PROVIDER_NOT_FOUND','OFFLINE_OR_ERROR'))
                   ORDER BY id""",
                (watermark, latest, int(time.time()) - ACTIVITY_RETENTION_SECONDS),
            ).fetchall()

        event_rows = []
        for run_id, product_id, provider, attempt, observed_at, result_code, http_status, captcha, reason in crawl_rows:
            for ebay_id, title, url, marketplace_id in listings_by_product.get(int(product_id), []):
                details = {
                    "ebayId": ebay_id,
                    "provider": provider,
                    "url": url,
                    "resultCode": result_code,
                    "httpStatus": http_status,
                    "message": reason,
                    "attempt": attempt,
                    "captcha": bool(captcha),
                }
                event_rows.append(
                    (
                        shop_id, "error", "supplier_scrape_failed",
                        title or f"Supplier scrape failed for product {product_id}",
                        "product", str(product_id), marketplace_id, "supplier_scrape",
                        "system", "error", None, None, _encode(details),
                        f"supplier_scrape:{shop_id}:{ebay_id}:{run_id}:{attempt}", int(observed_at),
                    )
                )
        with sqlite3.connect(database, timeout=15) as conn:
            conn.executemany(
                """INSERT OR IGNORE INTO ebayActivityEvents (
                       shopId, category, action, title, subjectType, subjectId,
                       marketplaceId, source, actor, outcome, beforeJson, afterJson,
                       detailsJson, sourceKey, created
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                event_rows,
            )
            conn.execute(
                """INSERT INTO ebayActivityProjectionState (name, projectedThrough)
                   VALUES (?, ?)
                   ON CONFLICT(name) DO UPDATE SET projectedThrough=excluded.projectedThrough,
                       updated=strftime('%s', 'now')""",
                (projection_name, latest),
            )
    except (OSError, sqlite3.Error):
        return


def _pending_title(event_type: str) -> str:
    return {
        "PREPARED": "Listing preparation started",
        "INVENTORY_ITEM_CREATED": "Inventory item created",
        "OFFER_CREATED": "eBay offer created",
        "PUBLISH_STARTED": "Listing publication started",
        "PUBLISHED_OUT_OF_STOCK": "Listing awaiting seller validation",
        "ACTIVATED": "Listing activated",
        "REJECTED": "Listing rejected",
        "ERROR": "eBay operation failed",
    }.get(event_type, event_type.replace("_", " ").title())


def _event_summary(event: ActivityEvent) -> str:
    """Build a bounded, useful list summary without exposing large payloads."""

    payload = event.after or event.details or event.before or {}
    if not isinstance(payload, dict) or not payload:
        return ""
    preferred = (
        "status", "scope", "requestedCount", "requested", "eligibleCount",
        "updatedCount", "updated", "failedCount", "failed", "apiCalls",
        "attemptCount", "resultCode", "httpStatus", "provider", "message", "error",
    )
    parts: list[str] = []
    consumed: set[str] = set()
    progress = payload.get("progress")
    if isinstance(progress, dict) and progress.get("total") is not None:
        parts.append(f"progress: {progress.get('done', 0)}/{progress['total']}")
        consumed.add("progress")
    for key in preferred:
        if key not in payload or key in consumed or payload[key] in (None, "", [], {}):
            continue
        parts.append(f"{_summary_label(key)}: {_summary_value(payload[key])}")
        consumed.add(key)
        if len(parts) >= 5:
            break
    if len(parts) < 5:
        for key, value in payload.items():
            if key in consumed or value in (None, "", [], {}):
                continue
            parts.append(f"{_summary_label(key)}: {_summary_value(value)}")
            if len(parts) >= 5:
                break
    summary = " · ".join(parts)
    return summary if len(summary) <= 240 else summary[:237].rstrip() + "…"


def _summary_label(value: str) -> str:
    labels = {
        "requestedCount": "requested",
        "eligibleCount": "eligible",
        "updatedCount": "updated",
        "failedCount": "failed",
        "apiCalls": "API calls",
        "attemptCount": "attempts",
        "resultCode": "result",
        "httpStatus": "HTTP",
    }
    return labels.get(value, value)


def _summary_value(value) -> str:
    if isinstance(value, list):
        return f"{len(value)} item(s)"
    if isinstance(value, dict):
        return f"{len(value)} field(s)"
    text = str(value).replace("\n", " ").strip()
    return text if len(text) <= 90 else text[:87].rstrip() + "…"


def _encode(value: dict | None) -> str | None:
    return json.dumps(value, ensure_ascii=False, sort_keys=True) if value is not None else None


def _decode(value) -> dict:
    try:
        decoded = json.loads(value) if value else {}
    except (TypeError, json.JSONDecodeError):
        return {}
    return decoded if isinstance(decoded, dict) else {}


def _decode_value(value):
    try:
        return json.loads(value) if value else None
    except (TypeError, json.JSONDecodeError):
        return str(value) if value is not None else None


def _from_row(row) -> ActivityEvent:
    return ActivityEvent(
        int(row[0]),
        int(row[1]),
        str(row[2]),
        str(row[3]),
        str(row[4]),
        str(row[5]),
        str(row[6]),
        str(row[7]),
        str(row[8]),
        str(row[9]),
        str(row[10]),
        _decode(row[11]) if row[11] else None,
        _decode(row[12]) if row[12] else None,
        _decode(row[13]),
        int(row[14]),
    )
