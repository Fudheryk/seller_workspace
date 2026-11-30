from __future__ import annotations

import hashlib
import json
import secrets
import threading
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
VEVOR_STOREFRONT_HOSTS = frozenset({"vevor.de", "vevor.fr", "vevor.com", "vevor.co.uk"})
DESTINATION_COUNTRIES = (
    ("PL", "Polen"),
    ("PT", "Portugal"),
    ("DK", "Dänemark"),
    ("NL", "Niederlande"),
    ("CZ", "Tschechische Republik"),
    ("SK", "Slowakei"),
    ("AT", "Österreich"),
    ("HU", "Ungarn"),
    ("BE", "Belgien"),
    ("BG", "Bulgarien"),
    ("EE", "Estland"),
    ("LT", "Litauen"),
    ("LV", "Lettland"),
    ("LU", "Luxemburg"),
    ("RO", "Rumänien"),
    ("HR", "Kroatien"),
    ("SI", "Slowenien"),
    ("DE", "Deutschland"),
    ("FR", "Frankreich"),
    ("ES", "Spanien"),
    ("IT", "Italien"),
    ("CH", "Schweiz"),
)
DESTINATION_COUNTRY_NAMES = dict(DESTINATION_COUNTRIES)
DEFAULT_LEASE_SECONDS = 30 * 60
CAPTCHA_CONFIRMATION_DELAYS_SECONDS = (15 * 60, 30 * 60, 60 * 60)
ALERT_RECHECK_SECONDS = 15 * 60
HISTORY_PRUNE_INTERVAL_SECONDS = 6 * 60 * 60
SUCCESS_HISTORY_RETENTION_SECONDS = 14 * 24 * 60 * 60
FAILED_HISTORY_RETENTION_SECONDS = 31 * 24 * 60 * 60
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
COMPACT_EVIDENCE_VERSION = 1
COMPACT_EVIDENCE_MAX_BYTES = 1024
_COMPACT_EVIDENCE_SOURCE_FIELDS = {
    "availability": ("availabilitySource",),
    "price": ("priceSourceUsed", "priceSource"),
    "shipping": ("shippingModel",),
    "feed": ("feed",),
    "storefront": ("storefront",),
}
_COMPACT_EVIDENCE_FLAG_FIELDS = (
    "addToCart",
    "buyNow",
    "feedFallback",
    "jsonLdScopedToDelivery",
    "metadataUnchangedAfterDestinationChange",
    "priceAmbiguous",
    "priceRereadAfterDeliveryChange",
    "priceSourcesAgree",
    "priceUnchangedFromInitial",
    "visibleInStock",
    "visibleOutOfStock",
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
        "captcha_first_detected",
        "captcha_confirmed",
    }
)
TRANSIENT_TRANSPORT_EVENT_TYPES = frozenset(
    {"observation_submit_failed", "heartbeat_failed"}
)
_INITIALIZED_DATABASES: set[str] = set()
_SCHEMA_INITIALIZATION_LOCK = threading.Lock()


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
    captchaWorkerId TEXT,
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
CREATE INDEX IF NOT EXISTS idx_supplierMonitorJobs_claim
    ON supplierMonitorJobs(status, provider, sourceUpdatedAt, leaseExpiresAt, id);
CREATE INDEX IF NOT EXISTS idx_supplierMonitorJobs_alerts
    ON supplierMonitorJobs(shopId, id);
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

CREATE TABLE IF NOT EXISTS supplierMonitorCaptchaCircuits (
    workerId TEXT NOT NULL,
    supplierHost TEXT NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('closed', 'open', 'half_open')),
    consecutiveCaptchas INTEGER NOT NULL DEFAULT 0,
    firstCaptchaAt INTEGER,
    lastCaptchaAt INTEGER,
    retryAt INTEGER,
    probeJobId INTEGER,
    updated INTEGER NOT NULL,
    PRIMARY KEY(workerId, supplierHost),
    FOREIGN KEY(probeJobId) REFERENCES supplierMonitorJobs(id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_supplierMonitorCaptchaCircuits_state_retry
    ON supplierMonitorCaptchaCircuits(state, retryAt, updated);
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
    execution_payload: dict | None = None
    captcha_probe: bool = False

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
            "executionPayload": self.execution_payload,
            "captchaProbe": self.captcha_probe,
        }


def initialize_schema(database: str | Path = DATABASE) -> None:
    database_key = str(Path(database).resolve())
    if database_key in _INITIALIZED_DATABASES:
        return
    with _SCHEMA_INITIALIZATION_LOCK:
        if database_key in _INITIALIZED_DATABASES:
            return
        with connect_database(database) as conn:
            conn.executescript(SCHEMA)
            _initialize_schema_migrations(conn)
        _INITIALIZED_DATABASES.add(database_key)


def _initialize_schema_migrations(conn) -> None:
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
    _ensure_destination_alert_columns(conn)


