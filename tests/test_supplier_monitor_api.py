import sqlite3
import time

import pytest
from flask import Flask

from projects.seller_workspace.services.supplier_monitor.api import init_app
from projects.seller_workspace.services.supplier_monitor.processor import process_pending_observations
from projects.seller_workspace.services.supplier_monitor.repository import (
    delete_destination_alert,
    enqueue_destination_alert,
    enqueue_due_browser_jobs,
    enqueue_vevor_campaign,
    initialize_schema,
    provider_for_url,
    set_destination_alert_paused,
)


BASE_SCHEMA = """
CREATE TABLE shops (id INTEGER PRIMARY KEY);
CREATE TABLE products (
    id INTEGER PRIMARY KEY,
    url TEXT NOT NULL,
    price REAL DEFAULT 0,
    quantity INTEGER DEFAULT 0,
    online INTEGER DEFAULT 0,
    title TEXT DEFAULT '',
    created INTEGER NOT NULL,
    updated INTEGER NOT NULL
);
CREATE TABLE listings (
    id INTEGER PRIMARY KEY,
    shopId INTEGER NOT NULL,
    productId INTEGER NOT NULL,
    ebayId INTEGER NOT NULL
);
CREATE TABLE features (id INTEGER PRIMARY KEY, functionName TEXT NOT NULL);
CREATE TABLE shopFeatures (
    id INTEGER PRIMARY KEY,
    shopId INTEGER NOT NULL,
    featureId INTEGER NOT NULL,
    start INTEGER NOT NULL,
    end INTEGER NOT NULL
);
CREATE TABLE trackings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    productId INTEGER NOT NULL,
    available INTEGER NOT NULL,
    created INTEGER NOT NULL,
    updated INTEGER NOT NULL
);
"""


def _app(database):
    app = Flask(__name__)
    app.config["TESTING"] = True
    app.config["SUPPLIER_MONITOR_DATABASE"] = str(database)
    init_app(app)
    return app


def _seed(database, now):
    with sqlite3.connect(database) as conn:
        conn.executescript(BASE_SCHEMA)
        conn.execute("INSERT INTO shops(id) VALUES (11)")
        conn.execute("INSERT INTO features(id, functionName) VALUES (1, 'access')")
        conn.execute(
            "INSERT INTO shopFeatures(id, shopId, featureId, start, end) VALUES (1, 11, 1, 0, ?)",
            (now + 86400,),
        )
        products = [
            (1, "https://www.amazon.co.uk/dp/ONE", now - 10800),
            (2, "https://www.vevor.co.uk/example", now - 10800),
            (3, "https://www.amazon.co.uk/dp/FRESH", now - 600),
            (4, "https://www.aosom.co.uk/item/example~SKU.html", now - 10800),
            (5, "https://www.amazon.de/dp/NOT-IN-UK-SCOPE", now - 10800),
            (6, "https://tbtrade.co.uk/example.html", now - 10800),
        ]
        for product_id, url, updated in products:
            conn.execute(
                """
                INSERT INTO products(id, url, price, quantity, online, title, created, updated)
                VALUES (?, ?, 10, 1, 1, 'Old title', ?, ?)
                """,
                (product_id, url, now - 86400, updated),
            )
            conn.execute(
                "INSERT INTO listings(id, shopId, productId, ebayId) VALUES (?, 11, ?, ?)",
                (product_id, product_id, 1000 + product_id),
            )
    initialize_schema(database)


def test_claim_returns_only_due_browser_products_with_capability_tickets(tmp_path, monkeypatch):
    now = int(time.time())
    database = tmp_path / "monitor.db"
    _seed(database, now)
    monkeypatch.setattr("projects.seller_workspace.services.supplier_monitor.repository.time.time", lambda: now)
    client = _app(database).test_client()

    response = client.post(
        "/api/supplier-monitor/jobs/claim",
        json={"workerId": "chrome-a", "limit": 5, "amazonCountry": "GB"},
    )

    assert response.status_code == 200
    jobs = response.get_json()["jobs"]
    assert [job["provider"] for job in jobs] == ["amazon", "vevor", "aosom", "tbtrade"]
    assert [job["targetCountry"] for job in jobs] == ["GB", "GB", "GB", "GB"]
    assert all(job["ticket"] and job["contractVersion"] == "1.0" for job in jobs)
    assert {job["productId"] for job in jobs} == {1, 2, 4, 6}
    with sqlite3.connect(database) as conn:
        leased = conn.execute(
            """SELECT COUNT(*), MIN(leaseExpiresAt), COUNT(DISTINCT ticketHash)
               FROM supplierMonitorJobs WHERE status='leased'"""
        ).fetchone()
    assert leased == (4, now + 30 * 60, 4)
    queue = client.get("/api/supplier-monitor/queue").get_json()["queue"]
    assert queue["counts"]["leased"] == 4


def test_unlisted_supplier_product_is_not_queued(tmp_path, monkeypatch):
    now = int(time.time())
    database = tmp_path / "monitor.db"
    _seed(database, now)
    with sqlite3.connect(database) as conn:
        conn.execute("DELETE FROM listings WHERE productId=1")
    monkeypatch.setattr(
        "projects.seller_workspace.services.supplier_monitor.repository.time.time",
        lambda: now,
    )

    jobs = _app(database).test_client().post(
        "/api/supplier-monitor/jobs/claim",
        json={"workerId": "chrome-listed-only", "limit": 5, "amazonCountry": "GB"},
    ).get_json()["jobs"]

    assert 1 not in {job["productId"] for job in jobs}


def test_expired_lease_is_reclaimed_and_claimed_with_a_new_ticket(tmp_path, monkeypatch):
    now = int(time.time())
    database = tmp_path / "monitor.db"
    _seed(database, now)
    monkeypatch.setattr(
        "projects.seller_workspace.services.supplier_monitor.repository.time.time",
        lambda: now,
    )
    client = _app(database).test_client()
    first = client.post(
        "/api/supplier-monitor/jobs/claim",
        json={"workerId": "chrome-a", "limit": 1},
    ).get_json()["jobs"][0]

    monkeypatch.setattr(
        "projects.seller_workspace.services.supplier_monitor.repository.time.time",
        lambda: now + 1801,
    )
    second = client.post(
        "/api/supplier-monitor/jobs/claim",
        json={"workerId": "chrome-b", "limit": 1},
    ).get_json()["jobs"][0]

    assert second["id"] == first["id"]
    assert second["attemptCount"] == 2
    assert second["ticket"] != first["ticket"]


