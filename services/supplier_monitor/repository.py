from __future__ import annotations

import hashlib
import json
import secrets
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from projects.seller_workspace.core.database import DATABASE, connect_database


CONTRACT_VERSION = "1.0"
MAX_BROWSER_QUEUE = 5
BROWSER_DUE_SECONDS = 2 * 60 * 60
SUPPORTED_AMAZON_COUNTRIES = frozenset({"GB"})
DEFAULT_LEASE_SECONDS = 30 * 60
HISTORY_PRUNE_INTERVAL_SECONDS = 6 * 60 * 60
SUCCESS_HISTORY_RETENTION_SECONDS = 14 * 24 * 60 * 60
FAILED_HISTORY_RETENTION_SECONDS = 90 * 24 * 60 * 60
RESULT_STATES = frozenset(
    {
        "CONFIRMED_AVAILABLE",
        "CONFIRMED_UNAVAILABLE",
        "UNCONFIRMED",
        "AUTH_REQUIRED",
        "CAPTCHA_REQUIRED",
        "NOT_FOUND_CONFIRMED",
    }
)
CONFIRMED_STATES = frozenset({"CONFIRMED_AVAILABLE", "CONFIRMED_UNAVAILABLE"})
CLIENT_EVENT_TYPES = frozenset(
    {
        "tab_closed",
        "tab_open_failed",
        "page_error",
        "observation_submit_failed",
        "heartbeat_failed",
        "retry_scheduled",
        "retry_exhausted",
    }
)
TRANSIENT_TRANSPORT_EVENT_TYPES = frozenset(
    {"observation_submit_failed", "heartbeat_failed"}
)


SCHEMA = """
CREATE TABLE IF NOT EXISTS supplierMonitorJobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    productId INTEGER NOT NULL,
    shopId INTEGER NOT NULL,
    provider TEXT NOT NULL CHECK(provider IN ('amazon', 'vevor', 'aosom', 'tbtrade')),
    targetCountry TEXT NOT NULL CHECK(targetCountry IN ('GB', 'FR', 'DE', 'US')),
    sourceUrl TEXT NOT NULL,
    sourceUpdatedAt INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued'
        CHECK(status IN ('queued', 'leased', 'received', 'succeeded',
                         'needs_action', 'failed')),
    attemptCount INTEGER NOT NULL DEFAULT 0,
    workerId TEXT,
    correlationId TEXT,
    ticketHash TEXT,
    leaseExpiresAt INTEGER,
    retryAt INTEGER,
    lastErrorCode TEXT,
    lastErrorMessage TEXT,
    created INTEGER NOT NULL,
    updated INTEGER NOT NULL,
    completedAt INTEGER,
    FOREIGN KEY(productId) REFERENCES products(id),
    FOREIGN KEY(shopId) REFERENCES shops(id)
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_supplierMonitorJobs_active_product
    ON supplierMonitorJobs(productId)
    WHERE status IN ('queued', 'leased', 'received');
CREATE UNIQUE INDEX IF NOT EXISTS idx_supplierMonitorJobs_active_product_v2
    ON supplierMonitorJobs(productId)
    WHERE status IN ('queued', 'leased', 'received', 'needs_action');
CREATE INDEX IF NOT EXISTS idx_supplierMonitorJobs_claim
    ON supplierMonitorJobs(status, provider, sourceUpdatedAt, leaseExpiresAt, id);
CREATE INDEX IF NOT EXISTS idx_supplierMonitorJobs_retention
    ON supplierMonitorJobs(status, completedAt, id);

CREATE TABLE IF NOT EXISTS supplierMonitorObservations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    jobId INTEGER NOT NULL,
    productId INTEGER NOT NULL,
    idempotencyKey TEXT NOT NULL UNIQUE,
    contractVersion TEXT NOT NULL,
    provider TEXT NOT NULL,
    resultState TEXT NOT NULL,
    price REAL,
    itemPrice REAL,
    shippingPrice REAL,
    currency TEXT,
    quantity INTEGER,
    deliveryCountry TEXT,
    title TEXT,
    observedAt INTEGER NOT NULL,
    receivedAt INTEGER NOT NULL,
    evidenceJson TEXT NOT NULL DEFAULT '{}',
    applyStatus TEXT NOT NULL DEFAULT 'pending'
        CHECK(applyStatus IN ('pending', 'applied', 'ignored', 'failed')),
    appliedAt INTEGER,
    applyError TEXT,
    FOREIGN KEY(jobId) REFERENCES supplierMonitorJobs(id),
    FOREIGN KEY(productId) REFERENCES products(id)
);
CREATE INDEX IF NOT EXISTS idx_supplierMonitorObservations_apply
    ON supplierMonitorObservations(applyStatus, receivedAt, id);
CREATE INDEX IF NOT EXISTS idx_supplierMonitorObservations_job
    ON supplierMonitorObservations(jobId);

CREATE TABLE IF NOT EXISTS supplierMonitorEvents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    jobId INTEGER NOT NULL,
    productId INTEGER NOT NULL,
    eventType TEXT NOT NULL,
    outcome TEXT NOT NULL,
    errorCode TEXT,
    message TEXT,
    sourceKey TEXT NOT NULL UNIQUE,
    created INTEGER NOT NULL,
    FOREIGN KEY(jobId) REFERENCES supplierMonitorJobs(id),
    FOREIGN KEY(productId) REFERENCES products(id)
);
CREATE INDEX IF NOT EXISTS idx_supplierMonitorEvents_job_created
    ON supplierMonitorEvents(jobId, created DESC, id DESC);

CREATE TABLE IF NOT EXISTS supplierMonitorMaintenance (
    id INTEGER PRIMARY KEY CHECK(id=1),
    lastPrunedAt INTEGER NOT NULL
);
"""


