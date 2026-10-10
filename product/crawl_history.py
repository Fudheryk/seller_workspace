import os
import sqlite3
import threading
import time
import uuid
from pathlib import Path

from projects.seller_workspace.core.paths import DATA_DIR

HISTORY_RETENTION_DAYS = int(os.getenv("CRAWL_HISTORY_RETENTION_DAYS", "31"))
HISTORY_MAX_BYTES = int(os.getenv("CRAWL_HISTORY_MAX_BYTES", str(100 * 1024 * 1024)))
HISTORY_TARGET_BYTES = int(os.getenv("CRAWL_HISTORY_TARGET_BYTES", str(90 * 1024 * 1024)))
HISTORY_DATABASE = os.getenv(
    "CRAWL_HISTORY_DATABASE",
    str(DATA_DIR / "crawl_history.db"),
)

_LOCK = threading.Lock()
_LAST_MAINTENANCE = 0.0
_MAINTENANCE_INTERVAL_S = 3600

SCHEMA = """
CREATE TABLE IF NOT EXISTS crawl_observations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    product_id INTEGER NOT NULL,
    provider TEXT NOT NULL,
    attempt INTEGER NOT NULL,
    verification INTEGER NOT NULL DEFAULT 0,
    observed_at INTEGER NOT NULL,
    duration_ms INTEGER,
    price REAL NOT NULL DEFAULT 0,
    quantity INTEGER NOT NULL DEFAULT 0,
    online INTEGER NOT NULL DEFAULT 0,
    result_code TEXT NOT NULL,
    http_status INTEGER,
    response_bytes INTEGER,
    captcha INTEGER,
    uk_context INTEGER,
    seen_as_uk INTEGER,
    has_add_to_cart INTEGER,
    availability_text TEXT,
    signal_flags INTEGER NOT NULL DEFAULT 0,
    title TEXT,
    accepted INTEGER NOT NULL DEFAULT 0,
    confidence TEXT NOT NULL,
    decision_reason TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_crawl_observations_product_time
    ON crawl_observations(product_id, observed_at DESC);
CREATE INDEX IF NOT EXISTS idx_crawl_observations_result_time
    ON crawl_observations(result_code, observed_at DESC);
CREATE INDEX IF NOT EXISTS idx_crawl_observations_run
    ON crawl_observations(run_id, attempt);
"""


def new_run_id() -> str:
    return uuid.uuid4().hex


def _connect() -> sqlite3.Connection:
    path = Path(HISTORY_DATABASE)
    path.parent.mkdir(parents=True, exist_ok=True)
    is_new = not path.exists()
    conn = sqlite3.connect(path, timeout=15)
    if is_new:
        conn.execute("PRAGMA auto_vacuum=FULL")
    conn.executescript(SCHEMA)
    return conn


def _database_bytes(conn: sqlite3.Connection) -> int:
    page_size = int(conn.execute("PRAGMA page_size").fetchone()[0])
    page_count = int(conn.execute("PRAGMA page_count").fetchone()[0])
    return page_size * page_count


def _maintain(conn: sqlite3.Connection, now: int, force: bool = False) -> None:
    global _LAST_MAINTENANCE
    current_bytes = _database_bytes(conn)
    if (
        not force
        and current_bytes <= HISTORY_MAX_BYTES
        and time.monotonic() - _LAST_MAINTENANCE < _MAINTENANCE_INTERVAL_S
    ):
        return

    cutoff = now - HISTORY_RETENTION_DAYS * 86400
    conn.execute("DELETE FROM crawl_observations WHERE observed_at < ?", (cutoff,))
    conn.commit()

    target_bytes = min(HISTORY_TARGET_BYTES, HISTORY_MAX_BYTES)
    while _database_bytes(conn) > target_bytes:
        deleted = conn.execute("""
            DELETE FROM crawl_observations
            WHERE id IN (SELECT id FROM crawl_observations ORDER BY observed_at, id LIMIT 5000)
            """).rowcount
        conn.commit()
        if not deleted:
            break

    conn.execute("PRAGMA incremental_vacuum")
    _LAST_MAINTENANCE = time.monotonic()