def test_heartbeat_does_not_rewrite_a_healthy_lease(tmp_path, monkeypatch):
    now = int(time.time())
    database = tmp_path / "monitor.db"
    _seed(database, now)
    monkeypatch.setattr(
        "projects.seller_workspace.services.supplier_monitor.repository.time.time",
        lambda: now,
    )
    client = _app(database).test_client()
    job = client.post(
        "/api/supplier-monitor/jobs/claim",
        json={"workerId": "chrome-heartbeat", "limit": 1},
    ).get_json()["jobs"][0]

    monkeypatch.setattr(
        "projects.seller_workspace.services.supplier_monitor.repository.time.time",
        lambda: now + 60,
    )
    response = client.post(
        f"/api/supplier-monitor/jobs/{job['id']}/heartbeat",
        json={"ticket": job["ticket"]},
    )
    assert response.status_code == 200
    assert response.get_json()["leaseExpiresAt"] == now + 30 * 60
    with sqlite3.connect(database) as conn:
        unchanged = conn.execute(
            "SELECT updated, leaseExpiresAt FROM supplierMonitorJobs WHERE id=?",
            (job["id"],),
        ).fetchone()
    assert unchanged == (now, now + 30 * 60)

    monkeypatch.setattr(
        "projects.seller_workspace.services.supplier_monitor.repository.time.time",
        lambda: now + 901,
    )
    response = client.post(
        f"/api/supplier-monitor/jobs/{job['id']}/heartbeat",
        json={"ticket": job["ticket"]},
    )
    assert response.status_code == 200
    assert response.get_json()["leaseExpiresAt"] == now + 901 + 30 * 60
    with sqlite3.connect(database) as conn:
        renewed = conn.execute(
            "SELECT updated, leaseExpiresAt FROM supplierMonitorJobs WHERE id=?",
            (job["id"],),
        ).fetchone()
    assert renewed == (now + 901, now + 901 + 30 * 60)


def test_claim_rejects_an_amazon_country_not_supported_by_this_release(tmp_path, monkeypatch):
    now = int(time.time())
    database = tmp_path / "monitor.db"
    _seed(database, now)
    monkeypatch.setattr("projects.seller_workspace.services.supplier_monitor.repository.time.time", lambda: now)
    client = _app(database).test_client()

    response = client.post(
        "/api/supplier-monitor/jobs/claim",
        json={"workerId": "chrome-de", "limit": 5, "amazonCountry": "DE"},
    )

    assert response.status_code == 400
    assert response.get_json()["error"] == "amazonCountry must currently be GB"


def test_due_queue_retires_retry_job_after_listing_is_removed(tmp_path):
    now = int(time.time())
    database = tmp_path / "monitor.db"
    _seed(database, now)
    with sqlite3.connect(database) as conn:
        conn.execute(
            """INSERT INTO supplierMonitorJobs (
                   productId,shopId,provider,targetCountry,sourceUrl,sourceUpdatedAt,
                   status,attemptCount,retryAt,lastErrorCode,created,updated
               ) VALUES (2,11,'vevor','GB','https://www.vevor.co.uk/example',?,
                         'needs_action',307,?,'UNCONFIRMED',?,?)""",
            (now - 10800, now - 1, now - 86400, now - 1),
        )
        conn.execute("DELETE FROM listings WHERE productId=2")

    enqueue_due_browser_jobs(now=now, database=database)

    with sqlite3.connect(database) as conn:
        status, code = conn.execute(
            "SELECT status,lastErrorCode FROM supplierMonitorJobs WHERE productId=2"
        ).fetchone()
    assert status == "failed"
    assert code == "SOURCE_NO_LONGER_MONITORED"


def test_due_queue_prunes_old_success_payloads_but_keeps_product_monitored(tmp_path):
    now = int(time.time())
    database = tmp_path / "monitor.db"
    _seed(database, now)
    old = now - 15 * 86400
    kept = now - 13 * 86400
    with sqlite3.connect(database) as conn:
        cursor = conn.execute(
            """INSERT INTO supplierMonitorJobs (
                   productId,shopId,provider,targetCountry,sourceUrl,sourceUpdatedAt,
                   status,created,updated,completedAt
               ) VALUES (2,11,'vevor','GB','https://www.vevor.co.uk/example',?,
                         'succeeded',?,?,?)""",
            (old, old, old, old),
        )
        job_id = cursor.lastrowid
        conn.execute(
            """INSERT INTO supplierMonitorObservations (
                   jobId,productId,idempotencyKey,contractVersion,provider,resultState,
                   observedAt,receivedAt,evidenceJson,applyStatus
               ) VALUES (?,2,'old-result','1.0','vevor','CONFIRMED_AVAILABLE',
                         ?,?,'{}','applied')""",
            (job_id, old, old),
        )
        kept_id = conn.execute(
            """INSERT INTO supplierMonitorJobs (
                   productId,shopId,provider,targetCountry,sourceUrl,sourceUpdatedAt,
                   status,created,updated,completedAt
               ) VALUES (3,11,'amazon','GB','https://www.amazon.co.uk/dp/FRESH',?,
                         'succeeded',?,?,?)""",
            (kept, kept, kept, kept),
        ).lastrowid
        conn.execute(
            """INSERT INTO supplierMonitorObservations (
                   jobId,productId,idempotencyKey,contractVersion,provider,resultState,
                   observedAt,receivedAt,evidenceJson,applyStatus
               ) VALUES (?,3,'kept-result','1.0','amazon','CONFIRMED_AVAILABLE',
                         ?,?,'{}','applied')""",
            (kept_id, kept, kept),
        )

    enqueue_due_browser_jobs(now=now, database=database)

    with sqlite3.connect(database) as conn:
        assert conn.execute(
            "SELECT 1 FROM supplierMonitorObservations WHERE jobId=?", (job_id,)
        ).fetchone() is None
        assert conn.execute(
            "SELECT 1 FROM supplierMonitorJobs WHERE id=?", (job_id,)
        ).fetchone() is None
        assert conn.execute(
            "SELECT status FROM supplierMonitorJobs WHERE productId=2"
        ).fetchone() == ("queued",)
        assert conn.execute(
            "SELECT 1 FROM supplierMonitorObservations WHERE jobId=?", (kept_id,)
        ).fetchone() is not None


def test_amazon_provider_scope_is_limited_to_uk_storefront():
    assert provider_for_url("https://www.amazon.co.uk/dp/EXAMPLE") == "amazon"
    assert provider_for_url("https://amazon.co.uk/dp/EXAMPLE") == "amazon"
    assert provider_for_url("https://www.amazon.fr/dp/EXAMPLE") is None
    assert provider_for_url("https://www.amazon.de/dp/EXAMPLE") is None
    assert provider_for_url("https://www.amazon.com/dp/EXAMPLE") is None


def test_vevor_provider_scope_is_limited_to_supported_storefronts():
    for url in (
        "https://www.vevor.de/p_1",
        "https://www.vevor.fr/p_1",
        "https://www.vevor.com/p_1",
        "https://www.vevor.co.uk/p_1",
    ):
        assert provider_for_url(url) == "vevor"
    assert provider_for_url("https://www.vevor.ca/p_1") is None
    assert provider_for_url("https://vevor.com.attacker.example/p_1") is None


