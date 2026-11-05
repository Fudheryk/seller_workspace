from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path

from projects.seller_workspace.core.database import DATABASE, connect_database, sqlite3

INITIAL_SCRAPE_SCHEMA = """
CREATE TABLE IF NOT EXISTS ebayInitialScrapeRequests (
    shopId INTEGER NOT NULL,
    productId INTEGER NOT NULL,
    reason TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK(status IN ('pending', 'running', 'retrying', 'completed', 'failed')),
    attemptCount INTEGER NOT NULL DEFAULT 0,
    nextAttemptAt INTEGER,
    lastStartedAt INTEGER,
    lastCompletedAt INTEGER,
    lastError TEXT,
    created INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    updated INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    PRIMARY KEY(shopId, productId)
);
CREATE INDEX IF NOT EXISTS idx_ebayInitialScrapeRequests_due
    ON ebayInitialScrapeRequests(status, nextAttemptAt);
"""


@dataclass(frozen=True)
class InitialScrapeRequest:
    shop_id: int
    product_id: int
    reason: str
    status: str
    attempt_count: int
    next_attempt_at: int | None
    last_started_at: int | None
    last_completed_at: int | None
    last_error: str | None

    def to_dict(self) -> dict:
        return {
            "shopId": self.shop_id,
            "productId": self.product_id,
            "reason": self.reason,
            "status": self.status,
            "attemptCount": self.attempt_count,
            "nextAttemptAt": self.next_attempt_at,
            "lastStartedAt": self.last_started_at,
            "lastCompletedAt": self.last_completed_at,
            "lastError": self.last_error,
        }


def initialize_initial_scrape_schema(database: str | Path = DATABASE) -> None:
    with connect_database(database) as conn:
        conn.executescript(INITIAL_SCRAPE_SCHEMA)


def schedule_initial_scrape(
    shop_id: int,
    product_id: int,
    *,
    reason: str,
    now: int | None = None,
    database: str | Path = DATABASE,
) -> InitialScrapeRequest:
    if shop_id <= 0 or product_id <= 0 or not str(reason).strip():
        raise ValueError("shop_id, product_id and reason are required")
    timestamp = int(time.time()) if now is None else int(now)
    initialize_initial_scrape_schema(database)
    with connect_database(database) as conn:
        conn.execute(
            """
            INSERT INTO ebayInitialScrapeRequests (
                shopId, productId, reason, status, attemptCount, nextAttemptAt,
                lastStartedAt, lastCompletedAt, lastError
            ) VALUES (?, ?, ?, 'pending', 0, ?, NULL, NULL, NULL)
            ON CONFLICT(shopId, productId) DO UPDATE SET
                reason=excluded.reason, status='pending', attemptCount=0,
                nextAttemptAt=excluded.nextAttemptAt, lastStartedAt=NULL,
                lastCompletedAt=NULL, lastError=NULL,
                updated=strftime('%s', 'now')
            """,
            (shop_id, product_id, str(reason).strip(), timestamp),
        )
    return get_initial_scrape_request(shop_id, product_id, database=database)


def claim_due_initial_scrapes(
    *, now: int | None = None, limit: int = 50, database: str | Path = DATABASE
) -> tuple[InitialScrapeRequest, ...]:
    if limit < 1 or limit > 200:
        raise ValueError("limit must be between 1 and 200")
    timestamp = int(time.time()) if now is None else int(now)
    initialize_initial_scrape_schema(database)
    with connect_database(database) as conn:
        conn.execute("BEGIN IMMEDIATE")
        # Amazon verification belongs exclusively to Supplier Monitor.  A new
        # association may still create an initial-scrape request; close that
        # server request without fetching the page and let the browser queue
        # perform the first observation.
        if conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='products'"
        ).fetchone() and "url" in {
            str(row[1]) for row in conn.execute("PRAGMA table_info(products)").fetchall()
        }:
            conn.execute(
                """
                UPDATE ebayInitialScrapeRequests
                SET status='completed', nextAttemptAt=NULL, lastCompletedAt=?,
                    lastError=NULL, updated=strftime('%s', 'now')
                WHERE status='pending'
                  AND EXISTS (
                      SELECT 1 FROM products product
                      WHERE product.id=ebayInitialScrapeRequests.productId
                        AND instr(LOWER(COALESCE(product.url, '')), 'amazon.') > 0
                  )
                """,
                (timestamp,),
            )
        protection_filter = ""
        if conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='ebayListingProtections'"
        ).fetchone():
            protection_filter = """
            AND NOT EXISTS (
                SELECT 1 FROM listings listing
                JOIN ebayListingProtections protection
                  ON protection.shopId=listing.shopId
                 AND protection.ebayId=CAST(listing.ebayId AS TEXT)
                WHERE listing.shopId=ebayInitialScrapeRequests.shopId
                  AND listing.productId=ebayInitialScrapeRequests.productId
            )
            """
        rows = conn.execute(
            f"""
            SELECT shopId, productId FROM ebayInitialScrapeRequests
            WHERE status='pending' AND nextAttemptAt <= ?
            {protection_filter}
            ORDER BY nextAttemptAt, shopId, productId LIMIT ?
            """,
            (timestamp, limit),
        ).fetchall()
        for shop_id, product_id in rows:
            conn.execute(
                """
                UPDATE ebayInitialScrapeRequests
                SET status='running', attemptCount=attemptCount+1,
                    lastStartedAt=?, updated=strftime('%s', 'now')
                WHERE shopId=? AND productId=? AND status='pending'
                """,
                (timestamp, shop_id, product_id),
            )
    return tuple(
        get_initial_scrape_request(int(shop_id), int(product_id), database=database)
        for shop_id, product_id in rows
    )