@dataclass(frozen=True)
class ClaimedMonitorJob:
    id: int
    product_id: int
    shop_id: int
    provider: str
    target_country: str
    source_url: str
    source_updated_at: int
    attempt_count: int
    correlation_id: str
    lease_expires_at: int
    ticket: str

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "productId": self.product_id,
            "shopId": self.shop_id,
            "provider": self.provider,
            "targetCountry": self.target_country,
            "sourceUrl": self.source_url,
            "lastVerifiedAt": self.source_updated_at,
            "attemptCount": self.attempt_count,
            "correlationId": self.correlation_id,
            "leaseExpiresAt": self.lease_expires_at,
            "ticket": self.ticket,
            "contractVersion": CONTRACT_VERSION,
        }


def initialize_schema(database: str | Path = DATABASE) -> None:
    with connect_database(database) as conn:
        conn.executescript(SCHEMA)
        job_table_sql = str(
            conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name='supplierMonitorJobs'"
            ).fetchone()[0]
        ).lower()
        if "'aosom'" not in job_table_sql or "'tbtrade'" not in job_table_sql:
            _migrate_supplier_job_providers(conn)
        columns = {
            str(row[1]) for row in conn.execute("PRAGMA table_info(supplierMonitorJobs)")
        }
        if "retryAt" not in columns:
            conn.execute("ALTER TABLE supplierMonitorJobs ADD COLUMN retryAt INTEGER")
        if "targetCountry" not in columns:
            conn.execute("ALTER TABLE supplierMonitorJobs ADD COLUMN targetCountry TEXT")
            conn.execute(
                """
                UPDATE supplierMonitorJobs
                SET targetCountry=CASE
                    WHEN LOWER(sourceUrl) LIKE '%.co.uk/%' THEN 'GB'
                    WHEN LOWER(sourceUrl) LIKE '%.fr/%' THEN 'FR'
                    WHEN LOWER(sourceUrl) LIKE '%.de/%' THEN 'DE'
                    WHEN LOWER(sourceUrl) LIKE '%.com/%' THEN 'US'
                    ELSE NULL END
                """
            )
        observation_columns = {
            str(row[1]) for row in conn.execute("PRAGMA table_info(supplierMonitorObservations)")
        }
        column_types = {
            "itemPrice": "REAL",
            "shippingPrice": "REAL",
            "deliveryCountry": "TEXT",
        }
        for name, column_type in column_types.items():
            if name not in observation_columns:
                conn.execute(
                    f"ALTER TABLE supplierMonitorObservations ADD COLUMN {name} {column_type}"
                )


def _migrate_supplier_job_providers(conn) -> None:
    conn.executescript(
        """
        DROP TABLE IF EXISTS supplierMonitorJobs_new;
        CREATE TABLE supplierMonitorJobs_new (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            productId INTEGER NOT NULL,
            shopId INTEGER NOT NULL,
            provider TEXT NOT NULL CHECK(provider IN ('amazon', 'vevor', 'aosom', 'tbtrade')),
            targetCountry TEXT NOT NULL CHECK(targetCountry IN ('GB', 'FR', 'DE', 'US')),
            sourceUrl TEXT NOT NULL,
            sourceUpdatedAt INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'queued'
                CHECK(status IN ('queued', 'leased', 'received', 'succeeded',
                                 'needs_action', 'failed')),
            attemptCount INTEGER NOT NULL DEFAULT 0,
            workerId TEXT,
            correlationId TEXT,
            ticketHash TEXT,
            leaseExpiresAt INTEGER,
            retryAt INTEGER,
            lastErrorCode TEXT,
            lastErrorMessage TEXT,
            created INTEGER NOT NULL,
            updated INTEGER NOT NULL,
            completedAt INTEGER,
            FOREIGN KEY(productId) REFERENCES products(id),
            FOREIGN KEY(shopId) REFERENCES shops(id)
        );
        INSERT INTO supplierMonitorJobs_new (
            id,productId,shopId,provider,targetCountry,sourceUrl,sourceUpdatedAt,
            status,attemptCount,workerId,correlationId,ticketHash,leaseExpiresAt,
            retryAt,lastErrorCode,lastErrorMessage,created,updated,completedAt
        ) SELECT
            id,productId,shopId,provider,targetCountry,sourceUrl,sourceUpdatedAt,
            status,attemptCount,workerId,correlationId,ticketHash,leaseExpiresAt,
            retryAt,lastErrorCode,lastErrorMessage,created,updated,completedAt
        FROM supplierMonitorJobs;
        DROP TABLE supplierMonitorJobs;
        ALTER TABLE supplierMonitorJobs_new RENAME TO supplierMonitorJobs;
        CREATE UNIQUE INDEX idx_supplierMonitorJobs_active_product
            ON supplierMonitorJobs(productId)
            WHERE status IN ('queued', 'leased', 'received');
        CREATE UNIQUE INDEX idx_supplierMonitorJobs_active_product_v2
            ON supplierMonitorJobs(productId)
            WHERE status IN ('queued', 'leased', 'received', 'needs_action');
        CREATE INDEX idx_supplierMonitorJobs_claim
            ON supplierMonitorJobs(status, provider, sourceUpdatedAt, leaseExpiresAt, id);
        CREATE INDEX idx_supplierMonitorJobs_retention
            ON supplierMonitorJobs(status, completedAt, id);
        """
    )


def provider_for_url(url: object) -> str | None:
    host = (urlparse(str(url or "")).hostname or "").casefold()
    # Amazon monitoring deliberately starts with the UK storefront only. A
    # broad amazon.* match could apply a price captured in another catalogue.
    if host == "amazon.co.uk" or host.endswith(".amazon.co.uk"):
        return "amazon"
    if any(host == domain or host.endswith(f".{domain}") for domain in (
        "vevor.de", "vevor.fr", "vevor.com", "vevor.co.uk"
    )):
        return "vevor"
    if host == "aosom.co.uk" or host.endswith(".aosom.co.uk"):
        return "aosom"
    if host == "tbtrade.co.uk" or host.endswith(".tbtrade.co.uk"):
        return "tbtrade"
    return None