def test_feed_provider_scope_is_limited_to_uk_storefronts():
    assert provider_for_url("https://www.aosom.co.uk/item/example~SKU.html") == "aosom"
    assert provider_for_url("https://aosom.de/item/example~SKU.html") is None
    assert provider_for_url("https://tbtrade.co.uk/example.html") == "tbtrade"
    assert provider_for_url("https://tbtrade.co.uk.attacker.example/example.html") is None


def test_existing_job_table_migrates_feed_provider_constraint(tmp_path):
    database = tmp_path / "legacy-monitor.db"
    with sqlite3.connect(database) as conn:
        conn.executescript(
            """
            CREATE TABLE shops(id INTEGER PRIMARY KEY);
            CREATE TABLE products(id INTEGER PRIMARY KEY);
            INSERT INTO shops VALUES (1);
            INSERT INTO products VALUES (1);
            CREATE TABLE supplierMonitorJobs (
                id INTEGER PRIMARY KEY AUTOINCREMENT, productId INTEGER NOT NULL,
                shopId INTEGER NOT NULL,
                provider TEXT NOT NULL CHECK(provider IN ('amazon','vevor')),
                targetCountry TEXT NOT NULL, sourceUrl TEXT NOT NULL,
                sourceUpdatedAt INTEGER NOT NULL, status TEXT NOT NULL,
                attemptCount INTEGER NOT NULL DEFAULT 0, workerId TEXT,
                correlationId TEXT, ticketHash TEXT, leaseExpiresAt INTEGER,
                retryAt INTEGER, lastErrorCode TEXT, lastErrorMessage TEXT,
                created INTEGER NOT NULL, updated INTEGER NOT NULL, completedAt INTEGER
            );
            INSERT INTO supplierMonitorJobs (
                productId,shopId,provider,targetCountry,sourceUrl,sourceUpdatedAt,
                status,created,updated
            ) VALUES (1,1,'vevor','GB','https://vevor.co.uk/p_1',1,'succeeded',1,1);
            """
        )

    initialize_schema(database)

    with sqlite3.connect(database) as conn:
        sql = conn.execute(
            "SELECT sql FROM sqlite_master WHERE name='supplierMonitorJobs'"
        ).fetchone()[0]
        assert "'aosom'" in sql and "'tbtrade'" in sql
        assert conn.execute("SELECT provider,status FROM supplierMonitorJobs").fetchone() == (
            "vevor", "succeeded"
        )


def test_complete_vevor_campaign_includes_recent_products(tmp_path):
    now = int(time.time())
    database = tmp_path / "monitor.db"
    _seed(database, now)
    with sqlite3.connect(database) as conn:
        conn.execute("UPDATE products SET updated=? WHERE id=2", (now - 60,))

    assert enqueue_vevor_campaign(now=now, database=database) == 1
    with sqlite3.connect(database) as conn:
        assert conn.execute(
            "SELECT provider,targetCountry,status FROM supplierMonitorJobs WHERE productId=2"
        ).fetchone() == ("vevor", "GB", "queued")


def test_discovered_shop_excludes_historical_listing_sources_from_queue(tmp_path):
    now = int(time.time())
    database = tmp_path / "monitor.db"
    _seed(database, now)
    with sqlite3.connect(database) as conn:
        conn.executescript(
            """
            CREATE TABLE ebayDiscoveredListings (
                shopId INTEGER NOT NULL,
                productId INTEGER,
                remoteState TEXT NOT NULL,
                linkStatus TEXT NOT NULL
            );
            """
        )
        conn.execute(
            """
            INSERT INTO ebayDiscoveredListings (
                shopId, productId, remoteState, linkStatus
            ) VALUES (11, 1, 'active', 'linked')
            """
        )

    assert enqueue_vevor_campaign(now=now, database=database) == 0
    with sqlite3.connect(database) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM supplierMonitorJobs WHERE productId=2"
        ).fetchone()[0] == 0


def test_claim_can_be_limited_to_amazon_without_leasing_vevor(tmp_path, monkeypatch):
    now = int(time.time())
    database = tmp_path / "monitor.db"
    _seed(database, now)
    monkeypatch.setattr("projects.seller_workspace.services.supplier_monitor.repository.time.time", lambda: now)
    client = _app(database).test_client()

    amazon_jobs = client.post(
        "/api/supplier-monitor/jobs/claim",
        json={"workerId": "amazon-extension", "limit": 5, "provider": "amazon"},
    ).get_json()["jobs"]

    assert [job["provider"] for job in amazon_jobs] == ["amazon"]
    with sqlite3.connect(database) as conn:
        vevor_status = conn.execute(
            "SELECT status FROM supplierMonitorJobs WHERE productId=2"
        ).fetchone()[0]
    assert vevor_status == "queued"


def test_confirmed_observation_is_idempotent_and_applied_by_worker(tmp_path, monkeypatch):
    now = int(time.time())
    database = tmp_path / "monitor.db"
    _seed(database, now)
    monkeypatch.setattr("projects.seller_workspace.services.supplier_monitor.repository.time.time", lambda: now)
    client = _app(database).test_client()
    job = client.post(
        "/api/supplier-monitor/jobs/claim", json={"workerId": "chrome-a", "limit": 1}
    ).get_json()["jobs"][0]
    payload = {
        "ticket": job["ticket"],
        "contractVersion": "1.0",
        "idempotencyKey": "observation-0001",
        "resultState": "CONFIRMED_AVAILABLE",
        "price": 24.99,
        "itemPrice": 20.0,
        "shippingPrice": 4.99,
        "currency": "GBP",
        "quantity": 1,
        "deliveryCountry": "GB",
        "title": "Example product",
        "observedAt": now,
        "evidence": {"priceText": "£24.99", "availabilityText": "In stock"},
    }

    first = client.post(f"/api/supplier-monitor/jobs/{job['id']}/observations", json=payload)
    second = client.post(f"/api/supplier-monitor/jobs/{job['id']}/observations", json=payload)

    assert first.status_code == 201
    assert second.status_code == 200
    assert second.get_json()["created"] is False
    assert process_pending_observations(database=database, now=now, record_history=False) == {
        "applied": 1,
        "failed": 0,
        "processed": 1,
    }
    with sqlite3.connect(database) as conn:
        product = conn.execute(
            "SELECT price, quantity, online, title, updated FROM products WHERE id=1"
        ).fetchone()
        job_status = conn.execute(
            "SELECT status FROM supplierMonitorJobs WHERE id=?", (job["id"],)
        ).fetchone()[0]
    assert product == (24.99, 1, 1, "Example product", now)
    assert job_status == "succeeded"