def finish_initial_scrapes(
    requests: tuple[InitialScrapeRequest, ...] | list[InitialScrapeRequest],
    *,
    processed_product_ids=(),
    captcha_product_ids=(),
    error: str | None = None,
    now: int | None = None,
    database: str | Path = DATABASE,
) -> None:
    timestamp = int(time.time()) if now is None else int(now)
    processed = {int(value) for value in processed_product_ids}
    captcha = {int(value) for value in captcha_product_ids}
    initialize_initial_scrape_schema(database)
    with connect_database(database) as conn:
        for request in requests:
            if error:
                status, next_attempt, completed, detail = "pending", timestamp + 300, None, str(error)
            elif request.product_id in captcha:
                retry = conn.execute(
                    "SELECT status, nextRetryAt FROM productScrapeRetries WHERE productId=?",
                    (request.product_id,),
                ).fetchone()
                if retry and str(retry[0]) == "pending":
                    status, next_attempt, completed, detail = "retrying", int(retry[1]), None, "CAPTCHA retry scheduled"
                else:
                    status, next_attempt, completed, detail = "failed", None, timestamp, "CAPTCHA retries exhausted"
            elif request.product_id in processed:
                status, next_attempt, completed, detail = "completed", None, timestamp, None
            else:
                status, next_attempt, completed, detail = "pending", timestamp + 300, None, "product was not processed"
            conn.execute(
                """
                UPDATE ebayInitialScrapeRequests
                SET status=?, nextAttemptAt=?, lastCompletedAt=?, lastError=?,
                    updated=strftime('%s', 'now')
                WHERE shopId=? AND productId=?
                """,
                (status, next_attempt, completed, detail, request.shop_id, request.product_id),
            )


def complete_retrying_initial_scrapes(
    product_ids, *, now: int | None = None, database: str | Path = DATABASE
) -> None:
    values = sorted({int(value) for value in product_ids})
    if not values:
        return
    timestamp = int(time.time()) if now is None else int(now)
    initialize_initial_scrape_schema(database)
    placeholders = ",".join("?" for _ in values)
    with connect_database(database) as conn:
        conn.execute(
            f"""
            UPDATE ebayInitialScrapeRequests
            SET status='completed', nextAttemptAt=NULL, lastCompletedAt=?,
                lastError=NULL, updated=strftime('%s', 'now')
            WHERE status='retrying' AND productId IN ({placeholders})
            """,
            (timestamp, *values),
        )


def refresh_retrying_initial_scrapes(
    product_ids, *, now: int | None = None, database: str | Path = DATABASE
) -> None:
    """Mirror a later CAPTCHA retry state into the original check request."""

    values = sorted({int(value) for value in product_ids})
    if not values:
        return
    timestamp = int(time.time()) if now is None else int(now)
    initialize_initial_scrape_schema(database)
    with connect_database(database) as conn:
        for product_id in values:
            retry = conn.execute(
                "SELECT status, nextRetryAt FROM productScrapeRetries WHERE productId=?",
                (product_id,),
            ).fetchone()
            if retry and str(retry[0]) == "pending":
                status, next_attempt, completed, detail = "retrying", int(retry[1]), None, "CAPTCHA retry scheduled"
            else:
                status, next_attempt, completed, detail = "failed", None, timestamp, "CAPTCHA retries exhausted"
            conn.execute(
                """
                UPDATE ebayInitialScrapeRequests
                SET status=?, nextAttemptAt=?, lastCompletedAt=?, lastError=?,
                    updated=strftime('%s', 'now')
                WHERE status='retrying' AND productId=?
                """,
                (status, next_attempt, completed, detail, product_id),
            )


def get_initial_scrape_request(
    shop_id: int, product_id: int, *, database: str | Path = DATABASE
) -> InitialScrapeRequest:
    initialize_initial_scrape_schema(database)
    with connect_database(database) as conn:
        row = conn.execute(
            """
            SELECT shopId, productId, reason, status, attemptCount, nextAttemptAt,
                   lastStartedAt, lastCompletedAt, lastError
            FROM ebayInitialScrapeRequests WHERE shopId=? AND productId=?
            """,
            (shop_id, product_id),
        ).fetchone()
    if row is None:
        raise LookupError("initial scrape request not found")
    return _row(row)


def get_initial_scrape_requests(
    shop_id: int, product_ids, *, database: str | Path = DATABASE
) -> dict[int, InitialScrapeRequest]:
    values = sorted({int(value) for value in product_ids})
    if not values:
        return {}
    initialize_initial_scrape_schema(database)
    placeholders = ",".join("?" for _ in values)
    with connect_database(database) as conn:
        rows = conn.execute(
            f"""
            SELECT shopId, productId, reason, status, attemptCount, nextAttemptAt,
                   lastStartedAt, lastCompletedAt, lastError
            FROM ebayInitialScrapeRequests
            WHERE shopId=? AND productId IN ({placeholders})
            """,
            (shop_id, *values),
        ).fetchall()
    return {int(row[1]): _row(row) for row in rows}


def _row(row) -> InitialScrapeRequest:
    return InitialScrapeRequest(
        int(row[0]), int(row[1]), str(row[2]), str(row[3]), int(row[4]),
        int(row[5]) if row[5] is not None else None,
        int(row[6]) if row[6] is not None else None,
        int(row[7]) if row[7] is not None else None,
        str(row[8]) if row[8] is not None else None,
    )
