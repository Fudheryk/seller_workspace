from projects.seller_workspace.core.database import connect_database
import base64
import binascii
import hashlib
import json
import os
import time
from dataclasses import dataclass

import requests
from cryptography.fernet import Fernet, InvalidToken

from projects.seller_workspace.core.database import DATABASE, sqlite3
from projects.seller_workspace.services.ebay.client import EbayApiError, EbayConfigurationError
from projects.seller_workspace.services.ebay.config import load_ebay_oauth_config

TOKEN_REFRESH_MARGIN_SECONDS = 120
ENROLLMENT_DISCOVERY_RETRY_SECONDS = 30 * 60
ENROLLMENT_DISCOVERY_MAX_ATTEMPTS = 3


@dataclass(frozen=True)
class EbayAccountConnection:
    account_id: int
    shop_id: int
    environment: str
    access_token_encrypted: str | None
    access_token_expires_at: int | None
    refresh_token_encrypted: str
    refresh_token_expires_at: int | None
    scopes: str
    enabled: bool
    update_mode: str
    max_updates_per_run: int
    max_price_change_percent: float
    allow_zero_quantity: bool


@dataclass(frozen=True)
class EbayEnrollmentDiscoveryState:
    shop_id: int
    status: str = "not_scheduled"
    attempt_count: int = 0
    next_attempt_at: int | None = None
    last_started_at: int | None = None
    last_completed_at: int | None = None
    marketplaces: tuple[dict, ...] = ()
    listing_audit: dict | None = None
    last_error: str | None = None


def _database_path(database: str | None) -> str:
    return database or DATABASE