def _ensure_destination_alert_columns(conn) -> None:
    columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(supplierMonitorJobs)")}
    additions = {
        "jobKind": "TEXT NOT NULL DEFAULT 'catalog'",
        "executionPayload": "TEXT",
        "destinationCountry": "TEXT",
        "destinationProvince": "TEXT",
        "destinationPostalCode": "TEXT",
        "destinationCity": "TEXT",
        "alertPhase": "TEXT NOT NULL DEFAULT 'active'",
        "listingEbayId": "TEXT",
        "captchaWorkerId": "TEXT",
    }
    for name, column_type in additions.items():
        if name not in columns:
            conn.execute(f"ALTER TABLE supplierMonitorJobs ADD COLUMN {name} {column_type}")
    conn.execute("UPDATE supplierMonitorJobs SET jobKind='catalog' WHERE jobKind IS NULL OR jobKind=''")
    conn.execute("DROP INDEX IF EXISTS idx_supplierMonitorJobs_active_product")
    conn.execute("DROP INDEX IF EXISTS idx_supplierMonitorJobs_active_product_v2")
    conn.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS idx_supplierMonitorJobs_active_catalog
            ON supplierMonitorJobs(productId)
            WHERE status IN ('queued', 'leased', 'received', 'needs_action')
              AND IFNULL(jobKind, 'catalog')='catalog'
        """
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


def normalized_supplier_host(url: object) -> str:
    """Return the storefront host used to isolate CAPTCHA circuits."""

    host = (urlparse(str(url or "")).hostname or "").casefold().strip(".")
    return host.removeprefix("www.")


def _captcha_circuit_dict(row) -> dict:
    return {
        "workerId": str(row[0]),
        "supplierHost": str(row[1]),
        "state": str(row[2]),
        "consecutiveCaptchas": int(row[3]),
        "firstCaptchaAt": int(row[4]) if row[4] is not None else None,
        "lastCaptchaAt": int(row[5]) if row[5] is not None else None,
        "retryAt": int(row[6]) if row[6] is not None else None,
        "probeJobId": int(row[7]) if row[7] is not None else None,
        "updated": int(row[8]),
    }


def list_captcha_circuits(
    worker_id: str | None = None,
    *,
    database: str | Path = DATABASE,
) -> list[dict]:
    initialize_schema(database)
    with connect_database(database) as conn:
        if worker_id:
            rows = conn.execute(
                """
                SELECT workerId,supplierHost,state,consecutiveCaptchas,
                       firstCaptchaAt,lastCaptchaAt,retryAt,probeJobId,updated
                FROM supplierMonitorCaptchaCircuits
                WHERE workerId=? AND state<>'closed'
                ORDER BY updated DESC,supplierHost
                """,
                (str(worker_id),),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT workerId,supplierHost,state,consecutiveCaptchas,
                       firstCaptchaAt,lastCaptchaAt,retryAt,probeJobId,updated
                FROM supplierMonitorCaptchaCircuits
                WHERE state<>'closed'
                ORDER BY updated DESC,workerId,supplierHost
                """
            ).fetchall()
    return [_captcha_circuit_dict(row) for row in rows]


def _record_monitor_event(
    conn,
    *,
    job_id: int,
    product_id: int,
    event_type: str,
    outcome: str,
    error_code: str | None,
    message: str,
    source_key: str,
    created: int,
) -> None:
    conn.execute(
        """
        INSERT OR IGNORE INTO supplierMonitorEvents (
            jobId,productId,eventType,outcome,errorCode,message,sourceKey,created
        ) VALUES (?,?,?,?,?,?,?,?)
        """,
        (
            int(job_id), int(product_id), event_type, outcome, error_code,
            message[:500], source_key, int(created),
        ),
    )


def _open_captcha_circuit(conn, *, job, current: int) -> tuple[str, int, int | None]:
    worker_id = str(job[11] or "").strip()
    supplier_host = normalized_supplier_host(job[4])
    if not worker_id or not supplier_host:
        return supplier_host, 1, current + CAPTCHA_CONFIRMATION_DELAYS_SECONDS[0]
    existing = conn.execute(
        """SELECT consecutiveCaptchas,firstCaptchaAt,state
           FROM supplierMonitorCaptchaCircuits
           WHERE workerId=? AND supplierHost=?""",
        (worker_id, supplier_host),
    ).fetchone()
    count = int(existing[0]) + 1 if existing else 1
    first_at = int(existing[1]) if existing and existing[1] is not None else current
    retry_at = (
        current + CAPTCHA_CONFIRMATION_DELAYS_SECONDS[count - 1]
        if count <= len(CAPTCHA_CONFIRMATION_DELAYS_SECONDS)
        else None
    )
    conn.execute(
        """
        INSERT INTO supplierMonitorCaptchaCircuits (
            workerId,supplierHost,state,consecutiveCaptchas,firstCaptchaAt,
            lastCaptchaAt,retryAt,probeJobId,updated
        ) VALUES (?,?,'open',?,?,?,?,NULL,?)
        ON CONFLICT(workerId,supplierHost) DO UPDATE SET
            state='open', consecutiveCaptchas=excluded.consecutiveCaptchas,
            firstCaptchaAt=excluded.firstCaptchaAt,
            lastCaptchaAt=excluded.lastCaptchaAt, retryAt=excluded.retryAt,
            probeJobId=NULL, updated=excluded.updated
        """,
        (worker_id, supplier_host, count, first_at, current, retry_at, current),
    )
    _record_monitor_event(
        conn,
        job_id=int(job[0]),
        product_id=int(job[1]),
        event_type=(
            "captcha_probe_failed" if existing and str(existing[2]) == "half_open"
            else "captcha_circuit_opened"
        ),
        outcome="warning",
        error_code="CAPTCHA_REQUIRED",
        message=(
            f"Circuit {worker_id}/{supplier_host} ouvert après CAPTCHA #{count}; "
            + (f"probe après {retry_at}" if retry_at else "reprise opérateur requise")
        ),
        source_key=f"captcha-circuit-open:{job[0]}:{count}",
        created=current,
    )
    return supplier_host, count, retry_at