def target_country_for_url(url: object) -> str | None:
    host = (urlparse(str(url or "")).hostname or "").casefold()
    if host == "amazon.co.uk" or host.endswith(".amazon.co.uk"):
        return "GB"
    if host.endswith(".co.uk"):
        return "GB"
    if host.endswith(".fr"):
        return "FR"
    if host.endswith(".de"):
        return "DE"
    if host.endswith(".com"):
        return "US"
    return None


def _current_catalog_scope_sql(conn, *, listing_alias: str = "listing", product_alias: str = "product") -> str:
    """Restrict API shops to listings that still exist in their live eBay catalogue.

    Legacy/manual shops have no discovery rows and continue to use ``listings`` as
    their source of truth.  Once a shop has been discovered, historical mapping
    rows must not keep feeding the browser-monitor queue.
    """

    has_discovery_table = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='ebayDiscoveredListings'"
    ).fetchone()
    if not has_discovery_table:
        return ""
    return f"""
      AND (
            NOT EXISTS (
                SELECT 1
                FROM ebayDiscoveredListings catalogPresence
                WHERE catalogPresence.shopId={listing_alias}.shopId
            )
         OR EXISTS (
                SELECT 1
                FROM ebayDiscoveredListings currentListing
                WHERE currentListing.shopId={listing_alias}.shopId
                  AND currentListing.productId={product_alias}.id
                  AND currentListing.remoteState='active'
                  AND currentListing.linkStatus='linked'
            )
      )
    """


def enqueue_due_browser_jobs(
    *,
    now: int | None = None,
    due_seconds: int = BROWSER_DUE_SECONDS,
    database: str | Path = DATABASE,
) -> int:
    if due_seconds < 60 * 60:
        raise ValueError("browser due age must be at least one hour")
    current = int(time.time()) if now is None else int(now)
    cutoff = current - int(due_seconds)
    initialize_schema(database)
    with connect_database(database) as conn:
        conn.execute("BEGIN IMMEDIATE")
        _prune_supplier_monitor_history(conn, current)
        catalog_scope_sql = _current_catalog_scope_sql(conn)
        # A terminal/retryable job can outlive the listing that originally
        # scheduled it. Retire such jobs before leases or retries are recycled.
        conn.execute(
            """
            UPDATE supplierMonitorJobs
            SET status='failed', completedAt=?, updated=?, ticketHash=NULL,
                leaseExpiresAt=NULL, retryAt=NULL,
                lastErrorCode='SOURCE_NO_LONGER_MONITORED',
                lastErrorMessage='No active shop listing monitors this supplier product'
            WHERE status IN ('queued', 'leased', 'received', 'needs_action')
              AND NOT EXISTS (
                  SELECT 1
                  FROM listings listing
                  JOIN shopFeatures shopFeature ON shopFeature.shopId=listing.shopId
                      AND shopFeature.start<=? AND shopFeature.end>=?
                  JOIN features feature ON feature.id=shopFeature.featureId
                      AND feature.functionName='access'
                  WHERE listing.productId=supplierMonitorJobs.productId
              )
            """,
            (current, current, current, current),
        )
        # Retire legacy Amazon jobs that predate the amazon.co.uk-only scope.
        # They must not leak into claim_browser_jobs merely because they were
        # already persisted before the provider whitelist was tightened.
        legacy_amazon_jobs = conn.execute(
            """
            SELECT id, sourceUrl FROM supplierMonitorJobs
            WHERE provider='amazon'
              AND status IN ('queued', 'leased', 'received', 'needs_action')
            """
        ).fetchall()
        for legacy_job_id, legacy_source_url in legacy_amazon_jobs:
            if provider_for_url(legacy_source_url) == "amazon":
                continue
            conn.execute(
                """
                UPDATE supplierMonitorJobs
                SET status='failed', completedAt=?, updated=?,
                    ticketHash=NULL, leaseExpiresAt=NULL, retryAt=NULL,
                    lastErrorCode='UNSUPPORTED_SOURCE_URL',
                    lastErrorMessage='Amazon monitoring is limited to amazon.co.uk'
                WHERE id=?
                """,
                (current, current, int(legacy_job_id)),
            )
        conn.execute(
            """
            UPDATE supplierMonitorJobs
            SET status='queued', workerId=NULL, correlationId=NULL, ticketHash=NULL,
                leaseExpiresAt=NULL, retryAt=NULL, updated=?
            WHERE status='leased'
              AND leaseExpiresAt IS NOT NULL AND leaseExpiresAt<=?
            """,
            (current, current),
        )
        conn.execute(
            """
            UPDATE supplierMonitorJobs
            SET status='queued', workerId=NULL, correlationId=NULL, ticketHash=NULL,
                leaseExpiresAt=NULL, retryAt=NULL, updated=?
            WHERE status='needs_action' AND retryAt IS NOT NULL AND retryAt<=?
            """,
            (current, current),
        )
        rows = conn.execute(
            f"""
            SELECT product.id, product.url, product.updated, MIN(listing.shopId)
            FROM products product
            JOIN listings listing ON listing.productId=product.id
            JOIN shopFeatures shopFeature ON shopFeature.shopId=listing.shopId
                AND shopFeature.start<=? AND shopFeature.end>=?
            JOIN features feature ON feature.id=shopFeature.featureId
                AND feature.functionName='access'
            WHERE product.updated<=?
              {catalog_scope_sql}
              AND (
                    LOWER(product.url) LIKE '%amazon.co.uk/%'
                 OR LOWER(product.url) LIKE '%vevor.%'
                 OR LOWER(product.url) LIKE '%aosom.co.uk/%'
                 OR LOWER(product.url) LIKE '%tbtrade.co.uk/%'
              )
              AND NOT EXISTS (
                  SELECT 1 FROM supplierMonitorJobs activeJob
                  WHERE activeJob.productId=product.id
                    AND activeJob.status IN ('queued', 'leased', 'received', 'needs_action')
              )
            GROUP BY product.id, product.url, product.updated
            ORDER BY CASE
                         WHEN LOWER(product.url) LIKE '%amazon.co.uk/%' THEN 0
                         WHEN LOWER(product.url) LIKE '%vevor.%' THEN 1
                         WHEN LOWER(product.url) LIKE '%aosom.co.uk/%' THEN 2
                         ELSE 3
                     END,
                     product.updated, product.id
            """,
            (current, current, cutoff),
        ).fetchall()
        inserted = 0
        for product_id, source_url, source_updated_at, shop_id in rows:
            provider = provider_for_url(source_url)
            target_country = target_country_for_url(source_url)
            if provider is None or target_country is None:
                continue
            conn.execute(
                """
                INSERT OR IGNORE INTO supplierMonitorJobs (
                    productId, shopId, provider, targetCountry, sourceUrl, sourceUpdatedAt,
                    status, created, updated
                ) VALUES (?, ?, ?, ?, ?, ?, 'queued', ?, ?)
                """,
                (
                    int(product_id),
                    int(shop_id),
                    provider,
                    target_country,
                    str(source_url),
                    int(source_updated_at),
                    current,
                    current,
                ),
            )
            inserted += int(conn.execute("SELECT changes()").fetchone()[0] > 0)
        return inserted