def test_unconfirmed_result_never_changes_product(tmp_path, monkeypatch):
    now = int(time.time())
    database = tmp_path / "monitor.db"
    _seed(database, now)
    monkeypatch.setattr("projects.seller_workspace.services.supplier_monitor.repository.time.time", lambda: now)
    client = _app(database).test_client()
    job = client.post(
        "/api/supplier-monitor/jobs/claim", json={"workerId": "chrome-a", "limit": 1}
    ).get_json()["jobs"][0]

    response = client.post(
        f"/api/supplier-monitor/jobs/{job['id']}/observations",
        json={
            "ticket": job["ticket"],
            "contractVersion": "1.0",
            "idempotencyKey": "observation-0002",
            "resultState": "CAPTCHA_REQUIRED",
            "price": None,
            "currency": None,
            "quantity": None,
            "observedAt": now,
            "evidence": {"challenge": "captcha"},
            "message": "operator action required",
        },
    )

    assert response.status_code == 201
    assert response.get_json()["observation"]["applyStatus"] == "ignored"
    assert process_pending_observations(database=database, now=now, record_history=False)["processed"] == 0
    with sqlite3.connect(database) as conn:
        product = conn.execute("SELECT price, quantity, updated FROM products WHERE id=1").fetchone()
        job_state = conn.execute(
            """SELECT status,workerId,correlationId,ticketHash,leaseExpiresAt,retryAt
               FROM supplierMonitorJobs WHERE id=?""", (job["id"],)
        ).fetchone()
        audit = conn.execute(
            """
            SELECT action, outcome, detailsJson FROM ebayActivityEvents
            WHERE subjectType='product' AND subjectId='1'
            """
        ).fetchone()
    assert product == (10.0, 1, now - 10800)
    assert job_state == ("needs_action", None, None, None, None, now + 900)
    assert audit[0:2] == ("supplier_scrape_failed", "error")
    assert "CAPTCHA_REQUIRED" in audit[2]

    monkeypatch.setattr("projects.seller_workspace.services.supplier_monitor.repository.time.time", lambda: now + 1801)
    retried = client.post(
        "/api/supplier-monitor/jobs/claim", json={"workerId": "chrome-b", "limit": 1}
    ).get_json()["jobs"][0]
    assert retried["id"] == job["id"]
    assert retried["attemptCount"] == 2
    assert retried["ticket"] != job["ticket"]


def test_wrong_ticket_and_invalid_confirmed_payload_are_rejected(tmp_path, monkeypatch):
    now = int(time.time())
    database = tmp_path / "monitor.db"
    _seed(database, now)
    monkeypatch.setattr("projects.seller_workspace.services.supplier_monitor.repository.time.time", lambda: now)
    client = _app(database).test_client()
    job = client.post(
        "/api/supplier-monitor/jobs/claim", json={"workerId": "chrome-a", "limit": 1}
    ).get_json()["jobs"][0]
    payload = {
        "ticket": "wrong-ticket",
        "contractVersion": "1.0",
        "idempotencyKey": "observation-0003",
        "resultState": "CONFIRMED_AVAILABLE",
        "price": 20,
        "itemPrice": 20,
        "shippingPrice": 0,
        "currency": "GBP",
        "quantity": 1,
        "deliveryCountry": "GB",
        "observedAt": now,
        "evidence": {},
    }
    assert client.post(
        f"/api/supplier-monitor/jobs/{job['id']}/observations", json=payload
    ).status_code == 409

    payload["ticket"] = job["ticket"]
    payload["price"] = None
    assert client.post(
        f"/api/supplier-monitor/jobs/{job['id']}/observations", json=payload
    ).status_code == 422
    with sqlite3.connect(database) as conn:
        rejected = conn.execute(
            "SELECT eventType, errorCode FROM supplierMonitorEvents WHERE jobId=?",
            (job["id"],),
        ).fetchone()
    assert rejected == ("submission_rejected", "INVALID_OBSERVATION")


def test_confirmed_available_rejects_non_binary_quantity(tmp_path, monkeypatch):
    now = int(time.time())
    database = tmp_path / "monitor.db"
    _seed(database, now)
    monkeypatch.setattr("projects.seller_workspace.services.supplier_monitor.repository.time.time", lambda: now)
    client = _app(database).test_client()
    job = client.post(
        "/api/supplier-monitor/jobs/claim", json={"workerId": "chrome-a", "limit": 1}
    ).get_json()["jobs"][0]

    response = client.post(
        f"/api/supplier-monitor/jobs/{job['id']}/observations",
        json={
            "ticket": job["ticket"],
            "contractVersion": "1.0",
            "idempotencyKey": "non-binary-quantity",
            "resultState": "CONFIRMED_AVAILABLE",
            "price": 20,
            "itemPrice": 20,
            "shippingPrice": 0,
            "currency": "GBP",
            "quantity": 42,
            "deliveryCountry": "GB",
            "observedAt": now,
            "evidence": {},
        },
    )

    assert response.status_code == 422
    assert "quantity=1" in response.get_json()["error"]


def test_extension_error_event_is_idempotent_and_auditable(tmp_path, monkeypatch):
    now = int(time.time())
    database = tmp_path / "monitor.db"
    _seed(database, now)
    monkeypatch.setattr("projects.seller_workspace.services.supplier_monitor.repository.time.time", lambda: now)
    client = _app(database).test_client()
    job = client.post(
        "/api/supplier-monitor/jobs/claim",
        json={"workerId": "chrome-a", "limit": 1},
    ).get_json()["jobs"][0]
    payload = {
        "ticket": job["ticket"],
        "eventId": "tab-closed-event-1",
        "eventType": "tab_closed",
        "outcome": "error",
        "errorCode": "OPERATOR_TAB_CLOSED",
        "message": "Supplier tab closed before extraction completed",
        "retryCount": 1,
    }

    created = client.post(
        f"/api/supplier-monitor/jobs/{job['id']}/events", json=payload
    )
    duplicate = client.post(
        f"/api/supplier-monitor/jobs/{job['id']}/events", json=payload
    )

    assert created.status_code == 201
    assert created.get_json()["created"] is True
    assert duplicate.status_code == 200
    assert duplicate.get_json()["created"] is False
    with sqlite3.connect(database) as conn:
        event = conn.execute(
            """SELECT eventType,outcome,errorCode,message
               FROM supplierMonitorEvents WHERE jobId=?""",
            (job["id"],),
        ).fetchone()
    assert event == (
        "tab_closed",
        "error",
        "OPERATOR_TAB_CLOSED",
        "Supplier tab closed before extraction completed",
    )