def _close_captcha_circuit(conn, *, job, current: int) -> None:
    worker_id = str(job[11] or "").strip()
    supplier_host = normalized_supplier_host(job[4])
    if not worker_id or not supplier_host:
        return
    changed = conn.execute(
        """
        UPDATE supplierMonitorCaptchaCircuits
        SET state='closed',consecutiveCaptchas=0,retryAt=NULL,probeJobId=NULL,
            updated=?
        WHERE workerId=? AND supplierHost=? AND state<>'closed'
        """,
        (current, worker_id, supplier_host),
    ).rowcount
    if changed:
        _record_monitor_event(
            conn,
            job_id=int(job[0]),
            product_id=int(job[1]),
            event_type="captcha_circuit_closed",
            outcome="success",
            error_code=None,
            message=f"Circuit {worker_id}/{supplier_host} fermé après lecture saine",
            source_key=f"captcha-circuit-close:{job[0]}:{current}",
            created=current,
        )


def resume_captcha_circuit(
    worker_id: str,
    supplier_host: str,
    *,
    now: int | None = None,
    database: str | Path = DATABASE,
) -> bool:
    worker_id = str(worker_id or "").strip()
    supplier_host = normalized_supplier_host(f"https://{supplier_host}/")
    if not worker_id or not supplier_host:
        raise ValueError("workerId and supplierHost are required")
    current = int(time.time()) if now is None else int(now)
    initialize_schema(database)
    with connect_database(database) as conn:
        conn.execute("BEGIN IMMEDIATE")
        changed = conn.execute(
            """
            UPDATE supplierMonitorCaptchaCircuits
            SET state='closed',consecutiveCaptchas=0,retryAt=NULL,probeJobId=NULL,
                updated=?
            WHERE workerId=? AND supplierHost=? AND state<>'closed'
            """,
            (current, worker_id, supplier_host),
        ).rowcount
        if not changed:
            return False
        jobs = conn.execute(
            """
            SELECT id,productId,sourceUrl FROM supplierMonitorJobs
            WHERE status IN ('needs_action','queued')
              AND lastErrorCode='CAPTCHA_REQUIRED'
              AND captchaWorkerId=?
            """
            , (worker_id,)
        ).fetchall()
        matching = [(int(row[0]), int(row[1])) for row in jobs
                    if normalized_supplier_host(row[2]) == supplier_host]
        if matching:
            ids = [row[0] for row in matching]
            placeholders = ",".join("?" for _ in ids)
            conn.execute(
                f"""UPDATE supplierMonitorJobs
                    SET status='queued',retryAt=NULL,updated=?
                    WHERE id IN ({placeholders})""",
                (current, *ids),
            )
            job_id, product_id = matching[0]
            _record_monitor_event(
                conn,
                job_id=job_id,
                product_id=product_id,
                event_type="captcha_circuit_resumed",
                outcome="warning",
                error_code=None,
                message=f"Reprise opérateur du circuit {worker_id}/{supplier_host}",
                source_key=f"captcha-circuit-resume:{worker_id}:{supplier_host}:{current}",
                created=current,
            )
    return True


def _normalize_vevor_url(url: object) -> tuple[str, str]:
    parsed = urlparse(str(url or "").strip())
    host = (parsed.hostname or "").casefold().removeprefix("www.")
    if parsed.scheme not in {"http", "https"} or host not in VEVOR_STOREFRONT_HOSTS:
        raise ValueError(
            "Fournisseur non autorisé. Utiliser une URL vevor.de, vevor.fr, vevor.com ou vevor.co.uk."
        )
    path = parsed.path or "/"
    if parsed.query:
        path = f"{path}?{parsed.query}"
    return f"https://{host}{path}", host


def _canonical_supplier_url(url: object) -> str:
    parsed = urlparse(str(url or "").strip())
    host = (parsed.hostname or "").casefold().removeprefix("www.")
    path = parsed.path or "/"
    if parsed.query:
        path = f"{path}?{parsed.query}"
    return f"https://{host}{path}"