def _prune_supplier_monitor_history(conn, current: int) -> int:
    row = conn.execute(
        "SELECT lastPrunedAt FROM supplierMonitorMaintenance WHERE id=1"
    ).fetchone()
    if row and int(row[0]) > current - HISTORY_PRUNE_INTERVAL_SECONDS:
        return 0
    success_cutoff = current - SUCCESS_HISTORY_RETENTION_SECONDS
    failed_cutoff = current - FAILED_HISTORY_RETENTION_SECONDS
    expired = [
        int(row[0])
        for row in conn.execute(
            """SELECT id FROM supplierMonitorJobs
               WHERE (status='succeeded' AND completedAt<?)
                  OR (status='failed' AND completedAt<?)""",
            (success_cutoff, failed_cutoff),
        ).fetchall()
    ]
    if expired:
        for offset in range(0, len(expired), 500):
            chunk = expired[offset : offset + 500]
            placeholders = ",".join("?" for _ in chunk)
            conn.execute(
                f"DELETE FROM supplierMonitorEvents WHERE jobId IN ({placeholders})",
                chunk,
            )
            conn.execute(
                f"DELETE FROM supplierMonitorObservations WHERE jobId IN ({placeholders})",
                chunk,
            )
            conn.execute(
                f"DELETE FROM supplierMonitorJobs WHERE id IN ({placeholders})",
                chunk,
            )
    conn.execute(
        """INSERT INTO supplierMonitorMaintenance(id,lastPrunedAt) VALUES (1,?)
           ON CONFLICT(id) DO UPDATE SET lastPrunedAt=excluded.lastPrunedAt""",
        (current,),
    )
    return len(expired)


def enqueue_vevor_campaign(
    *,
    now: int | None = None,
    database: str | Path = DATABASE,
) -> int:
    """Queue one browser verification for every VEVOR product of active shops."""

    current = int(time.time()) if now is None else int(now)
    # Reclaim expired leases and enqueue the ordinarily due set first.
    enqueue_due_browser_jobs(now=current, database=database)
    with connect_database(database) as conn:
        conn.execute("BEGIN IMMEDIATE")
        catalog_scope_sql = _current_catalog_scope_sql(conn)
        rows = conn.execute(
            f"""
            SELECT product.id, product.url, product.updated, MIN(listing.shopId)
            FROM products product
            JOIN listings listing ON listing.productId=product.id
            JOIN shopFeatures shopFeature ON shopFeature.shopId=listing.shopId
                AND shopFeature.start<=? AND shopFeature.end>=?
            JOIN features feature ON feature.id=shopFeature.featureId
                AND feature.functionName='access'
            WHERE LOWER(product.url) LIKE '%vevor.%'
              {catalog_scope_sql}
              AND NOT EXISTS (
                  SELECT 1 FROM supplierMonitorJobs activeJob
                  WHERE activeJob.productId=product.id
                    AND activeJob.status IN ('queued', 'leased', 'received', 'needs_action')
              )
            GROUP BY product.id, product.url, product.updated
            ORDER BY product.updated, product.id
            """,
            (current, current),
        ).fetchall()
        inserted = 0
        for product_id, source_url, source_updated_at, shop_id in rows:
            if provider_for_url(source_url) != "vevor":
                continue
            target_country = target_country_for_url(source_url)
            if target_country is None:
                continue
            conn.execute(
                """
                INSERT OR IGNORE INTO supplierMonitorJobs (
                    productId, shopId, provider, targetCountry, sourceUrl, sourceUpdatedAt,
                    status, created, updated
                ) VALUES (?, ?, 'vevor', ?, ?, ?, 'queued', ?, ?)
                """,
                (
                    int(product_id),
                    int(shop_id),
                    target_country,
                    str(source_url),
                    int(source_updated_at),
                    current,
                    current,
                ),
            )
            inserted += int(conn.execute("SELECT changes()").fetchone()[0] > 0)
        return inserted