def initialize_ebay_account_tables(database: str | None = None) -> None:
    database = _database_path(database)
    with connect_database(database) as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS ebayAccounts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                environment TEXT NOT NULL CHECK(environment IN ('production', 'sandbox')),
                identityHash TEXT NOT NULL,
                eiasTokenHash TEXT,
                userIdEncrypted TEXT,
                refreshTokenEncrypted TEXT NOT NULL,
                refreshTokenExpiresAt INTEGER,
                accessTokenEncrypted TEXT,
                accessTokenExpiresAt INTEGER,
                scopes TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'connected'
                    CHECK(status IN ('connected', 'reconnect_required', 'revoked', 'deleted')),
                lastRefreshAt INTEGER,
                lastError TEXT,
                created INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
                updated INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
                UNIQUE(environment, identityHash)
            );

            CREATE INDEX IF NOT EXISTS idx_ebayAccounts_eiasTokenHash
                ON ebayAccounts(eiasTokenHash);

            CREATE TABLE IF NOT EXISTS shopEbayAccounts (
                shopId INTEGER PRIMARY KEY,
                ebayAccountId INTEGER NOT NULL,
                marketplaceId TEXT NOT NULL,
                siteId INTEGER NOT NULL,
                enabled INTEGER NOT NULL DEFAULT 0 CHECK(enabled IN (0, 1)),
                updateMode TEXT NOT NULL DEFAULT 'dry_run'
                    CHECK(updateMode IN ('dry_run', 'api', 'csv', 'both')),
                maxUpdatesPerRun INTEGER NOT NULL DEFAULT 1 CHECK(maxUpdatesPerRun > 0),
                maxPriceChangePercent REAL NOT NULL DEFAULT 20 CHECK(maxPriceChangePercent >= 0),
                allowZeroQuantity INTEGER NOT NULL DEFAULT 0 CHECK(allowZeroQuantity IN (0, 1)),
                created INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
                updated INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
                FOREIGN KEY(shopId) REFERENCES shops(id),
                FOREIGN KEY(ebayAccountId) REFERENCES ebayAccounts(id)
            );

            CREATE INDEX IF NOT EXISTS idx_shopEbayAccounts_account
                ON shopEbayAccounts(ebayAccountId);

            CREATE TABLE IF NOT EXISTS ebayOAuthStates (
                stateHash TEXT PRIMARY KEY,
                shopId INTEGER NOT NULL,
                expiresAt INTEGER NOT NULL,
                usedAt INTEGER,
                created INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
                FOREIGN KEY(shopId) REFERENCES shops(id)
            );

            CREATE TABLE IF NOT EXISTS ebayConnectGrants (
                grantHash TEXT PRIMARY KEY,
                shopId INTEGER NOT NULL,
                expiresAt INTEGER NOT NULL,
                usedAt INTEGER,
                created INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
                FOREIGN KEY(shopId) REFERENCES shops(id)
            );

            CREATE TABLE IF NOT EXISTS ebaySyncRuns (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                shopId INTEGER NOT NULL,
                ebayAccountId INTEGER,
                mode TEXT NOT NULL,
                origin TEXT NOT NULL DEFAULT 'automatic_sync',
                status TEXT NOT NULL,
                requestedCount INTEGER NOT NULL DEFAULT 0,
                updatedCount INTEGER NOT NULL DEFAULT 0,
                failedCount INTEGER NOT NULL DEFAULT 0,
                errorSummary TEXT,
                startedAt INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
                finishedAt INTEGER,
                FOREIGN KEY(shopId) REFERENCES shops(id),
                FOREIGN KEY(ebayAccountId) REFERENCES ebayAccounts(id)
            );

            CREATE TABLE IF NOT EXISTS ebayShopEnrollmentDiscovery (
                shopId INTEGER PRIMARY KEY,
                status TEXT NOT NULL DEFAULT 'pending'
                    CHECK(status IN ('pending', 'running', 'success', 'failed')),
                attemptCount INTEGER NOT NULL DEFAULT 0,
                nextAttemptAt INTEGER,
                lastStartedAt INTEGER,
                lastCompletedAt INTEGER,
                marketplacesJson TEXT,
                listingAuditJson TEXT,
                lastError TEXT,
                created INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
                updated INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
                FOREIGN KEY(shopId) REFERENCES shops(id)
            );

            CREATE INDEX IF NOT EXISTS idx_ebayShopEnrollmentDiscovery_due
                ON ebayShopEnrollmentDiscovery(status, nextAttemptAt);
            """)
        sync_columns = {
            str(row[1]) for row in conn.execute("PRAGMA table_info(ebaySyncRuns)")
        }
        if "origin" not in sync_columns:
            conn.execute(
                "ALTER TABLE ebaySyncRuns ADD COLUMN origin TEXT NOT NULL "
                "DEFAULT 'automatic_sync'"
            )


def schedule_shop_enrollment_discovery(
    shop_id: int,
    *,
    now: int | None = None,
    database: str | None = None,
) -> EbayEnrollmentDiscoveryState:
    """Schedule one read-only marketplace/listing discovery after OAuth consent."""

    database = _database_path(database)
    initialize_ebay_account_tables(database)
    current_time = int(time.time()) if now is None else int(now)
    with connect_database(database) as conn:
        conn.execute(
            """
            INSERT INTO ebayShopEnrollmentDiscovery (
                shopId, status, attemptCount, nextAttemptAt, lastError
            ) VALUES (?, 'pending', 0, ?, NULL)
            ON CONFLICT(shopId) DO UPDATE SET
                status='pending', attemptCount=0, nextAttemptAt=excluded.nextAttemptAt,
                lastError=NULL, updated=strftime('%s', 'now')
            """,
            (shop_id, current_time),
        )
    return get_shop_enrollment_discovery(shop_id, database=database)


def claim_due_shop_enrollment_discoveries(
    *,
    now: int | None = None,
    limit: int = 2,
    database: str | None = None,
) -> list[int]:
    """Claim a small number of due enrollment discoveries for one dispatcher run."""

    if limit < 1:
        raise ValueError("enrollment discovery limit must be greater than zero")
    database = _database_path(database)
    initialize_ebay_account_tables(database)
    current_time = int(time.time()) if now is None else int(now)
    with connect_database(database) as conn:
        conn.execute("BEGIN IMMEDIATE")
        rows = conn.execute(
            """
            SELECT discovery.shopId
            FROM ebayShopEnrollmentDiscovery discovery
            JOIN shopEbayAccounts shopAccount ON shopAccount.shopId = discovery.shopId
            JOIN ebayAccounts account ON account.id = shopAccount.ebayAccountId
            WHERE discovery.status IN ('pending', 'failed')
              AND discovery.attemptCount < ?
              AND COALESCE(discovery.nextAttemptAt, 0) <= ?
              AND account.status = 'connected'
            ORDER BY discovery.nextAttemptAt, discovery.shopId
            LIMIT ?
            """,
            (ENROLLMENT_DISCOVERY_MAX_ATTEMPTS, current_time, limit),
        ).fetchall()
        shop_ids = [int(row[0]) for row in rows]
        if shop_ids:
            placeholders = ",".join("?" for _ in shop_ids)
            conn.execute(
                f"""
                UPDATE ebayShopEnrollmentDiscovery
                SET status='running', attemptCount=attemptCount + 1,
                    lastStartedAt=?, nextAttemptAt=NULL, lastError=NULL,
                    updated=strftime('%s', 'now')
                WHERE shopId IN ({placeholders})
                """,
                (current_time, *shop_ids),
            )
    return shop_ids


def finish_shop_enrollment_discovery(
    shop_id: int,
    *,
    success: bool,
    marketplaces=(),
    listing_audit: dict | None = None,
    error: str | None = None,
    now: int | None = None,
    database: str | None = None,
) -> EbayEnrollmentDiscoveryState:
    database = _database_path(database)
    initialize_ebay_account_tables(database)
    current_time = int(time.time()) if now is None else int(now)
    with connect_database(database) as conn:
        row = conn.execute(
            "SELECT attemptCount FROM ebayShopEnrollmentDiscovery WHERE shopId = ?",
            (shop_id,),
        ).fetchone()
        if row is None:
            raise EbayConfigurationError(
                f"Enrollment discovery is not scheduled for shop {shop_id}"
            )
        attempts = int(row[0])
        next_attempt = (
            None if success or attempts >= ENROLLMENT_DISCOVERY_MAX_ATTEMPTS
            else current_time + ENROLLMENT_DISCOVERY_RETRY_SECONDS
        )
        conn.execute(
            """
            UPDATE ebayShopEnrollmentDiscovery
            SET status=?, nextAttemptAt=?, lastCompletedAt=?, marketplacesJson=?,
                listingAuditJson=?, lastError=?, updated=strftime('%s', 'now')
            WHERE shopId=?
            """,
            (
                "success" if success else "failed",
                next_attempt,
                current_time,
                json.dumps(list(marketplaces), ensure_ascii=False) if success else None,
                json.dumps(listing_audit, ensure_ascii=False) if success else None,
                None if success else (error or "enrollment discovery failed")[:1000],
                shop_id,
            ),
        )
    return get_shop_enrollment_discovery(shop_id, database=database)


def get_shop_enrollment_discovery(
    shop_id: int,
    *,
    database: str | None = None,
) -> EbayEnrollmentDiscoveryState:
    database = _database_path(database)
    initialize_ebay_account_tables(database)
    with connect_database(database) as conn:
        row = conn.execute(
            """
            SELECT shopId, status, attemptCount, nextAttemptAt, lastStartedAt,
                   lastCompletedAt, marketplacesJson, listingAuditJson, lastError
            FROM ebayShopEnrollmentDiscovery WHERE shopId = ?
            """,
            (shop_id,),
        ).fetchone()
    if row is None:
        return EbayEnrollmentDiscoveryState(shop_id)
    marketplaces = json.loads(row[6]) if row[6] else []
    listing_audit = json.loads(row[7]) if row[7] else None
    return EbayEnrollmentDiscoveryState(
        shop_id=int(row[0]),
        status=str(row[1]),
        attempt_count=int(row[2]),
        next_attempt_at=int(row[3]) if row[3] is not None else None,
        last_started_at=int(row[4]) if row[4] is not None else None,
        last_completed_at=int(row[5]) if row[5] is not None else None,
        marketplaces=tuple(value for value in marketplaces if isinstance(value, dict)),
        listing_audit=listing_audit if isinstance(listing_audit, dict) else None,
        last_error=str(row[8]) if row[8] is not None else None,
    )


def _cipher() -> Fernet:
    raw_key = os.getenv("EBAY_TOKEN_ENCRYPTION_KEY", "").strip().encode("ascii")
    if not raw_key:
        raise EbayConfigurationError("EBAY_TOKEN_ENCRYPTION_KEY is not configured")
    try:
        return Fernet(raw_key)
    except (ValueError, binascii.Error) as exc:
        raise EbayConfigurationError("EBAY_TOKEN_ENCRYPTION_KEY must be a valid Fernet key") from exc


def encrypt_secret(value: str) -> str:
    if not value:
        raise EbayConfigurationError("Cannot encrypt an empty eBay secret")
    return _cipher().encrypt(value.encode("utf-8")).decode("ascii")


def decrypt_secret(value: str) -> str:
    try:
        return _cipher().decrypt(value.encode("ascii")).decode("utf-8")
    except InvalidToken as exc:
        raise EbayConfigurationError("Unable to decrypt eBay token with the configured key") from exc


def validate_encryption_configuration() -> None:
    _cipher()


def hash_identifier(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def create_oauth_state(shop_id: int, raw_state: str, expires_at: int, database: str | None = None) -> None:
    database = _database_path(database)
    initialize_ebay_account_tables(database)
    now = int(time.time())
    with connect_database(database) as conn:
        conn.execute("DELETE FROM ebayOAuthStates WHERE expiresAt < ? OR usedAt IS NOT NULL", (now,))
        conn.execute(
            "INSERT INTO ebayOAuthStates (stateHash, shopId, expiresAt) VALUES (?, ?, ?)",
            (hash_identifier(raw_state), shop_id, expires_at),
        )


def create_connect_grant(shop_id: int, raw_grant: str, expires_at: int, database: str | None = None) -> None:
    database = _database_path(database)
    initialize_ebay_account_tables(database)
    now = int(time.time())
    with connect_database(database) as conn:
        conn.execute("DELETE FROM ebayConnectGrants WHERE expiresAt < ? OR usedAt IS NOT NULL", (now,))
        conn.execute(
            "INSERT INTO ebayConnectGrants (grantHash, shopId, expiresAt) VALUES (?, ?, ?)",
            (hash_identifier(raw_grant), shop_id, expires_at),
        )


def consume_connect_grant(raw_grant: str, database: str | None = None) -> int | None:
    database = _database_path(database)
    initialize_ebay_account_tables(database)
    now = int(time.time())
    grant_hash = hash_identifier(raw_grant)
    with connect_database(database) as conn:
        cursor = conn.execute(
            """
            UPDATE ebayConnectGrants
            SET usedAt = ?
            WHERE grantHash = ? AND usedAt IS NULL AND expiresAt >= ?
            """,
            (now, grant_hash, now),
        )
        if cursor.rowcount != 1:
            return None
        row = conn.execute("SELECT shopId FROM ebayConnectGrants WHERE grantHash = ?", (grant_hash,)).fetchone()
        return int(row[0]) if row else None


def consume_oauth_state(raw_state: str, database: str | None = None) -> int | None:
    database = _database_path(database)
    initialize_ebay_account_tables(database)
    now = int(time.time())
    with connect_database(database) as conn:
        cursor = conn.execute(
            """
            UPDATE ebayOAuthStates
            SET usedAt = ?
            WHERE stateHash = ? AND usedAt IS NULL AND expiresAt >= ?
            """,
            (now, hash_identifier(raw_state), now),
        )
        if cursor.rowcount != 1:
            return None
        row = conn.execute(
            "SELECT shopId FROM ebayOAuthStates WHERE stateHash = ?",
            (hash_identifier(raw_state),),
        ).fetchone()
        return int(row[0]) if row else None


def save_oauth_connection(
    shop_id: int,
    environment: str,
    site_id: int,
    marketplace_id: str,
    user_id: str,
    eias_token: str | None,
    token_payload: dict,
    scopes: tuple[str, ...],
    database: str | None = None,
) -> int:
    database = _database_path(database)
    initialize_ebay_account_tables(database)
    access_token = str(token_payload["access_token"])
    refresh_token = str(token_payload["refresh_token"])
    now = int(time.time())
    stable_identity = eias_token or user_id
    identity_hash = hash_identifier(stable_identity)
    encrypted_user_id = encrypt_secret(user_id)
    encrypted_access_token = encrypt_secret(access_token)
    encrypted_refresh_token = encrypt_secret(refresh_token)
    access_expires_at = now + int(token_payload.get("expires_in", 0))
    refresh_expires_in = token_payload.get("refresh_token_expires_in")
    refresh_expires_at = now + int(refresh_expires_in) if refresh_expires_in is not None else None
    scope_text = " ".join(scopes)

    with connect_database(database) as conn:
        existing = conn.execute(
            "SELECT id FROM ebayAccounts WHERE environment = ? AND identityHash = ?",
            (environment, identity_hash),
        ).fetchone()
        if existing:
            account_id = int(existing[0])
            conn.execute(
                """
                UPDATE ebayAccounts
                SET eiasTokenHash = ?, userIdEncrypted = ?, refreshTokenEncrypted = ?,
                    refreshTokenExpiresAt = ?, accessTokenEncrypted = ?, accessTokenExpiresAt = ?,
                    scopes = ?, status = 'connected', lastRefreshAt = ?, lastError = NULL, updated = ?
                WHERE id = ?
                """,
                (
                    hash_identifier(eias_token) if eias_token else None,
                    encrypted_user_id,
                    encrypted_refresh_token,
                    refresh_expires_at,
                    encrypted_access_token,
                    access_expires_at,
                    scope_text,
                    now,
                    now,
                    account_id,
                ),
            )
        else:
            cursor = conn.execute(
                """
                INSERT INTO ebayAccounts (
                    environment, identityHash, eiasTokenHash, userIdEncrypted,
                    refreshTokenEncrypted, refreshTokenExpiresAt,
                    accessTokenEncrypted, accessTokenExpiresAt, scopes, lastRefreshAt
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    environment,
                    identity_hash,
                    hash_identifier(eias_token) if eias_token else None,
                    encrypted_user_id,
                    encrypted_refresh_token,
                    refresh_expires_at,
                    encrypted_access_token,
                    access_expires_at,
                    scope_text,
                    now,
                ),
            )
            if cursor.lastrowid is None:
                raise EbayApiError("Unable to persist the eBay account")
            account_id = cursor.lastrowid

        conn.execute(
            """
            INSERT INTO shopEbayAccounts (
                shopId, ebayAccountId, marketplaceId, siteId, enabled, updateMode
            )
            VALUES (?, ?, ?, ?, 0, 'dry_run')
            ON CONFLICT(shopId) DO UPDATE SET
                ebayAccountId = excluded.ebayAccountId,
                marketplaceId = excluded.marketplaceId,
                siteId = excluded.siteId,
                enabled = 0,
                updateMode = 'dry_run',
                updated = strftime('%s', 'now')
            """,
            (shop_id, account_id, marketplace_id, site_id),
        )
    return account_id