def render_ship_to_script(destination: dict) -> str:
    country = json.dumps(destination["countryCode"])
    return f"""(async () => {{
  const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
  async function attendre(selecteur, timeout = 10000) {{
    const debut = Date.now();
    while (Date.now() - debut < timeout) {{
      const element = document.querySelector(selecteur);
      if (element) return element;
      await pause(200);
    }}
    throw new Error("Introuvable : " + selecteur);
  }}
  async function choisir(selecteur, valeur) {{
    const option = await attendre(selecteur + ' .select_option[data-value="' + CSS.escape(valeur) + '"]');
    option.click();
    await pause(700);
  }}
  const bouton = await attendre(".js-btnHeadShipTo");
  bouton.click();
  const form = await attendre("#js-popFormShipTo");
  await choisir(".shipping-country", {country});
  const lu = nom => (form.querySelector('[name="' + nom + '"]') || {{}}).value;
  if (lu("countryCode") !== {country}) throw new Error("Pays incorrect : validation annulée.");
  const envoi = form.querySelector('button[type="submit"]');
  if (!envoi) throw new Error("Bouton de validation introuvable");
  envoi.click();
}})()"""


def _ship_to_payload(raw: object) -> dict | None:
    if not raw:
        return None
    try:
        value = json.loads(str(raw))
    except json.JSONDecodeError:
        return None
    if not isinstance(value, dict):
        return None
    ship_to = value.get("shipTo") if "shipTo" in value else value
    if not isinstance(ship_to, dict) or ship_to.get("type") != "vevor-ship-to":
        return None
    return {
        "type": "vevor-ship-to",
        "countryCode": ship_to.get("countryCode"),
    }


def _listing_for_shop_url(conn, shop_id: int, canonical_url: str) -> tuple[int, str]:
    listing_columns = {
        str(row[1]) for row in conn.execute("PRAGMA table_info(listings)").fetchall()
    }
    marketplace_sql = "listing.marketplaceId" if "marketplaceId" in listing_columns else "''"
    rows = conn.execute(
        f"""
        SELECT product.id, product.url, CAST(listing.ebayId AS TEXT), {marketplace_sql}
        FROM products product
        JOIN listings listing ON listing.productId=product.id
        WHERE listing.shopId=? AND LOWER(product.url) LIKE '%vevor.%'
        ORDER BY listing.ebayId
        """,
        (int(shop_id),),
    ).fetchall()
    matches = [
        (int(product_id), str(ebay_id or "").strip(), str(marketplace or ""))
        for product_id, stored_url, ebay_id, marketplace in rows
        if str(ebay_id or "").strip() and _canonical_supplier_url(stored_url) == canonical_url
    ]
    if not matches:
        raise ValueError("Cette URL n'est pas un produit de ce shop.")
    storefront = target_country_for_url(canonical_url)
    preferred = {
        "DE": "EBAY_DE",
        "FR": "EBAY_FR",
        "GB": "EBAY_GB",
        "US": "EBAY_US",
    }.get(storefront or "")
    for product_id, ebay_id, marketplace in matches:
        if preferred and marketplace == preferred:
            return product_id, ebay_id
    return matches[0][0], matches[0][1]


def enqueue_destination_alert(
    shop_id: int,
    url: object,
    country_code: object,
    *,
    now: int | None = None,
    database: str | Path = DATABASE,
) -> dict:
    canonical_url, _host = _normalize_vevor_url(url)
    country = str(country_code or "").strip().upper()
    if country not in DESTINATION_COUNTRY_NAMES:
        raise ValueError("Le pays de destination n'est pas autorisé.")
    ship_to = {"type": "vevor-ship-to", "countryCode": country}
    stored = json.dumps(
        {"shipTo": ship_to, "script": render_ship_to_script(ship_to)},
        ensure_ascii=False,
        separators=(",", ":"),
    )
    current = int(time.time()) if now is None else int(now)
    initialize_schema(database)
    with connect_database(database) as conn:
        conn.execute("BEGIN IMMEDIATE")
        product_id, ebay_id = _listing_for_shop_url(conn, int(shop_id), canonical_url)
        duplicate = conn.execute(
            """
            SELECT id FROM supplierMonitorJobs
            WHERE shopId=? AND productId=? AND IFNULL(jobKind, 'catalog')='alert'
              AND destinationCountry=?
              AND IFNULL(alertPhase, 'active')<>'completed'
            """,
            (int(shop_id), product_id, country),
        ).fetchone()
        if duplicate is not None:
            raise ValueError("Une alerte est déjà en cours pour cette destination.")
        target_country = target_country_for_url(canonical_url)
        cursor = conn.execute(
            """
            INSERT INTO supplierMonitorJobs (
                productId, shopId, provider, targetCountry, sourceUrl, sourceUpdatedAt,
                status, jobKind, executionPayload, destinationCountry, destinationProvince,
                destinationPostalCode, destinationCity, alertPhase, listingEbayId,
                created, updated
            ) VALUES (?, ?, 'vevor', ?, ?, ?, 'queued', 'alert', ?, ?, ?, ?, ?, 'active', ?, ?, ?)
            """,
            (
                product_id,
                int(shop_id),
                target_country,
                canonical_url,
                current,
                stored,
                country,
                None,
                None,
                None,
                ebay_id,
                current,
                current,
            ),
        )
        return _alert_row_dict(conn, int(cursor.lastrowid))


def list_destination_alerts(shop_id: int, *, database: str | Path = DATABASE) -> list[dict]:
    initialize_schema(database)
    with connect_database(database) as conn:
        rows = conn.execute(
            """
            SELECT id FROM supplierMonitorJobs
            WHERE shopId=? AND IFNULL(jobKind, 'catalog')='alert'
            ORDER BY id DESC
            LIMIT 30
            """,
            (int(shop_id),),
        ).fetchall()
        return [_alert_row_dict(conn, int(row[0])) for row in rows]