def claim_browser_jobs(
    worker_id: str,
    *,
    limit: int = MAX_BROWSER_QUEUE,
    provider: str | None = None,
    amazon_country: str = "GB",
    lease_seconds: int = DEFAULT_LEASE_SECONDS,
    now: int | None = None,
    database: str | Path = DATABASE,
) -> list[ClaimedMonitorJob]:
    worker_id = str(worker_id or "").strip()
    if not worker_id or len(worker_id) > 128:
        raise ValueError("workerId must contain between 1 and 128 characters")
    if isinstance(limit, bool) or not 1 <= int(limit) <= MAX_BROWSER_QUEUE:
        raise ValueError(f"limit must be between 1 and {MAX_BROWSER_QUEUE}")
    provider = str(provider or "").strip().lower() or None
    if provider is not None and provider not in {"amazon", "vevor", "aosom", "tbtrade"}:
        raise ValueError("provider must be amazon, vevor, aosom, tbtrade or null")
    amazon_country = str(amazon_country or "").strip().upper()
    if amazon_country not in SUPPORTED_AMAZON_COUNTRIES:
        raise ValueError("amazonCountry must currently be GB")
    current = int(time.time()) if now is None else int(now)
    enqueue_due_browser_jobs(now=current, database=database)
    claimed: list[ClaimedMonitorJob] = []
    with connect_database(database) as conn:
        conn.execute("BEGIN IMMEDIATE")
        provider_clause = "AND provider=?" if provider else ""
        parameters = (
            (amazon_country, provider, int(limit))
            if provider
            else (amazon_country, int(limit))
        )
        rows = conn.execute(
            f"""
            SELECT id, productId, shopId, provider, targetCountry, sourceUrl, sourceUpdatedAt,
                   attemptCount
            FROM supplierMonitorJobs
            WHERE status='queued'
              AND (provider<>'amazon' OR targetCountry=?)
              {provider_clause}
            ORDER BY CASE provider
                         WHEN 'amazon' THEN 0 WHEN 'vevor' THEN 1
                         WHEN 'aosom' THEN 2 ELSE 3
                     END,
                     sourceUpdatedAt, id
            LIMIT ?
            """,
            parameters,
        ).fetchall()
        for row in rows:
            ticket = secrets.token_urlsafe(32)
            correlation_id = uuid.uuid4().hex
            lease_expires_at = current + int(lease_seconds)
            changed = conn.execute(
                """
                UPDATE supplierMonitorJobs
                SET status='leased', attemptCount=attemptCount+1, workerId=?,
                    correlationId=?, ticketHash=?, leaseExpiresAt=?, updated=?
                WHERE id=? AND status='queued'
                """,
                (
                    worker_id,
                    correlation_id,
                    _hash_ticket(ticket),
                    lease_expires_at,
                    current,
                    int(row[0]),
                ),
            ).rowcount
            if not changed:
                continue
            claimed.append(
                ClaimedMonitorJob(
                    id=int(row[0]),
                    product_id=int(row[1]),
                    shop_id=int(row[2]),
                    provider=str(row[3]),
                    target_country=str(row[4]),
                    source_url=str(row[5]),
                    source_updated_at=int(row[6]),
                    attempt_count=int(row[7]) + 1,
                    correlation_id=correlation_id,
                    lease_expires_at=lease_expires_at,
                    ticket=ticket,
                )
            )
    return claimed


def heartbeat_job(
    job_id: int,
    ticket: str,
    *,
    lease_seconds: int = DEFAULT_LEASE_SECONDS,
    now: int | None = None,
    database: str | Path = DATABASE,
) -> int:
    current = int(time.time()) if now is None else int(now)
    expires = current + int(lease_seconds)
    with connect_database(database) as conn:
        row = _leased_job(conn, job_id, ticket, current)
        if row is None:
            raise PermissionError("job ticket is invalid or lease expired")
        conn.execute(
            "UPDATE supplierMonitorJobs SET leaseExpiresAt=?, updated=? WHERE id=?",
            (expires, current, int(job_id)),
        )
    return expires


def release_job(
    job_id: int,
    ticket: str,
    *,
    now: int | None = None,
    database: str | Path = DATABASE,
) -> None:
    current = int(time.time()) if now is None else int(now)
    with connect_database(database) as conn:
        row = _leased_job(conn, job_id, ticket, current)
        if row is None:
            raise PermissionError("job ticket is invalid or lease expired")
        conn.execute(
            """
            UPDATE supplierMonitorJobs
            SET status='queued', workerId=NULL, correlationId=NULL, ticketHash=NULL,
                leaseExpiresAt=NULL, retryAt=NULL, updated=?
            WHERE id=?
            """,
            (current, int(job_id)),
        )