def get_shop_connection(shop_id: int, database: str | None = None) -> EbayAccountConnection | None:
    database = _database_path(database)
    initialize_ebay_account_tables(database)
    with connect_database(database) as conn:
        row = conn.execute(
            """
            SELECT ea.id, sea.shopId, ea.environment, ea.accessTokenEncrypted,
                   ea.accessTokenExpiresAt, ea.refreshTokenEncrypted, ea.refreshTokenExpiresAt,
                   ea.scopes, sea.enabled, sea.updateMode, sea.maxUpdatesPerRun,
                   sea.maxPriceChangePercent, sea.allowZeroQuantity
            FROM shopEbayAccounts sea
            JOIN ebayAccounts ea ON ea.id = sea.ebayAccountId
            WHERE sea.shopId = ? AND ea.status = 'connected'
            """,
            (shop_id,),
        ).fetchone()
    if not row:
        return None
    values = list(row)
    values[8] = bool(values[8])
    values[12] = bool(values[12])
    return EbayAccountConnection(*values)


def get_connected_shop_marketplace(shop_id: int, database: str | None = None) -> str | None:
    """Return the marketplace recorded by the shop OAuth enrollment."""

    database = _database_path(database)
    initialize_ebay_account_tables(database)
    with connect_database(database) as conn:
        row = conn.execute(
            """
            SELECT sea.marketplaceId
            FROM shopEbayAccounts sea
            JOIN ebayAccounts ea ON ea.id = sea.ebayAccountId
            WHERE sea.shopId = ? AND ea.status = 'connected'
            """,
            (shop_id,),
        ).fetchone()
    return str(row[0]) if row and row[0] else None