def test_accepted_observation_marks_transport_incident_recovered(tmp_path, monkeypatch):
    now = int(time.time())
    database = tmp_path / "monitor.db"
    _seed(database, now)
    monkeypatch.setattr("projects.seller_workspace.services.supplier_monitor.repository.time.time", lambda: now)
    client = _app(database).test_client()
    job = client.post(
        "/api/supplier-monitor/jobs/claim",
        json={"workerId": "chrome-a", "limit": 1},
    ).get_json()["jobs"][0]
    incident = {
        "ticket": job["ticket"],
        "eventId": "temporary-http-502",
        "eventType": "heartbeat_failed",
        "outcome": "error",
        "errorCode": "HTTP_502",
        "message": "HTTP 502",
        "retryCount": 1,
    }
    assert client.post(
        f"/api/supplier-monitor/jobs/{job['id']}/events", json=incident
    ).status_code == 201

    observation = {
        "ticket": job["ticket"],
        "contractVersion": "1.0",
        "idempotencyKey": "recovered-observation",
        "resultState": "CONFIRMED_AVAILABLE",
        "price": 20,
        "itemPrice": 20,
        "shippingPrice": 0,
        "currency": "GBP",
        "quantity": 1,
        "deliveryCountry": "GB",
        "observedAt": now,
        "evidence": {},
    }
    assert client.post(
        f"/api/supplier-monitor/jobs/{job['id']}/observations", json=observation
    ).status_code == 201

    with sqlite3.connect(database) as conn:
        events = conn.execute(
            "SELECT eventType,outcome FROM supplierMonitorEvents WHERE jobId=? ORDER BY id",
            (job["id"],),
        ).fetchall()
    assert events == [
        ("heartbeat_failed", "error"),
        ("transport_recovered", "info"),
    ]


def test_network_and_502_project_as_one_transport_incident(tmp_path, monkeypatch):
    now = int(time.time())
    database = tmp_path / "monitor.db"
    _seed(database, now)
    monkeypatch.setattr("projects.seller_workspace.services.supplier_monitor.repository.time.time", lambda: now)
    projected = []
    monkeypatch.setattr(
        "projects.seller_workspace.services.ebay.activity.record_product_scrape_error",
        lambda *args, **kwargs: projected.append(kwargs),
    )
    client = _app(database).test_client()
    job = client.post(
        "/api/supplier-monitor/jobs/claim",
        json={"workerId": "chrome-a", "limit": 1},
    ).get_json()["jobs"][0]

    for suffix, code in (("network", "HTTP_NETWORK"), ("gateway", "HTTP_502")):
        response = client.post(
            f"/api/supplier-monitor/jobs/{job['id']}/events",
            json={
                "ticket": job["ticket"],
                "eventId": f"transport-{suffix}",
                "eventType": "heartbeat_failed",
                "outcome": "error",
                "errorCode": code,
                "message": code,
                "retryCount": 1,
            },
        )
        assert response.status_code == 201

    assert [entry["run_id"] for entry in projected] == [
        f"supplier-monitor-client:{job['id']}:transport",
        f"supplier-monitor-client:{job['id']}:transport",
    ]


def test_extension_event_rejects_invalid_job_ticket(tmp_path, monkeypatch):
    now = int(time.time())
    database = tmp_path / "monitor.db"
    _seed(database, now)
    monkeypatch.setattr("projects.seller_workspace.services.supplier_monitor.repository.time.time", lambda: now)
    client = _app(database).test_client()
    job = client.post(
        "/api/supplier-monitor/jobs/claim",
        json={"workerId": "chrome-a", "limit": 1},
    ).get_json()["jobs"][0]

    response = client.post(
        f"/api/supplier-monitor/jobs/{job['id']}/events",
        json={
            "ticket": "wrong-ticket",
            "eventId": "heartbeat-error-1",
            "eventType": "heartbeat_failed",
            "outcome": "error",
            "errorCode": "HTTP_409",
            "message": "Lease lost",
            "retryCount": 0,
        },
    )

    assert response.status_code == 409


def test_worker_normalizes_legacy_browser_quantity_to_available_flag(tmp_path):
    now = int(time.time())
    database = tmp_path / "monitor.db"
    _seed(database, now)
    with sqlite3.connect(database) as conn:
        conn.execute(
            """INSERT INTO supplierMonitorJobs (
                   productId,shopId,provider,targetCountry,sourceUrl,sourceUpdatedAt,
                   status,created,updated
               ) VALUES (2,11,'vevor','GB','https://www.vevor.co.uk/example',?,'received',?,?)""",
            (now - 10800, now, now),
        )
        job_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        conn.execute(
            """INSERT INTO supplierMonitorObservations (
                   jobId,productId,idempotencyKey,contractVersion,provider,resultState,
                   price,itemPrice,shippingPrice,currency,quantity,deliveryCountry,
                   observedAt,receivedAt,evidenceJson,applyStatus
               ) VALUES (?,2,'legacy-large-stock','1.0','vevor','CONFIRMED_AVAILABLE',
                         49.9,49.9,0,'GBP',4287,'GB',?,?,'{}','pending')""",
            (job_id, now, now),
        )

    result = process_pending_observations(
        database=database, now=now, record_history=False
    )

    assert result == {"applied": 1, "failed": 0, "processed": 1}
    with sqlite3.connect(database) as conn:
        assert conn.execute(
            "SELECT price,quantity FROM products WHERE id=2"
        ).fetchone() == (49.9, 1)


def test_available_result_requires_uk_delivery_and_exact_total_cost(tmp_path, monkeypatch):
    now = int(time.time())
    database = tmp_path / "monitor.db"
    _seed(database, now)
    monkeypatch.setattr("projects.seller_workspace.services.supplier_monitor.repository.time.time", lambda: now)
    client = _app(database).test_client()
    job = client.post(
        "/api/supplier-monitor/jobs/claim", json={"workerId": "chrome-a", "limit": 1}
    ).get_json()["jobs"][0]
    payload = {
        "ticket": job["ticket"],
        "contractVersion": "1.0",
        "idempotencyKey": "destination-mismatch",
        "resultState": "CONFIRMED_AVAILABLE",
        "price": 25.0,
        "itemPrice": 20.0,
        "shippingPrice": 5.0,
        "currency": "GBP",
        "quantity": 1,
        "deliveryCountry": "FR",
        "observedAt": now,
        "evidence": {"deliveryDestination": "France"},
    }
    mismatch = client.post(
        f"/api/supplier-monitor/jobs/{job['id']}/observations", json=payload
    )
    assert mismatch.status_code == 422
    assert "targetCountry" in mismatch.get_json()["error"]

    payload.update(
        idempotencyKey="invalid-total-cost",
        deliveryCountry="GB",
        price=24.0,
    )
    invalid_total = client.post(
        f"/api/supplier-monitor/jobs/{job['id']}/observations", json=payload
    )
    assert invalid_total.status_code == 422
    assert "itemPrice + shippingPrice" in invalid_total.get_json()["error"]


def test_vevor_available_result_requires_storefront_currency(tmp_path, monkeypatch):
    now = int(time.time())
    database = tmp_path / "monitor.db"
    _seed(database, now)
    monkeypatch.setattr("projects.seller_workspace.services.supplier_monitor.repository.time.time", lambda: now)
    client = _app(database).test_client()
    job = client.post(
        "/api/supplier-monitor/jobs/claim",
        json={"workerId": "chrome-vevor", "limit": 1, "provider": "vevor"},
    ).get_json()["jobs"][0]

    response = client.post(
        f"/api/supplier-monitor/jobs/{job['id']}/observations",
        json={
            "ticket": job["ticket"],
            "contractVersion": "1.0",
            "idempotencyKey": "vevor-wrong-currency",
            "resultState": "CONFIRMED_AVAILABLE",
            "price": 20,
            "itemPrice": 20,
            "shippingPrice": 0,
            "currency": "USD",
            "quantity": 1,
            "deliveryCountry": "GB",
            "observedAt": now,
            "evidence": {"storefront": "vevor.co.uk"},
        },
    )

    assert response.status_code == 422
    assert "currency must be GBP" in response.get_json()["error"]