def submit_observation(
    job_id: int,
    ticket: str,
    payload: dict,
    *,
    now: int | None = None,
    database: str | Path = DATABASE,
) -> tuple[dict, bool]:
    current = int(time.time()) if now is None else int(now)
    normalized = validate_observation_payload(payload, now=current)
    initialize_schema(database)
    with connect_database(database) as conn:
        conn.execute("BEGIN IMMEDIATE")
        existing = conn.execute(
            """
            SELECT id, jobId, productId, resultState, applyStatus
            FROM supplierMonitorObservations WHERE idempotencyKey=?
            """,
            (normalized["idempotencyKey"],),
        ).fetchone()
        if existing:
            if int(existing[1]) != int(job_id):
                raise ValueError("idempotencyKey already belongs to another job")
            return _observation_dict(existing), False

        job = _leased_job(conn, job_id, ticket, current)
        if job is None:
            raise PermissionError("job ticket is invalid or lease expired")
        if (
            normalized["resultState"] in CONFIRMED_STATES
            and normalized["deliveryCountry"] != str(job[6])
        ):
            raise ValueError("deliveryCountry does not match the job targetCountry")
        expected_currency = _expected_currency(str(job[3]), str(job[6]))
        if (
            normalized["resultState"] == "CONFIRMED_AVAILABLE"
            and expected_currency
            and normalized["currency"] != expected_currency
        ):
            raise ValueError(
                f"currency must be {expected_currency} for this supplier storefront"
            )
        evidence_json = json.dumps(normalized["evidence"], ensure_ascii=False, separators=(",", ":"))
        apply_status = "pending" if normalized["resultState"] in CONFIRMED_STATES else "ignored"
        cursor = conn.execute(
            """
            INSERT INTO supplierMonitorObservations (
                jobId, productId, idempotencyKey, contractVersion, provider,
                resultState, price, itemPrice, shippingPrice, currency, quantity,
                deliveryCountry, title, observedAt, receivedAt, evidenceJson,
                applyStatus
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                int(job_id),
                int(job[1]),
                normalized["idempotencyKey"],
                CONTRACT_VERSION,
                str(job[3]),
                normalized["resultState"],
                normalized["price"],
                normalized["itemPrice"],
                normalized["shippingPrice"],
                normalized["currency"],
                normalized["quantity"],
                normalized["deliveryCountry"],
                normalized["title"],
                normalized["observedAt"],
                current,
                evidence_json,
                apply_status,
            ),
        )
        terminal_status = "received" if apply_status == "pending" else "needs_action"
        if terminal_status == "received":
            conn.execute(
                """
                UPDATE supplierMonitorJobs
                SET status='received', ticketHash=NULL, leaseExpiresAt=NULL,
                    retryAt=NULL, updated=?, completedAt=NULL, lastErrorCode=NULL,
                    lastErrorMessage=NULL
                WHERE id=?
                """,
                (current, int(job_id)),
            )
        else:
            conn.execute(
                """
                UPDATE supplierMonitorJobs
                SET status='needs_action', updated=?, completedAt=NULL,
                    retryAt=?, lastErrorCode=?, lastErrorMessage=?
                WHERE id=?
                """,
                (
                    current,
                    current + DEFAULT_LEASE_SECONDS,
                    normalized["resultState"],
                    normalized.get("message"),
                    int(job_id),
                ),
            )
        row = (
            cursor.lastrowid,
            int(job_id),
            int(job[1]),
            normalized["resultState"],
            apply_status,
        )
        result = _observation_dict(row)
        if normalized["resultState"] not in CONFIRMED_STATES:
            conn.execute(
                """
                INSERT OR IGNORE INTO supplierMonitorEvents (
                    jobId, productId, eventType, outcome, errorCode, message,
                    sourceKey, created
                ) VALUES (?, ?, 'observation_non_confirmed', 'error', ?, ?, ?, ?)
                """,
                (
                    int(job_id),
                    int(job[1]),
                    normalized["resultState"],
                    normalized.get("message") or normalized["resultState"],
                    f"observation:{cursor.lastrowid}",
                    current,
                ),
            )

    if normalized["resultState"] not in CONFIRMED_STATES:
        _audit_non_confirmed_observation(
            job_id=int(job_id),
            product_id=int(job[1]),
            provider=str(job[3]),
            source_url=str(job[4]),
            result_state=normalized["resultState"],
            message=normalized.get("message") or normalized["resultState"],
            observed_at=normalized["observedAt"],
            idempotency_key=normalized["idempotencyKey"],
            database=database,
        )
    else:
        _mark_client_transport_recovered(
            job_id=int(job_id),
            product_id=int(job[1]),
            observed_at=current,
            database=database,
        )
    return result, True


def audit_rejected_submission(
    job_id: int,
    ticket: str,
    message: str,
    *,
    now: int | None = None,
    database: str | Path = DATABASE,
) -> bool:
    """Audit a malformed result only when it carries a valid job capability."""

    current = int(time.time()) if now is None else int(now)
    initialize_schema(database)
    with connect_database(database) as conn:
        job = _leased_job(conn, job_id, ticket, current)
        if job is None:
            return False
        digest = hashlib.sha256(str(message).encode("utf-8")).hexdigest()[:16]
        conn.execute(
            """
            INSERT OR IGNORE INTO supplierMonitorEvents (
                jobId, productId, eventType, outcome, errorCode, message,
                sourceKey, created
            ) VALUES (?, ?, 'submission_rejected', 'error',
                      'INVALID_OBSERVATION', ?, ?, ?)
            """,
            (
                int(job_id),
                int(job[1]),
                str(message)[:500],
                f"submission-rejected:{job_id}:{current // 60}:{digest}",
                current,
            ),
        )
    return True


def record_client_event(
    job_id: int,
    ticket: str,
    payload: object,
    *,
    now: int | None = None,
    database: str | Path = DATABASE,
) -> tuple[dict, bool]:
    """Persist a bounded, idempotent diagnostic emitted by the browser extension."""

    if not isinstance(payload, dict):
        raise ValueError("a JSON object is required")
    event_id = str(payload.get("eventId") or "").strip()
    if not 8 <= len(event_id) <= 128:
        raise ValueError("eventId must contain between 8 and 128 characters")
    event_type = str(payload.get("eventType") or "").strip().lower()
    if event_type not in CLIENT_EVENT_TYPES:
        raise ValueError("eventType is invalid")
    outcome = str(payload.get("outcome") or "error").strip().lower()
    if outcome not in {"info", "warning", "error"}:
        raise ValueError("outcome must be info, warning or error")
    error_code = str(payload.get("errorCode") or "").strip()[:80] or None
    message = str(payload.get("message") or "").strip()[:500]
    retry_count = payload.get("retryCount", 0)
    if isinstance(retry_count, bool):
        raise ValueError("retryCount must be a non-negative integer")
    try:
        retry_count = int(retry_count)
    except (TypeError, ValueError):
        raise ValueError("retryCount must be a non-negative integer") from None
    if retry_count < 0 or retry_count > 100:
        raise ValueError("retryCount must be a non-negative integer")

    current = int(time.time()) if now is None else int(now)
    initialize_schema(database)
    source_key = f"client:{int(job_id)}:{event_id}"
    with connect_database(database) as conn:
        job = _leased_job(conn, job_id, ticket, current)
        if job is None:
            raise PermissionError("job ticket is invalid or lease expired")
        cursor = conn.execute(
            """
            INSERT OR IGNORE INTO supplierMonitorEvents (
                jobId, productId, eventType, outcome, errorCode, message,
                sourceKey, created
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                int(job_id),
                int(job[1]),
                event_type,
                outcome,
                error_code,
                message,
                source_key,
                current,
            ),
        )
        created = bool(cursor.rowcount)
        result = {
            "jobId": int(job_id),
            "productId": int(job[1]),
            "eventType": event_type,
            "outcome": outcome,
            "errorCode": error_code,
            "message": message,
            "retryCount": retry_count,
        }

    if created and outcome in {"warning", "error"}:
        _audit_client_error(
            job_id=int(job_id),
            product_id=result["productId"],
            provider=str(job[3]),
            source_url=str(job[4]),
            event_type=event_type,
            error_code=error_code,
            message=message,
            retry_count=retry_count,
            event_id=event_id,
            observed_at=current,
            database=database,
        )
    return result, created