def set_destination_alert_paused(
    shop_id: int,
    alert_id: int,
    paused: bool,
    *,
    now: int | None = None,
    database: str | Path = DATABASE,
) -> dict:
    current = int(time.time()) if now is None else int(now)
    initialize_schema(database)
    with connect_database(database) as conn:
        row = conn.execute(
            """
            SELECT IFNULL(alertPhase, 'active')
            FROM supplierMonitorJobs
            WHERE id=? AND shopId=? AND IFNULL(jobKind, 'catalog')='alert'
            """,
            (int(alert_id), int(shop_id)),
        ).fetchone()
        if row is None:
            raise ValueError("Alerte introuvable.")
        if row[0] == "completed":
            raise ValueError("Cette alerte est terminée.")
        phase = "paused" if paused else "active"
        conn.execute(
            """
            UPDATE supplierMonitorJobs
            SET alertPhase=?, status='queued', workerId=NULL, correlationId=NULL,
                ticketHash=NULL, leaseExpiresAt=NULL, retryAt=NULL, updated=?
            WHERE id=?
            """,
            (phase, current, int(alert_id)),
        )
        return _alert_row_dict(conn, int(alert_id))


def delete_destination_alert(
    shop_id: int,
    alert_id: int,
    *,
    database: str | Path = DATABASE,
) -> None:
    initialize_schema(database)
    with connect_database(database) as conn:
        row = conn.execute(
            """
            SELECT id FROM supplierMonitorJobs
            WHERE id=? AND shopId=? AND IFNULL(jobKind, 'catalog')='alert'
            """,
            (int(alert_id), int(shop_id)),
        ).fetchone()
        if row is None:
            raise ValueError("Alerte introuvable.")
        conn.execute("DELETE FROM supplierMonitorEvents WHERE jobId=?", (int(alert_id),))
        conn.execute("DELETE FROM supplierMonitorObservations WHERE jobId=?", (int(alert_id),))
        conn.execute(
            """
            DELETE FROM supplierMonitorJobs
            WHERE id=? AND shopId=? AND IFNULL(jobKind, 'catalog')='alert'
            """,
            (int(alert_id), int(shop_id)),
        )


def _alert_row_dict(conn, job_id: int) -> dict:
    product_columns = {
        str(column[1]) for column in conn.execute("PRAGMA table_info(products)").fetchall()
    }
    title_sql = (
        "COALESCE(NULLIF(product.title, ''), observation.title)"
        if "title" in product_columns
        else "observation.title"
    )
    row = conn.execute(
        f"""
        SELECT job.id, job.shopId, job.sourceUrl, job.status, job.destinationCountry,
               job.destinationProvince, job.destinationPostalCode, job.destinationCity,
               job.executionPayload, job.created, job.completedAt, job.lastErrorMessage,
               job.listingEbayId, IFNULL(job.alertPhase, 'active'), job.retryAt,
               observation.resultState, observation.price, observation.quantity,
               observation.currency, {title_sql}, observation.observedAt
        FROM supplierMonitorJobs job
        LEFT JOIN products product ON product.id=job.productId
        LEFT JOIN supplierMonitorObservations observation
          ON observation.id=(
              SELECT id FROM supplierMonitorObservations
              WHERE jobId=job.id ORDER BY id DESC LIMIT 1
          )
        WHERE job.id=?
        """,
        (int(job_id),),
    ).fetchone()
    payload = {}
    try:
        payload = json.loads(row[8] or "{}")
    except json.JSONDecodeError:
        payload = {}
    phase = row[13]
    state = row[15]
    ebay_id = str(row[12] or "")
    shop_id = int(row[1])
    return {
        "id": int(row[0]),
        "shopId": shop_id,
        "sourceUrl": row[2],
        "status": row[3],
        "countryCode": row[4],
        "countryName": DESTINATION_COUNTRY_NAMES.get(row[4], row[4]),
        "provinceCode": row[5],
        "postalCode": row[6],
        "cityName": row[7],
        "script": payload.get("script") or "",
        "createdAt": int(row[9]),
        "completedAt": int(row[10]) if row[10] is not None else None,
        "message": row[11],
        "ebayId": ebay_id,
        "phase": phase,
        "watchLabel": _watch_label(phase, row[3]),
        "nextCheckAt": int(row[14]) if row[14] is not None and phase == "active" else None,
        "lastCheckedAt": int(row[20]) if row[20] is not None else None,
        "imageUrl": _listing_image(conn, shop_id, ebay_id),
        "listingUrl": (
            f"/shops/{shop_id}/listings?search={ebay_id}&from=alerts" if ebay_id else None
        ),
        "resultState": state,
        "price": row[16],
        "quantity": row[17],
        "currency": row[18],
        "title": row[19],
        "availabilityLabel": _availability_label(state),
        "resultLabel": _availability_label(state),
    }


def _watch_label(phase: str, status: str) -> str:
    if phase == "completed" or status == "succeeded":
        return "Terminé"
    if phase == "paused":
        return "En pause"
    return "En cours"