def record_observations(
    product_id: int,
    provider: str,
    observations: list[dict],
    accepted_attempt: int | None,
    confidence: str,
    decision_reason: str,
    run_id: str | None = None,
) -> str:
    run_id = run_id or new_run_id()
    now = int(time.time())
    rows = []
    for attempt, observation in enumerate(observations, start=1):
        rows.append(
            (
                run_id,
                int(product_id),
                provider[:32],
                attempt,
                int(attempt > 1),
                int(observation.get("observed_at") or now),
                observation.get("duration_ms"),
                float(observation.get("price") or 0),
                int(observation.get("quantity") or 0),
                int(observation.get("online") or 0),
                str(observation.get("result_code") or "UNKNOWN")[:64],
                observation.get("http_status"),
                observation.get("response_bytes"),
                _nullable_bool(observation.get("captcha")),
                _nullable_bool(observation.get("uk_context")),
                _nullable_bool(observation.get("seen_as_uk")),
                _nullable_bool(observation.get("has_add_to_cart")),
                str(observation.get("availability_text") or "")[:500],
                int(observation.get("signal_flags") or 0),
                str(observation.get("title") or "")[:500],
                int(accepted_attempt == attempt),
                confidence[:32],
                decision_reason[:128],
            )
        )

    with _LOCK:
        with _connect() as conn:
            conn.executemany(
                """
                INSERT INTO crawl_observations (
                    run_id, product_id, provider, attempt, verification, observed_at,
                    duration_ms, price, quantity, online, result_code, http_status,
                    response_bytes, captcha, uk_context, seen_as_uk, has_add_to_cart,
                    availability_text, signal_flags, title, accepted, confidence, decision_reason
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                rows,
            )
            _maintain(conn, now)
    return run_id


def maintain_history(force: bool = True) -> None:
    with _LOCK:
        with _connect() as conn:
            _maintain(conn, int(time.time()), force=force)


def _nullable_bool(value):
    if value is None:
        return None
    return int(bool(value))


def history_size_bytes() -> int:
    path = Path(HISTORY_DATABASE)
    return path.stat().st_size if path.exists() else 0


def reliability_report(days: int = 31, product_id: int | None = None) -> dict:
    cutoff = int(time.time()) - max(1, int(days)) * 86400
    where = "observed_at >= ?"
    params: list[int] = [cutoff]
    if product_id is not None:
        where += " AND product_id = ?"
        params.append(int(product_id))

    with _LOCK:
        with _connect() as conn:
            summary = conn.execute(
                f"""
                SELECT
                    COUNT(*) AS observations,
                    COUNT(DISTINCT run_id) AS runs,
                    COUNT(DISTINCT CASE WHEN verification = 1 THEN run_id END) AS verified_runs,
                    SUM(CASE WHEN captcha = 1 THEN 1 ELSE 0 END) AS captchas
                FROM crawl_observations
                WHERE {where}
                """,
                params,
            ).fetchone()
            unconfirmed_runs = conn.execute(
                f"""
                SELECT COUNT(*) FROM (
                    SELECT run_id FROM crawl_observations
                    WHERE {where}
                    GROUP BY run_id HAVING MAX(accepted) = 0
                )
                """,
                params,
            ).fetchone()[0]
            result_codes = dict(
                conn.execute(
                    f"SELECT result_code, COUNT(*) FROM crawl_observations WHERE {where} GROUP BY result_code",
                    params,
                ).fetchall()
            )
            decisions = dict(
                conn.execute(
                    f"""
                    SELECT decision_reason, COUNT(DISTINCT run_id)
                    FROM crawl_observations WHERE {where}
                    GROUP BY decision_reason
                    """,
                    params,
                ).fetchall()
            )

    observations, runs, verified_runs, captchas = (int(value or 0) for value in summary)
    return {
        "days": int(days),
        "product_id": product_id,
        "observations": observations,
        "runs": runs,
        "verified_runs": verified_runs,
        "captchas": captchas,
        "captcha_rate": round(captchas / observations, 4) if observations else 0.0,
        "unconfirmed_runs": int(unconfirmed_runs or 0),
        "result_codes": result_codes,
        "decisions": decisions,
        "database_bytes": history_size_bytes(),
    }