def validate_observation_payload(payload: object, *, now: int | None = None) -> dict:
    if not isinstance(payload, dict):
        raise ValueError("a JSON object is required")
    current = int(time.time()) if now is None else int(now)
    if payload.get("contractVersion") != CONTRACT_VERSION:
        raise ValueError(f"contractVersion must be {CONTRACT_VERSION}")
    key = str(payload.get("idempotencyKey") or "").strip()
    if not 8 <= len(key) <= 128:
        raise ValueError("idempotencyKey must contain between 8 and 128 characters")
    state = str(payload.get("resultState") or "").strip().upper()
    if state not in RESULT_STATES:
        raise ValueError("resultState is invalid")
    observed_at = payload.get("observedAt")
    if isinstance(observed_at, bool):
        raise ValueError("observedAt must be an epoch timestamp")
    try:
        observed_at = int(observed_at)
    except (TypeError, ValueError):
        raise ValueError("observedAt must be an epoch timestamp") from None
    if observed_at < current - 30 * 60 or observed_at > current + 5 * 60:
        raise ValueError("observedAt must be within the last 30 minutes")

    price = payload.get("price")
    if price is not None:
        if isinstance(price, bool):
            raise ValueError("price must be a positive number or null")
        try:
            price = round(float(price), 4)
        except (TypeError, ValueError):
            raise ValueError("price must be a positive number or null") from None
        if price <= 0:
            raise ValueError("price must be a positive number or null")
    item_price = _optional_money(payload.get("itemPrice"), "itemPrice")
    shipping_price = _optional_money(
        payload.get("shippingPrice"), "shippingPrice", allow_zero=True
    )
    quantity = payload.get("quantity")
    if quantity is not None:
        if isinstance(quantity, bool):
            raise ValueError("quantity must be a non-negative integer or null")
        try:
            quantity = int(quantity)
        except (TypeError, ValueError):
            raise ValueError("quantity must be a non-negative integer or null") from None
        if quantity < 0 or quantity > 1_000_000:
            raise ValueError("quantity must be a non-negative integer or null")
    currency = payload.get("currency")
    currency = str(currency or "").strip().upper() or None
    if currency is not None and (len(currency) != 3 or not currency.isalpha()):
        raise ValueError("currency must be a three-letter ISO code or null")

    if state == "CONFIRMED_AVAILABLE":
        if (
            price is None
            or item_price is None
            or shipping_price is None
            or currency is None
            or quantity is None
            or quantity != 1
        ):
            raise ValueError(
                "confirmed availability requires total price, itemPrice, shippingPrice, currency and quantity=1"
            )
        if abs(price - (item_price + shipping_price)) > 0.02:
            raise ValueError("price must equal itemPrice + shippingPrice")
    elif state == "CONFIRMED_UNAVAILABLE":
        if quantity != 0:
            raise ValueError("confirmed unavailability requires quantity=0")
        if price is not None and currency is None:
            raise ValueError("currency is required when price is supplied")
        if item_price is not None or shipping_price is not None:
            raise ValueError("confirmed unavailability must use null itemPrice and shippingPrice")
    elif any(value is not None for value in (price, item_price, shipping_price, currency, quantity)):
        raise ValueError("non-confirmed results must use null price, currency and quantity")

    delivery_country = str(payload.get("deliveryCountry") or "").strip().upper() or None
    if delivery_country is not None and delivery_country not in {"GB", "FR", "DE", "US"}:
        raise ValueError("deliveryCountry must be GB, FR, DE, US or null")
    if state in CONFIRMED_STATES and delivery_country is None:
        raise ValueError("confirmed results require deliveryCountry")

    title = payload.get("title")
    title = str(title).strip()[:500] if title is not None else None
    evidence = payload.get("evidence") or {}
    if not isinstance(evidence, dict):
        raise ValueError("evidence must be a JSON object")
    encoded_evidence = json.dumps(evidence, ensure_ascii=False, separators=(",", ":"))
    if len(encoded_evidence.encode("utf-8")) > 8192:
        raise ValueError("evidence must not exceed 8192 bytes")
    message = payload.get("message")
    message = str(message).strip()[:500] if message is not None else None
    return {
        "contractVersion": CONTRACT_VERSION,
        "idempotencyKey": key,
        "resultState": state,
        "price": price,
        "itemPrice": item_price,
        "shippingPrice": shipping_price,
        "currency": currency,
        "quantity": quantity,
        "deliveryCountry": delivery_country,
        "title": title,
        "observedAt": observed_at,
        "evidence": evidence,
        "message": message,
    }


def queue_summary(*, now: int | None = None, database: str | Path = DATABASE) -> dict:
    current = int(time.time()) if now is None else int(now)
    initialize_schema(database)
    with connect_database(database) as conn:
        rows = conn.execute(
            "SELECT status, COUNT(*) FROM supplierMonitorJobs GROUP BY status"
        ).fetchall()
        oldest = conn.execute(
            "SELECT MIN(sourceUpdatedAt) FROM supplierMonitorJobs WHERE status='queued'"
        ).fetchone()[0]
    counts = {str(status): int(count) for status, count in rows}
    return {
        "counts": counts,
        "oldestQueuedAgeSeconds": max(0, current - int(oldest)) if oldest else None,
        "maxClientQueue": MAX_BROWSER_QUEUE,
        "browserDueSeconds": BROWSER_DUE_SECONDS,
        "contractVersion": CONTRACT_VERSION,
    }


