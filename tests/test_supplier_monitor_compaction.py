import hashlib
import json
import sqlite3

from projects.seller_workspace.services.supplier_monitor.processor import (
    process_pending_observations,
)
from projects.seller_workspace.services.supplier_monitor.repository import (
    COMPACT_EVIDENCE_MAX_BYTES,
    compact_applied_catalog_observations,
    compact_evidence_json,
    initialize_schema,
    submit_observation,
)


NOW = 2_000_000_000
TICKET = "test-ticket"


def _database(path):
    with sqlite3.connect(path) as conn:
        conn.executescript(
            """
            CREATE TABLE shops (id INTEGER PRIMARY KEY);
            CREATE TABLE products (
                id INTEGER PRIMARY KEY,
                price REAL,
                quantity INTEGER,
                online INTEGER,
                title TEXT,
                created INTEGER,
                updated INTEGER
            );
            CREATE TABLE trackings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                productId INTEGER NOT NULL,
                available INTEGER NOT NULL,
                created INTEGER NOT NULL,
                updated INTEGER NOT NULL,
                FOREIGN KEY(productId) REFERENCES products(id)
            );
            INSERT INTO shops VALUES (1);
            INSERT INTO products VALUES (1, 10, 1, 1, 'Old title', 1, 1);
            INSERT INTO products VALUES (2, 10, 1, 1, 'Second title', 1, 1);
            INSERT INTO products VALUES (3, 10, 1, 1, 'Third title', 1, 1);
            """
        )
    initialize_schema(path)
    return path


def _leased_catalog_job(database, *, product_id=1):
    with sqlite3.connect(database) as conn:
        return conn.execute(
            """
            INSERT INTO supplierMonitorJobs (
                productId, shopId, provider, targetCountry, sourceUrl,
                sourceUpdatedAt, status, jobKind, ticketHash, leaseExpiresAt,
                created, updated
            ) VALUES (?, 1, 'vevor', 'GB', ?, ?, 'leased', 'catalog', ?, ?, ?, ?)
            """,
            (
                product_id,
                f"https://www.vevor.co.uk/product-{product_id}",
                NOW - 60,
                hashlib.sha256(TICKET.encode("utf-8")).hexdigest(),
                NOW + 1800,
                NOW - 60,
                NOW - 60,
            ),
        ).lastrowid


def _payload(job_id):
    return {
        "contractVersion": "1.0",
        "idempotencyKey": f"observation-{job_id}",
        "resultState": "CONFIRMED_AVAILABLE",
        "price": 24.99,
        "itemPrice": 20.0,
        "shippingPrice": 4.99,
        "currency": "GBP",
        "quantity": 1,
        "deliveryCountry": "GB",
        "title": "New supplier title",
        "observedAt": NOW,
        "evidence": {
            "availabilitySource": "product_dom",
            "priceSourceUsed": "product_dom",
            "storefront": "vevor.co.uk",
            "priceSourcesAgree": True,
            "visibleInStock": True,
            "availabilityText": "In stock and ready to ship",
            "priceText": "£24.99",
        },
    }


def _stub_downstream(monkeypatch, *, archive_error=None):
    monkeypatch.setattr(
        "projects.seller_workspace.services.supplier_monitor.processor.record_supplier_offer",
        lambda *args, **kwargs: None,
    )
    monkeypatch.setattr(
        "projects.seller_workspace.services.supplier_monitor.processor.request_product_delta_sync",
        lambda *args, **kwargs: None,
    )

    def archive(*args, **kwargs):
        if archive_error is not None:
            raise archive_error
        return "crawl-run"

    monkeypatch.setattr(
        "projects.seller_workspace.services.supplier_monitor.processor.record_observations",
        archive,
    )


