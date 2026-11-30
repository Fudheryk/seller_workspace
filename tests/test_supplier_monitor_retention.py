import sqlite3

from projects.seller_workspace.services.supplier_monitor.repository import (
    FAILED_HISTORY_RETENTION_SECONDS,
    HISTORY_PRUNE_INTERVAL_SECONDS,
    SUCCESS_HISTORY_RETENTION_SECONDS,
    _prune_supplier_monitor_history,
    initialize_schema,
    prune_supplier_monitor_history,
)


DAY = 24 * 60 * 60


def _database(path):
    with sqlite3.connect(path) as conn:
        conn.executescript(
            """
            CREATE TABLE shops (id INTEGER PRIMARY KEY);
            CREATE TABLE products (id INTEGER PRIMARY KEY);
            INSERT INTO shops VALUES (1);
            """
        )
        conn.executemany("INSERT INTO products VALUES (?)", ((value,) for value in range(1, 13)))
    initialize_schema(path)
    return path


def _insert_job(conn, *, product_id, status, job_kind, completed_at, now):
    return conn.execute(
        """INSERT INTO supplierMonitorJobs (
               productId, shopId, provider, targetCountry, sourceUrl,
               sourceUpdatedAt, status, jobKind, created, updated, completedAt
           ) VALUES (?, 1, 'vevor', 'GB', ?, ?, ?, ?, ?, ?, ?)""",
        (
            product_id,
            f"https://www.vevor.co.uk/product-{product_id}",
            now - 60,
            status,
            job_kind,
            now - 60,
            now - 60,
            completed_at,
        ),
    ).lastrowid


def _insert_children(conn, job_id, product_id, now):
    conn.execute(
        """INSERT INTO supplierMonitorObservations (
               jobId, productId, idempotencyKey, contractVersion, provider,
               resultState, observedAt, receivedAt, evidenceJson, applyStatus
           ) VALUES (?, ?, ?, '1.0', 'vevor', 'CONFIRMED_AVAILABLE',
                     ?, ?, '{}', 'applied')""",
        (job_id, product_id, f"observation-{job_id}", now - 10, now - 10),
    )
    conn.execute(
        """INSERT INTO supplierMonitorEvents (
               jobId, productId, eventType, outcome, sourceKey, created
           ) VALUES (?, ?, 'completed', 'success', ?, ?)""",
        (job_id, product_id, f"event-{job_id}", now - 10),
    )


def test_catalog_retention_only_removes_expired_terminal_jobs_and_their_children(tmp_path):
    assert SUCCESS_HISTORY_RETENTION_SECONDS == 14 * DAY
    assert FAILED_HISTORY_RETENTION_SECONDS == 31 * DAY
    now = 2_000_000_000
    database = _database(tmp_path / "supplier-monitor-retention.sqlite3")
    cases = (
        (1, "succeeded", "catalog", now - 15 * DAY, False),
        (2, "succeeded", "catalog", now - 13 * DAY, True),
        (3, "failed", "catalog", now - 32 * DAY, False),
        (4, "failed", "catalog", now - 30 * DAY, True),
        (5, "succeeded", "alert", now - 400 * DAY, True),
        (6, "failed", "alert", now - 400 * DAY, True),
        (7, "queued", "catalog", now - 400 * DAY, True),
        (8, "leased", "catalog", now - 400 * DAY, True),
        (9, "received", "catalog", now - 400 * DAY, True),
        (10, "needs_action", "catalog", now - 400 * DAY, True),
    )
    expected_jobs = set()
    with sqlite3.connect(database) as conn:
        for product_id, status, job_kind, completed_at, kept in cases:
            job_id = _insert_job(
                conn,
                product_id=product_id,
                status=status,
                job_kind=job_kind,
                completed_at=completed_at,
                now=now,
            )
            _insert_children(conn, job_id, product_id, now)
            if kept:
                expected_jobs.add(job_id)

    with sqlite3.connect(database) as conn:
        conn.execute("PRAGMA foreign_keys=ON")
        assert conn.execute("PRAGMA foreign_keys").fetchone() == (1,)
        job_fks = {
            (row[3], row[2], row[4])
            for row in conn.execute("PRAGMA foreign_key_list(supplierMonitorJobs)")
        }
        observation_fks = {
            (row[3], row[2], row[4])
            for row in conn.execute("PRAGMA foreign_key_list(supplierMonitorObservations)")
        }
        event_fks = {
            (row[3], row[2], row[4])
            for row in conn.execute("PRAGMA foreign_key_list(supplierMonitorEvents)")
        }
        assert job_fks == {
            ("productId", "products", "id"),
            ("shopId", "shops", "id"),
        }
        assert observation_fks == {
            ("jobId", "supplierMonitorJobs", "id"),
            ("productId", "products", "id"),
        }
        assert event_fks == {
            ("jobId", "supplierMonitorJobs", "id"),
            ("productId", "products", "id"),
        }
        assert _prune_supplier_monitor_history(conn, now) == 2
        remaining_jobs = {row[0] for row in conn.execute("SELECT id FROM supplierMonitorJobs")}
        remaining_observations = {
            row[0] for row in conn.execute("SELECT jobId FROM supplierMonitorObservations")
        }
        remaining_events = {
            row[0] for row in conn.execute("SELECT jobId FROM supplierMonitorEvents")
        }
        foreign_key_errors = conn.execute("PRAGMA foreign_key_check").fetchall()

    assert remaining_jobs == expected_jobs
    assert remaining_observations == expected_jobs
    assert remaining_events == expected_jobs
    assert foreign_key_errors == []


def test_scheduled_retention_entry_point_honors_the_six_hour_guard(tmp_path):
    now = 2_000_000_000
    database = _database(tmp_path / "scheduled-retention.sqlite3")
    with sqlite3.connect(database) as conn:
        expired_job = _insert_job(
            conn,
            product_id=1,
            status="succeeded",
            job_kind="catalog",
            completed_at=now - 15 * DAY,
            now=now,
        )
        _insert_children(conn, expired_job, 1, now)

    assert prune_supplier_monitor_history(now=now, database=database) == 1

    with sqlite3.connect(database) as conn:
        second_job = _insert_job(
            conn,
            product_id=2,
            status="succeeded",
            job_kind="catalog",
            completed_at=now - 15 * DAY,
            now=now,
        )
        _insert_children(conn, second_job, 2, now)

    assert prune_supplier_monitor_history(now=now + 60, database=database) == 0
    assert prune_supplier_monitor_history(
        now=now + HISTORY_PRUNE_INTERVAL_SECONDS + 1,
        database=database,
    ) == 1