def test_captcha_job_releases_lease_and_requires_a_new_claim_after_cooldown(tmp_path, monkeypatch):
    now = int(time.time())
    database = tmp_path / "monitor.db"
    _seed(database, now)
    monkeypatch.setattr("projects.seller_workspace.services.supplier_monitor.repository.time.time", lambda: now)
    client = _app(database).test_client()
    job = client.post(
        "/api/supplier-monitor/jobs/claim", json={"workerId": "chrome-a", "limit": 1}
    ).get_json()["jobs"][0]
    captcha = {
        "ticket": job["ticket"],
        "contractVersion": "1.0",
        "idempotencyKey": "captcha-observation",
        "resultState": "CAPTCHA_REQUIRED",
        "price": None,
        "currency": None,
        "quantity": None,
        "observedAt": now,
        "evidence": {"challenge": "captcha"},
    }
    assert client.post(
        f"/api/supplier-monitor/jobs/{job['id']}/observations", json=captcha
    ).status_code == 201
    monkeypatch.setattr(
        "projects.seller_workspace.services.supplier_monitor.repository.time.time",
        lambda: now + 60,
    )
    heartbeat = client.post(
        f"/api/supplier-monitor/jobs/{job['id']}/heartbeat",
        json={"ticket": job["ticket"]},
    )
    assert heartbeat.status_code == 409

    confirmed = {
        "ticket": job["ticket"],
        "contractVersion": "1.0",
        "idempotencyKey": "resolved-observation",
        "resultState": "CONFIRMED_AVAILABLE",
        "price": 19.5,
        "itemPrice": 19.5,
        "shippingPrice": 0,
        "currency": "GBP",
        "quantity": 1,
        "deliveryCountry": "GB",
        "observedAt": now + 60,
        "evidence": {"availabilityText": "In stock", "addToCart": True},
    }
    assert client.post(
        f"/api/supplier-monitor/jobs/{job['id']}/observations", json=confirmed
    ).status_code == 409

    monkeypatch.setattr(
        "projects.seller_workspace.services.supplier_monitor.repository.time.time",
        lambda: now + 1801,
    )
    reclaimed = client.post(
        "/api/supplier-monitor/jobs/claim", json={"workerId": "chrome-b", "limit": 1}
    ).get_json()["jobs"][0]
    assert reclaimed["id"] == job["id"]
    assert reclaimed["ticket"] != job["ticket"]
    confirmed["ticket"] = reclaimed["ticket"]
    confirmed["observedAt"] = now + 1801
    assert client.post(
        f"/api/supplier-monitor/jobs/{job['id']}/observations", json=confirmed
    ).status_code == 201
    result = process_pending_observations(database=database, now=now + 1801, record_history=False)
    assert result == {"applied": 1, "failed": 0, "processed": 1}


@pytest.mark.parametrize("provider", ["amazon", "vevor"])
def test_captcha_transition_is_provider_independent(tmp_path, monkeypatch, provider):
    now = int(time.time())
    database = tmp_path / f"monitor-{provider}.db"
    _seed(database, now)
    monkeypatch.setattr(
        "projects.seller_workspace.services.supplier_monitor.repository.time.time",
        lambda: now,
    )
    client = _app(database).test_client()
    job = client.post(
        "/api/supplier-monitor/jobs/claim",
        json={"workerId": f"chrome-{provider}", "limit": 1, "provider": provider},
    ).get_json()["jobs"][0]

    response = client.post(
        f"/api/supplier-monitor/jobs/{job['id']}/observations",
        json={
            "ticket": job["ticket"],
            "contractVersion": "1.0",
            "idempotencyKey": f"captcha-{provider}",
            "resultState": "CAPTCHA_REQUIRED",
            "price": None,
            "currency": None,
            "quantity": None,
            "observedAt": now,
            "evidence": {"challenge": "captcha"},
        },
    )

    assert response.status_code == 201
    with sqlite3.connect(database) as conn:
        assert conn.execute(
            "SELECT status,retryAt,workerId,ticketHash FROM supplierMonitorJobs WHERE id=?",
            (job["id"],),
        ).fetchone() == ("needs_action", now + 900, None, None)
        assert conn.execute(
            "SELECT provider,resultState,applyStatus FROM supplierMonitorObservations WHERE jobId=?",
            (job["id"],),
        ).fetchone() == (provider, "CAPTCHA_REQUIRED", "ignored")


def _captcha_payload(job, key, observed_at):
    return {
        "ticket": job["ticket"],
        "contractVersion": "1.0",
        "idempotencyKey": key,
        "resultState": "CAPTCHA_REQUIRED",
        "price": None,
        "currency": None,
        "quantity": None,
        "observedAt": observed_at,
        "evidence": {"challenge": "confirmed", "captchaConfirmations": 2},
    }


def test_captcha_circuit_is_scoped_to_worker_and_supplier_host(tmp_path, monkeypatch):
    now = int(time.time())
    database = tmp_path / "monitor.db"
    _seed(database, now)
    with sqlite3.connect(database) as conn:
        conn.execute(
            """INSERT INTO products(id,url,price,quantity,online,title,created,updated)
               VALUES (7,'https://www.amazon.co.uk/dp/TWO',10,1,1,'Two',?,?)""",
            (now - 86400, now - 10800),
        )
        conn.execute(
            "INSERT INTO listings(id,shopId,productId,ebayId) VALUES (7,11,7,1007)"
        )
    monkeypatch.setattr(
        "projects.seller_workspace.services.supplier_monitor.repository.time.time",
        lambda: now,
    )
    client = _app(database).test_client()
    first = client.post(
        "/api/supplier-monitor/jobs/claim",
        json={"workerId": "chrome-a", "limit": 1, "provider": "amazon"},
    ).get_json()["jobs"][0]
    assert client.post(
        f"/api/supplier-monitor/jobs/{first['id']}/observations",
        json=_captcha_payload(first, "circuit-first", now),
    ).status_code == 201

    same_worker = client.post(
        "/api/supplier-monitor/jobs/claim",
        json={"workerId": "chrome-a", "limit": 5},
    ).get_json()
    assert all(job["provider"] != "amazon" for job in same_worker["jobs"])
    assert any(job["provider"] == "vevor" for job in same_worker["jobs"])
    assert same_worker["captchaCircuits"][0]["supplierHost"] == "amazon.co.uk"
    assert same_worker["captchaCircuits"][0]["retryAt"] == now + 900

    other_worker = client.post(
        "/api/supplier-monitor/jobs/claim",
        json={"workerId": "chrome-b", "limit": 1, "provider": "amazon"},
    ).get_json()["jobs"]
    assert len(other_worker) == 1
    assert other_worker[0]["captchaProbe"] is False