def is_shop_api_enabled(shop_id: int, database: str | None = None) -> bool:
    connection = get_shop_connection(shop_id, database)
    return bool(connection and connection.enabled and connection.update_mode in {"api", "both"})


def configure_shop_api(
    shop_id: int,
    enabled: bool,
    update_mode: str,
    max_updates_per_run: int,
    allow_zero_quantity: bool,
    database: str | None = None,
) -> None:
    if update_mode not in {"api", "dry_run", "csv", "both"}:
        raise EbayConfigurationError(f"Unsupported eBay update mode: {update_mode}")
    if max_updates_per_run < 1:
        raise EbayConfigurationError("max_updates_per_run must be greater than zero")
    database = _database_path(database)
    initialize_ebay_account_tables(database)
    with connect_database(database) as conn:
        cursor = conn.execute(
            """
            UPDATE shopEbayAccounts
            SET enabled = ?, updateMode = ?, maxUpdatesPerRun = ?, allowZeroQuantity = ?,
                updated = strftime('%s', 'now')
            WHERE shopId = ?
            """,
            (int(enabled), update_mode, max_updates_per_run, int(allow_zero_quantity), shop_id),
        )
        if cursor.rowcount != 1:
            raise EbayConfigurationError(f"No connected eBay account for shop {shop_id}")