def _leased_job(conn, job_id: int, ticket: str, now: int):
    row = conn.execute(
        """
        SELECT id, productId, shopId, provider, sourceUrl, sourceUpdatedAt,
               targetCountry,
               ticketHash, leaseExpiresAt
        FROM supplierMonitorJobs
        WHERE id=? AND status IN ('leased', 'needs_action')
        """,
        (int(job_id),),
    ).fetchone()
    if not row or not row[7] or not row[8] or int(row[8]) < int(now):
        return None
    supplied = _hash_ticket(str(ticket or ""))
    return row if secrets.compare_digest(str(row[7]), supplied) else None


def _hash_ticket(ticket: str) -> str:
    return hashlib.sha256(ticket.encode("utf-8")).hexdigest()


def _expected_currency(provider: str, target_country: str) -> str | None:
    return {
        ("amazon", "GB"): "GBP",
        ("vevor", "GB"): "GBP",
        ("vevor", "DE"): "EUR",
        ("vevor", "FR"): "EUR",
        ("vevor", "US"): "USD",
        ("aosom", "GB"): "GBP",
        ("tbtrade", "GB"): "GBP",
    }.get((str(provider).lower(), str(target_country).upper()))


def _optional_money(value, field: str, *, allow_zero: bool = False) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError(f"{field} must be a number or null")
    try:
        normalized = round(float(value), 4)
    except (TypeError, ValueError):
        raise ValueError(f"{field} must be a number or null") from None
    if normalized < 0 or (normalized == 0 and not allow_zero):
        raise ValueError(f"{field} must be {'non-negative' if allow_zero else 'positive'} or null")
    return normalized


def _observation_dict(row) -> dict:
    return {
        "id": int(row[0]),
        "jobId": int(row[1]),
        "productId": int(row[2]),
        "resultState": str(row[3]),
        "applyStatus": str(row[4]),
    }


def _audit_non_confirmed_observation(
    *,
    job_id: int,
    product_id: int,
    provider: str,
    source_url: str,
    result_state: str,
    message: str,
    observed_at: int,
    idempotency_key: str,
    database: str | Path,
) -> None:
    try:
        from projects.seller_workspace.services.ebay.activity import record_product_scrape_error

        record_product_scrape_error(
            product_id,
            provider=provider,
            source_url=source_url,
            result_code=result_state,
            http_status=None,
            message=message,
            run_id=f"supplier-monitor:{job_id}:{idempotency_key}",
            attempt=1,
            observed_at=observed_at,
            captcha=result_state == "CAPTCHA_REQUIRED",
            database=database,
        )
    except Exception:
        # The durable observation remains the primary audit trail even when the
        # shop Activity projection is temporarily unavailable.
        return


def _audit_client_error(
    *,
    job_id: int,
    product_id: int,
    provider: str,
    source_url: str,
    event_type: str,
    error_code: str | None,
    message: str,
    retry_count: int,
    event_id: str,
    observed_at: int,
    database: str | Path,
) -> None:
    try:
        from projects.seller_workspace.services.ebay.activity import record_product_scrape_error

        # A proxy outage usually breaks observation submission and every
        # concurrent heartbeat at once. Preserve the raw events above, while
        # projecting a single Activity incident for the whole job.
        incident = (
            "transport"
            if event_type in TRANSIENT_TRANSPORT_EVENT_TYPES
            else event_type
        )
        record_product_scrape_error(
            product_id,
            provider=provider,
            source_url=source_url,
            result_code=error_code or event_type.upper(),
            http_status=None,
            message=message or event_type,
            run_id=(
                f"supplier-monitor-client:{job_id}:{incident}"
            ),
            attempt=max(1, retry_count),
            observed_at=observed_at,
            database=database,
        )
    except Exception:
        return


def _mark_client_transport_recovered(
    *,
    job_id: int,
    product_id: int,
    observed_at: int,
    database: str | Path,
) -> None:
    """Close transient browser/server incidents once an observation is accepted."""

    try:
        with connect_database(database) as conn:
            event_types = sorted(TRANSIENT_TRANSPORT_EVENT_TYPES)
            placeholders = ",".join("?" for _ in event_types)
            transient = conn.execute(
                f"""SELECT COUNT(*) FROM supplierMonitorEvents
                    WHERE jobId=? AND eventType IN ({placeholders})""",
                (int(job_id), *event_types),
            ).fetchone()
            if not transient or int(transient[0]) == 0:
                return
            conn.execute(
                """INSERT OR IGNORE INTO supplierMonitorEvents (
                       jobId, productId, eventType, outcome, errorCode, message,
                       sourceKey, created
                   ) VALUES (?, ?, 'transport_recovered', 'info', NULL,
                             'Transmission rétablie; observation acceptée', ?, ?)""",
                (
                    int(job_id),
                    int(product_id),
                    f"transport-recovered:{int(job_id)}",
                    int(observed_at),
                ),
            )
            # ebayActivityEvents is a projection: retain the original details
            # but make a recovered incident visible as successful, not red.
            conn.execute(
                """UPDATE ebayActivityEvents
                   SET category='sync',
                       action='supplier_monitor_transport_recovered',
                       title='Supplier monitor transport incident recovered',
                       outcome='success',
                       detailsJson=CASE
                           WHEN json_valid(detailsJson)
                           THEN json_set(detailsJson, '$.recovered', 1,
                                        '$.recoveredAt', ?)
                           ELSE detailsJson
                       END
                   WHERE sourceKey LIKE ?""",
                (
                    int(observed_at),
                    f"supplier_scrape:%:supplier-monitor-client:{int(job_id)}:%",
                ),
            )
    except Exception:
        # Accepted observations and raw monitor events remain authoritative.
        return
