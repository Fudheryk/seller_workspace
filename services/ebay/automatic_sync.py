from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path

from projects.seller_workspace.core.database import DATABASE, connect_database, sqlite3
from projects.seller_workspace.services.ebay.listing.models import ListingContractError

DEFAULT_INTERVAL_SECONDS = 12 * 60 * 60
FAILED_RETRY_SECONDS = 30 * 60
DELTA_SYNC_DEBOUNCE_SECONDS = 5 * 60
DELTA_SYNC_MIN_INTERVAL_SECONDS = 60 * 60


@dataclass(frozen=True)
class AutomaticSyncSettings:
    shop_id: int
    enabled: bool = False
    interval_seconds: int = DEFAULT_INTERVAL_SECONDS
    next_due_at: int | None = None
    last_started_at: int | None = None
    last_completed_at: int | None = None
    last_status: str = "never"
    last_error: str | None = None


def get_automatic_sync_settings(
    shop_id: int,
    *,
    database: str | Path = DATABASE,
) -> AutomaticSyncSettings:
    _validate_shop_id(shop_id)
    with connect_database(database) as conn:
        row = conn.execute(
            """
            SELECT shopId, automaticPriceUpdateEnabled, intervalSeconds, nextDueAt,
                   lastStartedAt, lastCompletedAt, lastStatus, lastError
            FROM ebayAutomaticSyncSettings
            WHERE shopId = ?
            """,
            (shop_id,),
        ).fetchone()
    if not row:
        return AutomaticSyncSettings(shop_id=shop_id)
    return AutomaticSyncSettings(
        shop_id=int(row[0]),
        enabled=bool(row[1]),
        interval_seconds=int(row[2]),
        next_due_at=_optional_int(row[3]),
        last_started_at=_optional_int(row[4]),
        last_completed_at=_optional_int(row[5]),
        last_status=str(row[6]),
        last_error=str(row[7]) if row[7] is not None else None,
    )


def configure_automatic_sync(
    shop_id: int,
    enabled: bool,
    *,
    interval_seconds: int = DEFAULT_INTERVAL_SECONDS,
    now: int | None = None,
    database: str | Path = DATABASE,
) -> AutomaticSyncSettings:
    """Enable/disable the independent 12-hour price/stock synchronization switch."""

    _validate_shop_id(shop_id)
    if interval_seconds < 3600:
        raise ListingContractError("automatic sync interval must be at least one hour")
    current_time = int(time.time()) if now is None else int(now)
    with connect_database(database) as conn:
        conn.execute(
            """
            INSERT INTO ebayAutomaticSyncSettings (
                shopId, automaticPriceUpdateEnabled, intervalSeconds, nextDueAt
            ) VALUES (?, ?, ?, ?)
            ON CONFLICT(shopId) DO UPDATE SET
                automaticPriceUpdateEnabled = excluded.automaticPriceUpdateEnabled,
                intervalSeconds = excluded.intervalSeconds,
                nextDueAt = CASE
                    WHEN excluded.automaticPriceUpdateEnabled = 0 THEN NULL
                    WHEN ebayAutomaticSyncSettings.automaticPriceUpdateEnabled = 0
                        THEN excluded.nextDueAt
                    ELSE ebayAutomaticSyncSettings.nextDueAt
                END,
                updated = strftime('%s', 'now')
            """,
            (shop_id, int(enabled), interval_seconds, current_time if enabled else None),
        )
    return get_automatic_sync_settings(shop_id, database=database)


def claim_due_shop_ids(
    *,
    now: int | None = None,
    database: str | Path = DATABASE,
) -> list[int]:
    """Atomically claim due shops that also have a connected and API-enabled account."""

    current_time = int(time.time()) if now is None else int(now)
    claimed: list[int] = []
    with connect_database(database) as conn:
        conn.execute("BEGIN IMMEDIATE")
        rows = conn.execute(
            """
            SELECT settings.shopId
            FROM ebayAutomaticSyncSettings settings
            JOIN shopEbayAccounts shopAccount ON shopAccount.shopId = settings.shopId
            JOIN ebayAccounts account ON account.id = shopAccount.ebayAccountId
            WHERE settings.automaticPriceUpdateEnabled = 1
              AND COALESCE(settings.nextDueAt, 0) <= ?
              AND shopAccount.enabled = 1
              AND shopAccount.updateMode IN ('api', 'both')
              AND account.status = 'connected'
              AND EXISTS (
                  SELECT 1
                  FROM shopFeatures shopFeature
                  JOIN features feature ON feature.id = shopFeature.featureId
                  WHERE shopFeature.shopId = settings.shopId
                    AND feature.functionName = 'access'
                    AND shopFeature.start <= ?
                    AND shopFeature.end >= ?
              )
            ORDER BY settings.shopId
            """,
            (current_time, current_time, current_time),
        ).fetchall()
        claimed = [int(row[0]) for row in rows]
        if claimed:
            placeholders = ",".join("?" for _ in claimed)
            conn.execute(
                f"""
                UPDATE ebayAutomaticSyncSettings
                SET lastStatus = 'running', lastStartedAt = ?, lastError = NULL,
                    nextDueAt = ?, updated = ?
                WHERE shopId IN ({placeholders})
                """,
                (current_time, current_time + FAILED_RETRY_SECONDS, current_time, *claimed),
            )
    return claimed