def start_sync_run(
    shop_id: int,
    account_id: int,
    mode: str,
    requested_count: int,
    database: str | None = None,
    *,
    origin: str = "automatic_sync",
) -> int:
    database = _database_path(database)
    initialize_ebay_account_tables(database)
    with connect_database(database) as conn:
        cursor = conn.execute(
            """
            INSERT INTO ebaySyncRuns (
                shopId, ebayAccountId, mode, origin, status, requestedCount
            ) VALUES (?, ?, ?, ?, 'running', ?)
            """,
            (shop_id, account_id, mode, str(origin), requested_count),
        )
        if cursor.lastrowid is None:
            raise EbayApiError("Unable to start the eBay synchronization audit")
        return cursor.lastrowid


def finish_sync_run(
    run_id: int,
    status: str,
    updated_count: int,
    failed_count: int,
    error_summary: str | None = None,
    database: str | None = None,
) -> None:
    database = _database_path(database)
    with connect_database(database) as conn:
        conn.execute(
            """
            UPDATE ebaySyncRuns
            SET status = ?, updatedCount = ?, failedCount = ?, errorSummary = ?,
                finishedAt = strftime('%s', 'now')
            WHERE id = ?
            """,
            (status, updated_count, failed_count, error_summary, run_id),
        )


def get_valid_access_token(shop_id: int, force_refresh: bool = False, session=None, database: str | None = None) -> str:
    database = _database_path(database)
    connection = get_shop_connection(shop_id, database)
    if not connection:
        raise EbayConfigurationError(f"No connected eBay account for shop {shop_id}")
    now = int(time.time())
    if (
        not force_refresh
        and connection.access_token_encrypted
        and connection.access_token_expires_at
        and connection.access_token_expires_at > now + TOKEN_REFRESH_MARGIN_SECONDS
    ):
        return decrypt_secret(connection.access_token_encrypted)
    if connection.refresh_token_expires_at and connection.refresh_token_expires_at <= now:
        _mark_reconnect_required(connection.account_id, "refresh token expired", database)
        raise EbayConfigurationError(f"eBay authorization expired for shop {shop_id}; reconnect the account")

    config = load_ebay_oauth_config()
    http = session or requests.Session()
    credentials = base64.b64encode(f"{config.client_id}:{config.client_secret}".encode("utf-8")).decode("ascii")
    data = {
        "grant_type": "refresh_token",
        "refresh_token": decrypt_secret(connection.refresh_token_encrypted),
    }
    if connection.scopes:
        data["scope"] = connection.scopes
    try:
        response = http.post(
            config.token_url,
            headers={"Authorization": f"Basic {credentials}", "Content-Type": "application/x-www-form-urlencoded"},
            data=data,
            timeout=config.timeout,
        )
        response.raise_for_status()
        payload = response.json()
        access_token = str(payload["access_token"])
        expires_at = now + int(payload["expires_in"])
    except (requests.RequestException, KeyError, TypeError, ValueError) as exc:
        response = getattr(exc, "response", None)
        oauth_error = None
        if response is not None:
            try:
                oauth_error = response.json().get("error")
            except (AttributeError, TypeError, ValueError):
                oauth_error = None
        _record_account_error(
            connection.account_id,
            "access token refresh failed",
            database,
            reconnect_required=oauth_error in {"invalid_grant", "invalid_token"},
        )
        raise EbayApiError(f"Unable to refresh eBay access token for shop {shop_id}") from exc

    with connect_database(database) as conn:
        conn.execute(
            """
            UPDATE ebayAccounts
            SET accessTokenEncrypted = ?, accessTokenExpiresAt = ?, lastRefreshAt = ?,
                lastError = NULL, status = 'connected', updated = ?
            WHERE id = ?
            """,
            (encrypt_secret(access_token), expires_at, now, now, connection.account_id),
        )
    return access_token