def test_captcha_probes_are_unique_and_follow_15_30_60_minutes(tmp_path, monkeypatch):
    now = int(time.time())
    clock = {"now": now}
    database = tmp_path / "monitor.db"
    _seed(database, now)
    with sqlite3.connect(database) as conn:
        conn.execute(
            """INSERT INTO products(id,url,price,quantity,online,title,created,updated)
               VALUES (7,'https://www.amazon.co.uk/dp/TWO',10,1,1,'Two',?,?)""",
            (now - 86400, now - 10800),
        )
        conn.execute(
            "INSERT INTO listings(id,shopId,productId,ebayId) VALUES (7,11,7,1007)"
        )
    monkeypatch.setattr(
        "projects.seller_workspace.services.supplier_monitor.repository.time.time",
        lambda: clock["now"],
    )
    client = _app(database).test_client()
    job = client.post(
        "/api/supplier-monitor/jobs/claim",
        json={"workerId": "chrome-probe", "limit": 1, "provider": "amazon"},
    ).get_json()["jobs"][0]

    expected_delays = (900, 1800, 3600)
    for attempt, delay in enumerate(expected_delays, start=1):
        assert client.post(
            f"/api/supplier-monitor/jobs/{job['id']}/observations",
            json=_captcha_payload(job, f"probe-captcha-{attempt}", clock["now"]),
        ).status_code == 201
        with sqlite3.connect(database) as conn:
            circuit = conn.execute(
                """SELECT state,consecutiveCaptchas,retryAt
                   FROM supplierMonitorCaptchaCircuits
                   WHERE workerId='chrome-probe' AND supplierHost='amazon.co.uk'"""
            ).fetchone()
        assert circuit == ("open", attempt, clock["now"] + delay)
        clock["now"] += delay + 1
        probes = client.post(
            "/api/supplier-monitor/jobs/claim",
            json={"workerId": "chrome-probe", "limit": 5, "provider": "amazon"},
        ).get_json()["jobs"]
        assert len(probes) == 1
        assert probes[0]["captchaProbe"] is True
        job = probes[0]

    assert client.post(
        f"/api/supplier-monitor/jobs/{job['id']}/observations",
        json=_captcha_payload(job, "probe-captcha-4", clock["now"]),
    ).status_code == 201
    with sqlite3.connect(database) as conn:
        assert conn.execute(
            """SELECT state,consecutiveCaptchas,retryAt,probeJobId
               FROM supplierMonitorCaptchaCircuits
               WHERE workerId='chrome-probe' AND supplierHost='amazon.co.uk'"""
        ).fetchone() == ("open", 4, None, None)

    resumed = client.post(
        "/api/supplier-monitor/captcha-circuits/resume",
        json={"workerId": "chrome-probe", "supplierHost": "amazon.co.uk"},
    ).get_json()
    assert resumed == {"ok": True, "resumed": True}
    with sqlite3.connect(database) as conn:
        assert conn.execute(
            """SELECT state,consecutiveCaptchas,retryAt
               FROM supplierMonitorCaptchaCircuits
               WHERE workerId='chrome-probe' AND supplierHost='amazon.co.uk'"""
        ).fetchone() == ("closed", 0, None)


def test_healthy_probe_closes_captcha_circuit(tmp_path, monkeypatch):
    now = int(time.time())
    clock = {"now": now}
    database = tmp_path / "monitor.db"
    _seed(database, now)
    monkeypatch.setattr(
        "projects.seller_workspace.services.supplier_monitor.repository.time.time",
        lambda: clock["now"],
    )
    client = _app(database).test_client()
    job = client.post(
        "/api/supplier-monitor/jobs/claim",
        json={"workerId": "chrome-healthy", "limit": 1, "provider": "amazon"},
    ).get_json()["jobs"][0]
    client.post(
        f"/api/supplier-monitor/jobs/{job['id']}/observations",
        json=_captcha_payload(job, "healthy-captcha", now),
    )
    clock["now"] = now + 901
    probe = client.post(
        "/api/supplier-monitor/jobs/claim",
        json={"workerId": "chrome-healthy", "limit": 1, "provider": "amazon"},
    ).get_json()["jobs"][0]
    healthy = {
        "ticket": probe["ticket"],
        "contractVersion": "1.0",
        "idempotencyKey": "healthy-after-captcha",
        "resultState": "CONFIRMED_AVAILABLE",
        "price": 20,
        "itemPrice": 20,
        "shippingPrice": 0,
        "currency": "GBP",
        "quantity": 1,
        "deliveryCountry": "GB",
        "observedAt": clock["now"],
        "evidence": {"availabilityText": "In stock"},
    }
    assert client.post(
        f"/api/supplier-monitor/jobs/{probe['id']}/observations", json=healthy
    ).status_code == 201
    assert client.get(
        "/api/supplier-monitor/captcha-circuits?workerId=chrome-healthy"
    ).get_json()["captchaCircuits"] == []
    with sqlite3.connect(database) as conn:
        conn.execute("PRAGMA foreign_keys=ON")
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_captcha_observation_alert_identifies_extension_client_once(tmp_path, monkeypatch):
    now = int(time.time())
    database = tmp_path / "monitor.db"
    _seed(database, now)
    monkeypatch.setattr("projects.seller_workspace.services.supplier_monitor.repository.time.time", lambda: now)
    alerts = []
    monkeypatch.setattr(
        "projects.seller_workspace.services.supplier_monitor.api.notify_captcha_detected",
        lambda **kwargs: alerts.append(kwargs),
    )
    app = _app(database)
    app.config["CAPTCHA_ALERT_EMAIL_ENABLED"] = True
    client = app.test_client()
    job = client.post(
        "/api/supplier-monitor/jobs/claim",
        json={"workerId": "chrome-alert-worker", "limit": 1},
    ).get_json()["jobs"][0]
    payload = {
        "ticket": job["ticket"],
        "contractVersion": "1.0",
        "idempotencyKey": "captcha-alert-once",
        "resultState": "CAPTCHA_REQUIRED",
        "price": None,
        "currency": None,
        "quantity": None,
        "observedAt": now,
        "evidence": {"challenge": "aws_waf"},
        "message": "Human Verification",
    }
    headers = {
        "Origin": "chrome-extension://abcdefghijklmnop",
        "User-Agent": "Mozilla/5.0 Chrome/140.0",
        "X-Forwarded-For": "198.51.100.24",
    }

    first = client.post(
        f"/api/supplier-monitor/jobs/{job['id']}/observations",
        json=payload,
        headers=headers,
        environ_overrides={"REMOTE_ADDR": "127.0.0.1"},
    )
    duplicate = client.post(
        f"/api/supplier-monitor/jobs/{job['id']}/observations",
        json=payload,
        headers=headers,
        environ_overrides={"REMOTE_ADDR": "127.0.0.1"},
    )

    assert first.status_code == 201
    assert duplicate.status_code == 200
    assert len(alerts) == 1
    assert alerts[0]["source"] == "chrome_supplier_monitor"
    assert alerts[0]["worker_id"] == "chrome-alert-worker"
    assert alerts[0]["client_context"] == {
        "clientIp": "198.51.100.24",
        "proxyPeerIp": "127.0.0.1",
        "userAgent": "Mozilla/5.0 Chrome/140.0",
        "origin": "chrome-extension://abcdefghijklmnop",
    }