def test_pending_is_full_then_successful_archive_compacts_and_keeps_idempotence(
    tmp_path, monkeypatch
):
    database = _database(tmp_path / "monitor.sqlite3")
    job_id = _leased_catalog_job(database)
    payload = _payload(job_id)
    observation, created = submit_observation(
        job_id, TICKET, payload, now=NOW, database=database
    )
    assert created is True

    with sqlite3.connect(database) as conn:
        pending = conn.execute(
            "SELECT applyStatus,title,evidenceJson FROM supplierMonitorObservations WHERE id=?",
            (observation["id"],),
        ).fetchone()
    full_evidence = json.dumps(
        payload["evidence"], ensure_ascii=False, separators=(",", ":")
    )
    assert pending == ("pending", payload["title"], full_evidence)

    _stub_downstream(monkeypatch)
    assert process_pending_observations(database=database, now=NOW) == {
        "applied": 1,
        "failed": 0,
        "processed": 1,
    }
    with sqlite3.connect(database) as conn:
        applied = conn.execute(
            "SELECT applyStatus,title,evidenceJson FROM supplierMonitorObservations WHERE id=?",
            (observation["id"],),
        ).fetchone()
        product_title = conn.execute("SELECT title FROM products WHERE id=1").fetchone()[0]
        foreign_key_errors = conn.execute("PRAGMA foreign_key_check").fetchall()

    proof = json.loads(applied[2])
    assert applied[0:2] == ("applied", None)
    assert product_title == payload["title"]
    assert proof == {
        "destination": "GB",
        "flags": {"priceSourcesAgree": True, "visibleInStock": True},
        "provider": "vevor",
        "sha256": hashlib.sha256(pending[2].encode("utf-8")).hexdigest(),
        "sources": {
            "availability": "product_dom",
            "price": "product_dom",
            "storefront": "vevor.co.uk",
        },
        "version": 1,
    }
    assert foreign_key_errors == []

    duplicate, duplicate_created = submit_observation(
        job_id, TICKET, payload, now=NOW, database=database
    )
    assert duplicate_created is False
    assert duplicate == observation | {"applyStatus": "applied"}
    assert process_pending_observations(database=database, now=NOW) == {
        "applied": 0,
        "failed": 0,
        "processed": 0,
    }


def test_archive_failure_keeps_full_title_and_evidence(tmp_path, monkeypatch):
    database = _database(tmp_path / "monitor.sqlite3")
    job_id = _leased_catalog_job(database)
    payload = _payload(job_id)
    observation, _created = submit_observation(
        job_id, TICKET, payload, now=NOW, database=database
    )
    _stub_downstream(monkeypatch, archive_error=RuntimeError("history unavailable"))

    assert process_pending_observations(database=database, now=NOW)["applied"] == 1
    with sqlite3.connect(database) as conn:
        row = conn.execute(
            "SELECT applyStatus,title,evidenceJson FROM supplierMonitorObservations WHERE id=?",
            (observation["id"],),
        ).fetchone()
    assert row == (
        "applied",
        payload["title"],
        json.dumps(payload["evidence"], ensure_ascii=False, separators=(",", ":")),
    )


def test_compaction_guard_preserves_failed_ignored_and_alert_observations(tmp_path):
    database = _database(tmp_path / "monitor.sqlite3")
    originals = {}
    candidates = []
    cases = (
        (1, "failed", "catalog", "failed"),
        (2, "needs_action", "catalog", "ignored"),
        (3, "succeeded", "alert", "applied"),
    )
    with sqlite3.connect(database) as conn:
        for product_id, job_status, job_kind, apply_status in cases:
            job_id = conn.execute(
                """
                INSERT INTO supplierMonitorJobs (
                    productId,shopId,provider,targetCountry,sourceUrl,sourceUpdatedAt,
                    status,jobKind,created,updated,completedAt
                ) VALUES (?,1,'vevor','GB',?,?, ?,?,?,?,?)
                """,
                (
                    product_id,
                    f"https://www.vevor.co.uk/product-{product_id}",
                    NOW,
                    job_status,
                    job_kind,
                    NOW,
                    NOW,
                    NOW if job_status in {"failed", "succeeded"} else None,
                ),
            ).lastrowid
            evidence = json.dumps({"availabilitySource": f"source-{product_id}"})
            observation_id = conn.execute(
                """
                INSERT INTO supplierMonitorObservations (
                    jobId,productId,idempotencyKey,contractVersion,provider,resultState,
                    deliveryCountry,title,observedAt,receivedAt,evidenceJson,applyStatus
                ) VALUES (?,?,?,'1.0','vevor','CONFIRMED_AVAILABLE','GB',?,?,?,?,?)
                """,
                (
                    job_id,
                    product_id,
                    f"guard-observation-{product_id}",
                    f"Title {product_id}",
                    NOW,
                    NOW,
                    evidence,
                    apply_status,
                ),
            ).lastrowid
            originals[observation_id] = (f"Title {product_id}", evidence)
            candidates.append((observation_id, "vevor", "GB", evidence))

    assert compact_applied_catalog_observations(candidates, database=database) == 0
    with sqlite3.connect(database) as conn:
        actual = {
            row[0]: (row[1], row[2])
            for row in conn.execute(
                "SELECT id,title,evidenceJson FROM supplierMonitorObservations"
            )
        }
    assert actual == originals