def _mark_reconnect_required(account_id: int, error: str, database: str) -> None:
    _record_account_error(account_id, error, database, reconnect_required=True)


def _record_account_error(account_id: int, error: str, database: str, reconnect_required: bool = False) -> None:
    with connect_database(database) as conn:
        conn.execute(
            """
            UPDATE ebayAccounts
            SET status = CASE WHEN ? THEN 'reconnect_required' ELSE status END,
                lastError = ?, updated = strftime('%s', 'now')
            WHERE id = ?
            """,
            (int(reconnect_required), error, account_id),
        )


def delete_account_for_notification(eias_token: str | None, database: str | None = None) -> int:
    database = _database_path(database)
    if not eias_token:
        return 0
    initialize_ebay_account_tables(database)
    with connect_database(database) as conn:
        account_rows = conn.execute(
            "SELECT id FROM ebayAccounts WHERE eiasTokenHash = ?",
            (hash_identifier(eias_token),),
        ).fetchall()
        account_ids = [int(row[0]) for row in account_rows]
        for account_id in account_ids:
            conn.execute("DELETE FROM shopEbayAccounts WHERE ebayAccountId = ?", (account_id,))
            conn.execute("UPDATE ebaySyncRuns SET ebayAccountId = NULL WHERE ebayAccountId = ?", (account_id,))
            conn.execute("DELETE FROM ebayAccounts WHERE id = ?", (account_id,))
        return len(account_ids)