def _availability_label(result_state: str | None) -> str:
    if result_state == "CONFIRMED_AVAILABLE":
        return "Dispo"
    if result_state == "CONFIRMED_UNAVAILABLE":
        return "Indispo"
    return "En attente"


def _listing_image(conn, shop_id: int, ebay_id: str) -> str:
    if not ebay_id:
        return ""
    tables = {
        str(row[0])
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    }
    if "ebayDiscoveredListings" not in tables:
        return ""
    row = conn.execute(
        """
        SELECT imageUrl FROM ebayDiscoveredListings
        WHERE shopId=? AND CAST(ebayId AS TEXT)=? AND TRIM(IFNULL(imageUrl, ''))<>''
        ORDER BY updated DESC
        LIMIT 1
        """,
        (int(shop_id), ebay_id),
    ).fetchone()
    return str(row[0]) if row else ""


def _park_destination_alert(
    conn, *, job_id: int, phase: str, result_state: str, message, now: int,
    captcha_worker_id: str | None = None,
) -> None:
    if phase == "completed":
        return
    retry_at = None if phase == "paused" else int(now) + ALERT_RECHECK_SECONDS
    conn.execute(
        """
        UPDATE supplierMonitorJobs
        SET status='queued', workerId=NULL, correlationId=NULL, ticketHash=NULL,
            leaseExpiresAt=NULL, retryAt=?, updated=?, completedAt=NULL,
            lastErrorCode=?, lastErrorMessage=?, captchaWorkerId=?
        WHERE id=?
        """,
        (
            retry_at, int(now),
            result_state if result_state == "CAPTCHA_REQUIRED" else None,
            message if result_state != "CONFIRMED_AVAILABLE" else None,
            captcha_worker_id if result_state == "CAPTCHA_REQUIRED" else None,
            int(job_id),
        ),
    )