def test_compact_evidence_is_deterministic_and_bounded():
    original = json.dumps(
        {
            "availabilitySource": "a" * 8_000,
            "priceSourceUsed": "product_dom",
            "priceAmbiguous": True,
            "unretainedRawContent": "raw" * 2_000,
        },
        separators=(",", ":"),
    )
    first = compact_evidence_json(original, provider="vevor", destination="GB")
    second = compact_evidence_json(original, provider="vevor", destination="GB")

    assert first == second
    assert len(first.encode("utf-8")) <= COMPACT_EVIDENCE_MAX_BYTES
    proof = json.loads(first)
    assert proof["sha256"] == hashlib.sha256(original.encode("utf-8")).hexdigest()
    assert proof["sources"]["availability"] == "a" * 80
    assert "unretainedRawContent" not in first


def _insert_pending_observation(database, *, product_id, state, observed_at, key):
    quantity = 1 if state == "CONFIRMED_AVAILABLE" else 0
    with sqlite3.connect(database) as conn:
        job_id = conn.execute(
            """
            INSERT INTO supplierMonitorJobs (
                productId,shopId,provider,targetCountry,sourceUrl,sourceUpdatedAt,
                status,jobKind,created,updated
            ) VALUES (?,1,'vevor','GB',?,?,'received','catalog',?,?)
            """,
            (
                product_id,
                f"https://www.vevor.co.uk/product-{product_id}",
                observed_at,
                observed_at,
                observed_at,
            ),
        ).lastrowid
        observation_id = conn.execute(
            """
            INSERT INTO supplierMonitorObservations (
                jobId,productId,idempotencyKey,contractVersion,provider,resultState,
                price,itemPrice,shippingPrice,currency,quantity,deliveryCountry,title,
                observedAt,receivedAt,evidenceJson,applyStatus
            ) VALUES (?,? ,?,'1.0','vevor',?,10,10,0,'GBP',?,'GB','Observed title',
                      ?,?,'{"availabilitySource":"product_dom"}','pending')
            """,
            (job_id, product_id, key, state, quantity, observed_at, observed_at),
        ).lastrowid
    return job_id, observation_id


def test_tracking_history_only_adds_rows_when_availability_changes(tmp_path, monkeypatch):
    database = _database(tmp_path / "monitor.sqlite3")
    _stub_downstream(monkeypatch)

    _insert_pending_observation(
        database,
        product_id=1,
        state="CONFIRMED_UNAVAILABLE",
        observed_at=NOW,
        key="tracking-unavailable-1",
    )
    process_pending_observations(database=database, now=NOW, record_history=False)
    _insert_pending_observation(
        database,
        product_id=1,
        state="CONFIRMED_UNAVAILABLE",
        observed_at=NOW + 60,
        key="tracking-unavailable-2",
    )
    process_pending_observations(database=database, now=NOW + 60, record_history=False)

    with sqlite3.connect(database) as conn:
        repeated = conn.execute(
            "SELECT available,created,updated FROM trackings WHERE productId=1 ORDER BY id"
        ).fetchall()
    assert repeated == [(0, NOW, NOW + 60)]

    _insert_pending_observation(
        database,
        product_id=1,
        state="CONFIRMED_AVAILABLE",
        observed_at=NOW + 120,
        key="tracking-available-1",
    )
    process_pending_observations(database=database, now=NOW + 120, record_history=False)
    with sqlite3.connect(database) as conn:
        changed = conn.execute(
            "SELECT available,created,updated FROM trackings WHERE productId=1 ORDER BY id"
        ).fetchall()
    assert changed == [(0, NOW, NOW + 60), (1, NOW + 120, NOW + 120)]


def test_processor_failure_keeps_title_and_evidence_and_completes_job(tmp_path):
    database = _database(tmp_path / "monitor.sqlite3")
    job_id, observation_id = _insert_pending_observation(
        database,
        product_id=1,
        state="UNCONFIRMED",
        observed_at=NOW,
        key="invalid-pending-state",
    )

    assert process_pending_observations(
        database=database, now=NOW, record_history=False
    ) == {"applied": 0, "failed": 1, "processed": 1}
    with sqlite3.connect(database) as conn:
        observation = conn.execute(
            """SELECT applyStatus,title,evidenceJson,appliedAt,applyError
               FROM supplierMonitorObservations WHERE id=?""",
            (observation_id,),
        ).fetchone()
        job = conn.execute(
            """SELECT status,completedAt,lastErrorCode,lastErrorMessage
               FROM supplierMonitorJobs WHERE id=?""",
            (job_id,),
        ).fetchone()
        foreign_key_errors = conn.execute("PRAGMA foreign_key_check").fetchall()

    assert observation == (
        "failed",
        "Observed title",
        '{"availabilitySource":"product_dom"}',
        NOW,
        "result is not confirmed",
    )
    assert job == ("failed", NOW, "APPLY_FAILED", "result is not confirmed")
    assert foreign_key_errors == []
