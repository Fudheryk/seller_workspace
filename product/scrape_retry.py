from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path

from projects.seller_workspace.core.database import DATABASE, connect_database, sqlite3

CAPTCHA_RETRY_DELAYS_SECONDS = (5 * 60, 10 * 60, 15 * 60, 30 * 60, 60 * 60)


@dataclass(frozen=True)
class ScrapeRetry:
    product_id: int
    provider: str
    reason: str
    attempt_index: int
    next_retry_at: int | None
    status: str


def schedule_captcha_retry(
    product_id: int,
    provider: str,
    reason: str,
    *,
    retry_attempt: int | None = None,
    now: int | None = None,
    database: str | Path = DATABASE,
) -> ScrapeRetry:
    """Start or advance the durable 5/10/15/30/60-minute retry sequence."""

    current_time = int(time.time()) if now is None else int(now)
    if retry_attempt is None:
        next_attempt = 0
    else:
        next_attempt = int(retry_attempt) + 1
    exhausted = next_attempt >= len(CAPTCHA_RETRY_DELAYS_SECONDS)
    stored_attempt = len(CAPTCHA_RETRY_DELAYS_SECONDS) - 1 if exhausted else next_attempt
    next_retry_at = None if exhausted else current_time + CAPTCHA_RETRY_DELAYS_SECONDS[next_attempt]
    status = "exhausted" if exhausted else "pending"
    with connect_database(database) as conn:
        conn.execute(
            """
            INSERT INTO productScrapeRetries (
                productId, provider, reason, attemptIndex, nextRetryAt, status,
                firstCaptchaAt, lastCaptchaAt
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(productId) DO UPDATE SET
                provider = excluded.provider,
                reason = excluded.reason,
                attemptIndex = excluded.attemptIndex,
                nextRetryAt = excluded.nextRetryAt,
                status = excluded.status,
                firstCaptchaAt = CASE
                    WHEN productScrapeRetries.status = 'exhausted' AND excluded.status = 'pending'
                        THEN excluded.firstCaptchaAt
                    ELSE productScrapeRetries.firstCaptchaAt
                END,
                lastCaptchaAt = excluded.lastCaptchaAt,
                updated = strftime('%s', 'now')
            """,
            (
                product_id,
                provider or "unknown",
                reason or "CAPTCHA",
                stored_attempt,
                next_retry_at,
                status,
                current_time,
                current_time,
            ),
        )
    return get_scrape_retry(product_id, database=database)


def get_scrape_retry(product_id: int, *, database: str | Path = DATABASE) -> ScrapeRetry:
    with connect_database(database) as conn:
        row = conn.execute(
            """
            SELECT productId, provider, reason, attemptIndex, nextRetryAt, status
            FROM productScrapeRetries WHERE productId = ?
            """,
            (product_id,),
        ).fetchone()
    if not row:
        raise LookupError(f"no scrape retry for product {product_id}")
    return ScrapeRetry(
        product_id=int(row[0]),
        provider=str(row[1]),
        reason=str(row[2]),
        attempt_index=int(row[3]),
        next_retry_at=int(row[4]) if row[4] is not None else None,
        status=str(row[5]),
    )


def fetch_due_scrape_retries(
    *,
    now: int | None = None,
    database: str | Path = DATABASE,
) -> list[ScrapeRetry]:
    current_time = int(time.time()) if now is None else int(now)
    with connect_database(database) as conn:
        rows = conn.execute(
            """
            SELECT productId, provider, reason, attemptIndex, nextRetryAt, status
            FROM productScrapeRetries
            WHERE status = 'pending' AND nextRetryAt <= ?
            ORDER BY nextRetryAt, productId
            """,
            (current_time,),
        ).fetchall()
    return [
        ScrapeRetry(
            product_id=int(row[0]),
            provider=str(row[1]),
            reason=str(row[2]),
            attempt_index=int(row[3]),
            next_retry_at=int(row[4]),
            status=str(row[5]),
        )
        for row in rows
    ]


def clear_scrape_retry(product_id: int, *, database: str | Path = DATABASE) -> None:
    with connect_database(database) as conn:
        conn.execute("DELETE FROM productScrapeRetries WHERE productId = ?", (product_id,))