def _finish_available_destination_alert(job_id: int, *, now: int, database: str | Path) -> None:
    with connect_database(database) as conn:
        alert = _alert_row_dict(conn, int(job_id))
    if alert["phase"] != "active":
        return
    try:
        from projects.seller_workspace.services.email import send_email

        destination = alert["countryName"] or alert["countryCode"]
        price = alert["price"] if alert["price"] is not None else "—"
        currency = alert["currency"] or ""
        title = alert["title"] or alert["sourceUrl"]
        body = (
            "<html>Produit de nouveau disponible pour la destination suivie :<br><ul>"
            f"<li><a href='{alert['sourceUrl']}'>{title}</a> "
            f"<span style='color: #888888;'>ID : {alert['ebayId']}, "
            f"destination : {destination}, prix : {price} {currency}</span></li>"
            "</ul></html>"
        )
        send_email(alert["shopId"], "Produit de nouveau disponible", body, None)
    except Exception as exc:
        with connect_database(database) as conn:
            conn.execute(
                """
                UPDATE supplierMonitorJobs
                SET lastErrorMessage=?, updated=?
                WHERE id=? AND IFNULL(alertPhase, 'active')='active'
                """,
                (f"E-mail non envoyé : {exc}"[:500], int(now), int(job_id)),
            )
        return
    with connect_database(database) as conn:
        conn.execute(
            """
            UPDATE supplierMonitorJobs
            SET status='succeeded', alertPhase='completed', retryAt=NULL,
                ticketHash=NULL, leaseExpiresAt=NULL, updated=?, completedAt=?,
                lastErrorCode=NULL, lastErrorMessage=NULL
            WHERE id=? AND IFNULL(alertPhase, 'active')='active'
            """,
            (int(now), int(now), int(job_id)),
        )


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
                    AND IFNULL(activeJob.jobKind, 'catalog')='catalog'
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
               WHERE ((status='succeeded' AND completedAt<?)
                   OR (status='failed' AND completedAt<?))
                 AND IFNULL(jobKind, 'catalog')='catalog'""",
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


def prune_supplier_monitor_history(
    *,
    now: int | None = None,
    database: str | Path = DATABASE,
) -> int:
    """Run bounded Supplier Monitor retention independently from queue claims."""

    current = int(time.time()) if now is None else int(now)
    initialize_schema(database)
    with connect_database(database) as conn:
        conn.execute("BEGIN IMMEDIATE")
        return _prune_supplier_monitor_history(conn, current)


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
                    AND IFNULL(activeJob.jobKind, 'catalog')='catalog'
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
            (amazon_country, current, provider)
            if provider
            else (amazon_country, current)
        )
        rows = conn.execute(
            f"""
            SELECT id, productId, shopId, provider, targetCountry, sourceUrl, sourceUpdatedAt,
                   attemptCount, executionPayload
            FROM supplierMonitorJobs
            WHERE status='queued'
              AND (provider<>'amazon' OR targetCountry=?)
              AND (
                    IFNULL(jobKind, 'catalog')<>'alert'
                    OR (
                        IFNULL(alertPhase, 'active')='active'
                        AND (retryAt IS NULL OR retryAt<=?)
                    )
              )
              {provider_clause}
            ORDER BY CASE WHEN IFNULL(jobKind, 'catalog')='alert' THEN 0 ELSE 1 END,
                     CASE provider
                         WHEN 'amazon' THEN 0 WHEN 'vevor' THEN 1
                         WHEN 'aosom' THEN 2 ELSE 3
                     END,
                     sourceUpdatedAt, id
            """,
            parameters,
        ).fetchall()
        circuit_rows = conn.execute(
            """
            SELECT supplierHost,state,consecutiveCaptchas,retryAt,probeJobId
            FROM supplierMonitorCaptchaCircuits
            WHERE workerId=? AND state<>'closed'
            """,
            (worker_id,),
        ).fetchall()
        circuits = {str(row[0]): row for row in circuit_rows}
        for row in rows:
            if len(claimed) >= int(limit):
                break
            supplier_host = normalized_supplier_host(row[5])
            circuit = circuits.get(supplier_host)
            captcha_probe = False
            if circuit:
                state = str(circuit[1])
                count = int(circuit[2])
                retry_at = int(circuit[3]) if circuit[3] is not None else None
                if state == "half_open" or count > len(CAPTCHA_CONFIRMATION_DELAYS_SECONDS):
                    continue
                if state == "open" and (retry_at is None or retry_at > current):
                    continue
                captcha_probe = True
                changed = conn.execute(
                    """
                    UPDATE supplierMonitorCaptchaCircuits
                    SET state='half_open',probeJobId=?,updated=?
                    WHERE workerId=? AND supplierHost=? AND state='open'
                      AND retryAt IS NOT NULL AND retryAt<=?
                    """,
                    (int(row[0]), current, worker_id, supplier_host, current),
                ).rowcount
                if not changed:
                    continue
                _record_monitor_event(
                    conn,
                    job_id=int(row[0]),
                    product_id=int(row[1]),
                    event_type="captcha_probe_started",
                    outcome="warning",
                    error_code=None,
                    message=f"Probe unique démarré pour {worker_id}/{supplier_host}",
                    source_key=f"captcha-probe-start:{worker_id}:{supplier_host}:{row[0]}:{current}",
                    created=current,
                )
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
                    execution_payload=_ship_to_payload(row[8]),
                    captcha_probe=captcha_probe,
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
    with connect_database(database) as conn:
        row = _leased_job(conn, job_id, ticket, current)
        if row is None:
            raise PermissionError("job ticket is invalid or lease expired")
        existing_expires = int(row[8])
        # Old extension versions may request a heartbeat on every local UI
        # refresh.  A healthy lease needs no write or fsync until half of its
        # duration has elapsed.
        if existing_expires >= current + max(1, int(lease_seconds) // 2):
            return existing_expires
        expires = current + int(lease_seconds)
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
    notify_available = False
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
        job_kind = str(job[9] or "catalog")
        apply_status = "ignored" if job_kind == "alert" else (
            "pending" if normalized["resultState"] in CONFIRMED_STATES else "ignored"
        )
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
        captcha_retry_at = None
        if normalized["resultState"] == "CAPTCHA_REQUIRED":
            _, _, captcha_retry_at = _open_captcha_circuit(
                conn, job=job, current=current
            )
        elif normalized["resultState"] in CONFIRMED_STATES:
            _close_captcha_circuit(conn, job=job, current=current)
        notify_available = False
        if job_kind == "alert":
            _park_destination_alert(
                conn,
                job_id=int(job_id),
                phase=str(job[10] or "active"),
                result_state=normalized["resultState"],
                message=normalized.get("message"),
                now=current,
                captcha_worker_id=str(job[11] or ""),
            )
            notify_available = (
                str(job[10] or "active") == "active"
                and normalized["resultState"] == "CONFIRMED_AVAILABLE"
            )
        elif terminal_status == "received":
            conn.execute(
                """
                UPDATE supplierMonitorJobs
                SET status='received', ticketHash=NULL, leaseExpiresAt=NULL,
                    retryAt=NULL, updated=?, completedAt=NULL, lastErrorCode=NULL,
                    lastErrorMessage=NULL, captchaWorkerId=NULL
                WHERE id=?
                """,
                (current, int(job_id)),
            )
        else:
            conn.execute(
                """
                UPDATE supplierMonitorJobs
                SET status='needs_action', workerId=NULL, correlationId=NULL,
                    ticketHash=NULL, leaseExpiresAt=NULL,
                    updated=?, completedAt=NULL,
                    retryAt=?, lastErrorCode=?, lastErrorMessage=?,
                    captchaWorkerId=?
                WHERE id=?
                """,
                (
                    current,
                    captcha_retry_at
                    if normalized["resultState"] == "CAPTCHA_REQUIRED"
                    else current + DEFAULT_LEASE_SECONDS,
                    normalized["resultState"],
                    normalized.get("message"),
                    str(job[11]) if normalized["resultState"] == "CAPTCHA_REQUIRED" else None,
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
            if normalized["resultState"] == "CAPTCHA_REQUIRED":
                _record_monitor_event(
                    conn,
                    job_id=int(job_id),
                    product_id=int(job[1]),
                    event_type="captcha_job_parked",
                    outcome="warning",
                    error_code="CAPTCHA_REQUIRED",
                    message="Lease libéré et job parqué hors de la queue active",
                    source_key=f"captcha-job-parked:{cursor.lastrowid}",
                    created=current,
                )

    if notify_available:
        _finish_available_destination_alert(
            int(job_id),
            now=current,
            database=database,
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


def compact_evidence_json(
    evidence_json: str,
    *,
    provider: str,
    destination: str | None,
) -> str:
    """Return the bounded diagnostic proof retained after a catalog apply."""

    original = str(evidence_json or "{}")
    try:
        evidence = json.loads(original)
    except (TypeError, json.JSONDecodeError):
        evidence = {}
    if not isinstance(evidence, dict):
        evidence = {}

    sources: dict[str, str] = {}
    for output_name, input_names in _COMPACT_EVIDENCE_SOURCE_FIELDS.items():
        for input_name in input_names:
            value = evidence.get(input_name)
            if isinstance(value, str) and value.strip():
                sources[output_name] = value.strip()[:80]
                break
    flags = {
        name: evidence[name]
        for name in _COMPACT_EVIDENCE_FLAG_FIELDS
        if isinstance(evidence.get(name), bool)
    }
    proof = {
        "version": COMPACT_EVIDENCE_VERSION,
        "provider": str(provider or "")[:32],
        "destination": str(destination or "")[:8],
        "sources": sources,
        "flags": flags,
        "sha256": hashlib.sha256(original.encode("utf-8")).hexdigest(),
    }
    encoded = json.dumps(proof, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    if len(encoded.encode("utf-8")) <= COMPACT_EVIDENCE_MAX_BYTES:
        return encoded

    # Defensive fallback: allowlisted values are bounded already, but the
    # compact representation must remain bounded if fields are added later.
    proof["sources"] = {}
    proof["flags"] = {}
    return json.dumps(proof, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def compact_applied_catalog_observations(
    observations: list[tuple[int, str, str | None, str]],
    *,
    database: str | Path = DATABASE,
) -> int:
    """Compact archived catalog observations in one transaction.

    Each tuple is ``(observation_id, provider, destination, evidence_json)``.
    SQL guards make the operation a no-op for pending, failed, ignored and
    alert observations even if a caller supplies their identifiers.
    """

    if not observations:
        return 0
    compacted = 0
    with connect_database(database) as conn:
        conn.execute("BEGIN IMMEDIATE")
        for observation_id, provider, destination, evidence_json in observations:
            proof = compact_evidence_json(
                evidence_json,
                provider=provider,
                destination=destination,
            )
            compacted += conn.execute(
                """
                UPDATE supplierMonitorObservations
                SET title=NULL, evidenceJson=?
                WHERE id=? AND applyStatus='applied'
                  AND EXISTS (
                      SELECT 1 FROM supplierMonitorJobs job
                      WHERE job.id=supplierMonitorObservations.jobId
                        AND IFNULL(job.jobKind, 'catalog')='catalog'
                        AND job.status='succeeded'
                  )
                """,
                (proof, int(observation_id)),
            ).rowcount
    return compacted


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
        circuit_metrics = conn.execute(
            """
            SELECT COUNT(*),COUNT(DISTINCT workerId),
                   MIN(CASE WHEN state<>'closed' THEN firstCaptchaAt END),
                   SUM(CASE WHEN state='half_open' THEN 1 ELSE 0 END)
            FROM supplierMonitorCaptchaCircuits WHERE state<>'closed'
            """
        ).fetchone()
        deferred_captcha_jobs = int(conn.execute(
            """SELECT COUNT(*) FROM supplierMonitorJobs
               WHERE status='needs_action' AND lastErrorCode='CAPTCHA_REQUIRED'"""
        ).fetchone()[0])
        latest_recovery_row = conn.execute(
            """SELECT MAX(0,updated-firstCaptchaAt)
               FROM supplierMonitorCaptchaCircuits
               WHERE state='closed' AND firstCaptchaAt IS NOT NULL
               ORDER BY updated DESC LIMIT 1"""
        ).fetchone()
        latest_recovery = latest_recovery_row[0] if latest_recovery_row else None
    counts = {str(status): int(count) for status, count in rows}
    return {
        "counts": counts,
        "oldestQueuedAgeSeconds": max(0, current - int(oldest)) if oldest else None,
        "maxClientQueue": MAX_BROWSER_QUEUE,
        "browserDueSeconds": BROWSER_DUE_SECONDS,
        "contractVersion": CONTRACT_VERSION,
        "captchaCircuits": {
            "open": int(circuit_metrics[0] or 0),
            "workersAffected": int(circuit_metrics[1] or 0),
            "oldestAgeSeconds": (
                max(0, current - int(circuit_metrics[2]))
                if circuit_metrics[2] is not None else None
            ),
            "halfOpenProbes": int(circuit_metrics[3] or 0),
            "deferredJobs": deferred_captcha_jobs,
            "lastRecoverySeconds": (
                int(latest_recovery) if latest_recovery is not None else None
            ),
        },
    }


def _leased_job(conn, job_id: int, ticket: str, now: int):
    row = conn.execute(
        """
        SELECT id, productId, shopId, provider, sourceUrl, sourceUpdatedAt,
               targetCountry,
               ticketHash, leaseExpiresAt, IFNULL(jobKind, 'catalog'),
               IFNULL(alertPhase, 'active'), workerId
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