def finish_automatic_sync(
    shop_id: int,
    *,
    success: bool,
    error: str | None = None,
    now: int | None = None,
    database: str | Path = DATABASE,
) -> AutomaticSyncSettings:
    _validate_shop_id(shop_id)
    current_time = int(time.time()) if now is None else int(now)
    with connect_database(database) as conn:
        row = conn.execute(
            "SELECT intervalSeconds FROM ebayAutomaticSyncSettings WHERE shopId = ?",
            (shop_id,),
        ).fetchone()
        if not row:
            raise ListingContractError(f"automatic sync is not configured for shop {shop_id}")
        delay = int(row[0]) if success else FAILED_RETRY_SECONDS
        conn.execute(
            """
            UPDATE ebayAutomaticSyncSettings
            SET nextDueAt = ?, lastCompletedAt = ?, lastStatus = ?, lastError = ?,
                updated = ?
            WHERE shopId = ?
            """,
            (
                current_time + delay,
                current_time,
                "success" if success else "failed",
                None if success else (error or "automatic synchronization failed")[:1000],
                current_time,
                shop_id,
            ),
        )
    return get_automatic_sync_settings(shop_id, database=database)


def request_automatic_sync(
    shop_id: int,
    *,
    now: int | None = None,
    database: str | Path = DATABASE,
) -> bool:
    """Bring an enabled shop's next check forward without enabling publication."""

    _validate_shop_id(shop_id)
    current_time = int(time.time()) if now is None else int(now)
    with connect_database(database) as conn:
        cursor = conn.execute(
            """
            UPDATE ebayAutomaticSyncSettings
            SET nextDueAt = CASE
                    WHEN nextDueAt IS NULL OR nextDueAt > ? THEN ?
                    ELSE nextDueAt
                END,
                updated = ?
            WHERE shopId = ? AND automaticPriceUpdateEnabled = 1
            """,
            (current_time, current_time, current_time, shop_id),
        )
    return cursor.rowcount == 1


def request_product_delta_sync(
    product_ids: list[int] | tuple[int, ...],
    *,
    now: int | None = None,
    debounce_seconds: int = DELTA_SYNC_DEBOUNCE_SECONDS,
    min_interval_seconds: int = DELTA_SYNC_MIN_INTERVAL_SECONDS,
    database: str | Path = DATABASE,
) -> list[int]:
    """Schedule one coalesced eBay delta run for shops affected by product changes.

    The dispatcher still computes the complete canonical state, but
    ``filter_changed_listing_rows`` sends only price/quantity differences.  A
    one-hour floor between completed runs bounds API churn while the debounce
    groups observations arriving from several browser workers.
    """

    if debounce_seconds < 0 or min_interval_seconds < 60:
        raise ListingContractError("invalid delta synchronization cadence")
    current_time = int(time.time()) if now is None else int(now)
    shop_ids = get_enabled_shop_ids_for_products(
        product_ids, now=current_time, database=database
    )
    scheduled: list[int] = []
    with connect_database(database) as conn:
        for shop_id in shop_ids:
            row = conn.execute(
                """
                SELECT lastCompletedAt
                FROM ebayAutomaticSyncSettings
                WHERE shopId=? AND automaticPriceUpdateEnabled=1
                """,
                (shop_id,),
            ).fetchone()
            if row is None:
                continue
            next_allowed = int(row[0] or 0) + int(min_interval_seconds)
            requested_at = max(current_time + int(debounce_seconds), next_allowed)
            cursor = conn.execute(
                """
                UPDATE ebayAutomaticSyncSettings
                SET nextDueAt=CASE
                        WHEN nextDueAt IS NULL OR nextDueAt>? THEN ?
                        ELSE nextDueAt
                    END,
                    updated=?
                WHERE shopId=? AND automaticPriceUpdateEnabled=1
                """,
                (requested_at, requested_at, current_time, shop_id),
            )
            if cursor.rowcount:
                scheduled.append(shop_id)
    return scheduled


def get_enabled_shop_ids_for_products(
    product_ids: list[int] | tuple[int, ...],
    *,
    now: int | None = None,
    database: str | Path = DATABASE,
) -> list[int]:
    """Return enrolled automatic shops containing any selected product."""

    normalized_ids = sorted({int(product_id) for product_id in product_ids})
    if not normalized_ids:
        return []
    current_time = int(time.time()) if now is None else int(now)
    placeholders = ",".join("?" for _ in normalized_ids)
    with connect_database(database) as conn:
        rows = conn.execute(
            f"""
            SELECT DISTINCT settings.shopId
            FROM ebayAutomaticSyncSettings settings
            JOIN shopEbayAccounts shopAccount ON shopAccount.shopId = settings.shopId
            JOIN ebayAccounts account ON account.id = shopAccount.ebayAccountId
            JOIN listings listing ON listing.shopId = settings.shopId
            JOIN shopFeatures shopFeature ON shopFeature.shopId = settings.shopId
            JOIN features feature ON feature.id = shopFeature.featureId
            WHERE settings.automaticPriceUpdateEnabled = 1
              AND shopAccount.enabled = 1
              AND shopAccount.updateMode IN ('api', 'both')
              AND account.status = 'connected'
              AND feature.functionName = 'access'
              AND shopFeature.start <= ? AND shopFeature.end >= ?
              AND listing.productId IN ({placeholders})
            ORDER BY settings.shopId
            """,
            (current_time, current_time, *normalized_ids),
        ).fetchall()
    return [int(row[0]) for row in rows]


def _validate_shop_id(shop_id: int) -> None:
    if shop_id <= 0:
        raise ListingContractError("shop_id must be greater than zero")


def _optional_int(value: object) -> int | None:
    return int(value) if value is not None else None