def test_destination_alert_keeps_the_catalog_stock_and_carries_the_ship_to_payload(tmp_path, monkeypatch):
    now = int(time.time())
    database = tmp_path / "monitor.db"
    _seed(database, now)
    monkeypatch.setattr("projects.seller_workspace.services.supplier_monitor.repository.time.time", lambda: now)
    alert = enqueue_destination_alert(
        11,
        "https://www.vevor.co.uk/example",
        "CH",
        now=now,
        database=database,
    )
    assert alert["countryCode"] == "CH"
    assert alert["ebayId"] == "1002"
    assert alert["listingUrl"] == "/shops/11/listings?search=1002&from=alerts"
    assert alert["watchLabel"] == "En cours"
    assert alert["availabilityLabel"] == "En attente"
    assert alert["resultLabel"] == "En attente"
    assert 'choisir(".shipping-country", "CH")' in alert["script"]
    assert "zipcode" not in alert["script"]

    client = _app(database).test_client()
    jobs = client.post(
        "/api/supplier-monitor/jobs/claim",
        json={"workerId": "chrome-alert", "limit": 5, "amazonCountry": "GB"},
    ).get_json()["jobs"]
    queued = next(job for job in jobs if job.get("executionPayload"))
    assert queued["executionPayload"] == {
        "type": "vevor-ship-to",
        "countryCode": "CH",
    }
    response = client.post(
        f"/api/supplier-monitor/jobs/{queued['id']}/observations",
        json={
            "ticket": queued["ticket"],
            "contractVersion": "1.0",
            "idempotencyKey": "alert-observation-1",
            "resultState": "CONFIRMED_UNAVAILABLE",
            "quantity": 0,
            "deliveryCountry": "GB",
            "title": "Example product",
            "observedAt": now,
            "evidence": {"availabilityText": "Nicht auf Lager"},
        },
    )
    assert response.status_code == 201
    assert process_pending_observations(database=database, now=now, record_history=False)["applied"] == 0
    with sqlite3.connect(database) as conn:
        product = conn.execute("SELECT price, quantity FROM products WHERE id=2").fetchone()
        status = conn.execute(
            "SELECT status FROM supplierMonitorJobs WHERE id=?",
            (queued["id"],),
        ).fetchone()[0]
    assert product == (10, 1)
    with sqlite3.connect(database) as conn:
        status, retry_at, phase = conn.execute(
            "SELECT status, retryAt, alertPhase FROM supplierMonitorJobs WHERE id=?",
            (queued["id"],),
        ).fetchone()
    assert status == "queued"
    assert retry_at == now + 15 * 60
    assert phase == "active"
    again = client.post(
        "/api/supplier-monitor/jobs/claim",
        json={"workerId": "chrome-alert", "limit": 5, "amazonCountry": "GB"},
    ).get_json()["jobs"]
    assert all(job["id"] != queued["id"] for job in again)

    paused = set_destination_alert_paused(11, queued["id"], True, now=now, database=database)
    assert paused["watchLabel"] == "En pause"
    assert paused["availabilityLabel"] == "Indispo"
    resumed = set_destination_alert_paused(11, queued["id"], False, now=now + 1, database=database)
    assert resumed["watchLabel"] == "En cours"
    try:
        enqueue_destination_alert(
            11, "https://www.vevor.co.uk/example", "CH",
            now=now, database=database,
        )
    except ValueError as exc:
        assert "déjà en cours" in str(exc)
    else:
        raise AssertionError("duplicate destination alert was accepted")
    delete_destination_alert(11, queued["id"], database=database)

    try:
        enqueue_destination_alert(11, "https://www.vevor.it/example", "CH", now=now, database=database)
    except ValueError as exc:
        assert "vevor.de" in str(exc)
    else:
        raise AssertionError("foreign storefront was accepted")


def test_available_destination_alert_sends_the_restock_email_and_stops(tmp_path, monkeypatch):
    now = int(time.time())
    database = tmp_path / "monitor.db"
    _seed(database, now)
    monkeypatch.setattr("projects.seller_workspace.services.supplier_monitor.repository.time.time", lambda: now)
    sent = {}

    def fake_send(shop_id, subject, body, attachment, callback_function=None, callback_function_parameter=None, **kwargs):
        sent["shop_id"] = shop_id
        sent["subject"] = subject
        sent["body"] = body

    monkeypatch.setattr("projects.seller_workspace.services.email.send_email", fake_send)
    enqueue_destination_alert(
        11, "https://www.vevor.co.uk/example", "CH",
        now=now, database=database,
    )
    client = _app(database).test_client()
    jobs = client.post(
        "/api/supplier-monitor/jobs/claim",
        json={"workerId": "chrome-alert", "limit": 5, "amazonCountry": "GB"},
    ).get_json()["jobs"]
    queued = next(job for job in jobs if job.get("executionPayload"))
    response = client.post(
        f"/api/supplier-monitor/jobs/{queued['id']}/observations",
        json={
            "ticket": queued["ticket"],
            "contractVersion": "1.0",
            "idempotencyKey": "alert-available-1",
            "resultState": "CONFIRMED_AVAILABLE",
            "price": 24.99,
            "itemPrice": 20.0,
            "shippingPrice": 4.99,
            "currency": "GBP",
            "quantity": 1,
            "deliveryCountry": "GB",
            "title": "Example product",
            "observedAt": now,
            "evidence": {"availabilityText": "Auf Lager"},
        },
    )
    assert response.status_code == 201
    assert sent["shop_id"] == 11
    assert sent["subject"] == "Produit de nouveau disponible"
    assert "1002" in sent["body"]
    assert process_pending_observations(database=database, now=now, record_history=False)["applied"] == 0
    with sqlite3.connect(database) as conn:
        product = conn.execute("SELECT price, quantity FROM products WHERE id=2").fetchone()
        status, phase, retry_at = conn.execute(
            "SELECT status, alertPhase, retryAt FROM supplierMonitorJobs WHERE id=?",
            (queued["id"],),
        ).fetchone()
    assert product == (10, 1)
    assert (status, phase, retry_at) == ("succeeded", "completed", None)
    again = client.post(
        "/api/supplier-monitor/jobs/claim",
        json={"workerId": "chrome-alert", "limit": 5, "amazonCountry": "GB"},
    ).get_json()["jobs"]
    assert all(job["id"] != queued["id"] for job in again)
