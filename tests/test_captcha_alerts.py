import json
import sqlite3
import time

from projects.seller_workspace.services import captcha_alerts
from projects.seller_workspace.services.captcha_alerts import flush_captcha_recap, notify_captcha_detected


def test_captcha_alert_uses_existing_email_and_activity_audit(tmp_path, monkeypatch):
    monkeypatch.setenv("CAPTCHA_ALERT_ALLOW_DURING_TESTS", "1")
    database = tmp_path / "captcha.db"
    with sqlite3.connect(database) as conn:
        conn.executescript(
            """
            CREATE TABLE shops (id INTEGER PRIMARY KEY);
            CREATE TABLE products (id INTEGER PRIMARY KEY);
            CREATE TABLE listings (
                id INTEGER PRIMARY KEY, shopId INTEGER NOT NULL,
                productId INTEGER NOT NULL, ebayId INTEGER NOT NULL
            );
            INSERT INTO shops(id) VALUES (11);
            INSERT INTO products(id) VALUES (42);
            INSERT INTO listings(id,shopId,productId,ebayId) VALUES (1,11,42,407000000001);
            """
        )
    sent = []
    monkeypatch.setattr(
        "projects.seller_workspace.services.email.send_email",
        lambda *args, **kwargs: sent.append((args, kwargs)),
    )

    result = notify_captcha_detected(
        source="chrome_supplier_monitor",
        provider="vevor",
        source_url="https://www.vevor.co.uk/product-p_010992801449",
        message="Human Verification <challenge>",
        observed_at=int(time.time()),
        product_id=42,
        job_id=9,
        worker_id="chrome-worker",
        client_context={
            "clientIp": "198.51.100.10",
            "proxyPeerIp": "127.0.0.1",
            "userAgent": "Chrome <unsafe>",
            "origin": "chrome-extension://abc",
        },
        incident_key="test-incident",
        database=database,
    )

    assert result["emailSent"] is True
    assert len(sent) == 1
    subject = sent[0][0][1]
    body = sent[0][0][2]
    assert "CAPTCHA VEVOR" in subject
    assert "198.51.100.10" in body
    assert "chrome-worker" in body
    assert "&lt;unsafe&gt;" in body
    assert "<unsafe>" not in body
    with sqlite3.connect(database) as conn:
        event = conn.execute(
            "SELECT action,outcome,detailsJson FROM ebayActivityEvents"
        ).fetchone()
    assert event[0:2] == ("supplier_captcha_detected", "error")
    assert json.loads(event[2])["clientIp"] == "198.51.100.10"

    duplicate = notify_captcha_detected(
        source="chrome_supplier_monitor",
        provider="vevor",
        source_url="https://www.vevor.co.uk/product-p_010992801449",
        message="Human Verification",
        observed_at=int(time.time()),
        product_id=42,
        job_id=10,
        worker_id="chrome-worker",
        client_context={"clientIp": "198.51.100.10"},
        incident_key="another-retry",
        database=database,
    )
    assert duplicate["duplicateSuppressed"] is True
    assert len(sent) == 1
    with sqlite3.connect(database) as conn:
        assert conn.execute("SELECT COUNT(*) FROM ebayActivityEvents").fetchone()[0] == 1


def test_captcha_alert_never_uses_smtp_during_an_ordinary_test(tmp_path, monkeypatch):
    sent = []
    monkeypatch.delenv("CAPTCHA_ALERT_ALLOW_DURING_TESTS", raising=False)
    monkeypatch.setattr(
        "projects.seller_workspace.services.email.send_email",
        lambda *args, **kwargs: sent.append((args, kwargs)),
    )

    result = notify_captcha_detected(
        source="server_scraper",
        provider="amazon",
        source_url="https://www.amazon.co.uk/dp/TEST",
        message="AMAZON_UNCONFIRMED",
        product_id=456,
        database=tmp_path / "captcha.db",
    )

    assert result["emailSent"] is False
    assert result["testDeliverySuppressed"] is True
    assert sent == []


def test_first_captcha_is_immediate_then_new_incidents_are_grouped_every_30_minutes(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("CAPTCHA_ALERT_ALLOW_DURING_TESTS", "1")
    database = tmp_path / "captcha-recap.db"
    with sqlite3.connect(database) as conn:
        conn.executescript(
            """
            CREATE TABLE shops (id INTEGER PRIMARY KEY);
            CREATE TABLE products (id INTEGER PRIMARY KEY);
            CREATE TABLE listings (
                id INTEGER PRIMARY KEY, shopId INTEGER NOT NULL,
                productId INTEGER NOT NULL, ebayId INTEGER NOT NULL
            );
            INSERT INTO shops(id) VALUES (1);
            """
        )
    clock = [10_000]
    monkeypatch.setattr(captcha_alerts.time, "time", lambda: clock[0])
    sent = []
    monkeypatch.setattr(
        "projects.seller_workspace.services.email.send_email",
        lambda *args, **kwargs: sent.append((args, kwargs)),
    )

    first = notify_captcha_detected(
        source="chrome_listing_capture",
        provider="vevor",
        source_url="https://www.vevor.de/first-p_000000000001",
        message="CAPTCHA first",
        observed_at=clock[0],
        shop_id=1,
        incident_key="first",
        database=database,
    )
    assert first["emailSent"] is True
    assert first["emailDeliveryKind"] == "immediate"
    assert len(sent) == 1

    clock[0] += 60
    second = notify_captcha_detected(
        source="chrome_supplier_monitor",
        provider="vevor",
        source_url="https://www.vevor.de/second-p_000000000002",
        message="CAPTCHA second",
        observed_at=clock[0],
        shop_id=1,
        incident_key="second",
        database=database,
    )
    clock[0] += 60
    third = notify_captcha_detected(
        source="server_scraper",
        provider="amazon",
        source_url="https://www.amazon.co.uk/dp/THIRD",
        message="CAPTCHA third",
        observed_at=clock[0],
        shop_id=1,
        incident_key="third",
        database=database,
    )
    assert second["recapQueued"] is True
    assert third["recapQueued"] is True
    assert len(sent) == 1

    clock[0] = 11_799
    early = flush_captcha_recap(database=database, now=clock[0])
    assert early == {"sent": False, "kind": None, "pending": 2}
    assert len(sent) == 1

    clock[0] = 11_800
    recap = flush_captcha_recap(database=database, now=clock[0])
    assert recap == {"sent": True, "kind": "recap", "pending": 2}
    assert len(sent) == 2
    assert "récapitulatif 2 détection(s)" in sent[1][0][1]
    assert "CAPTCHA second" in sent[1][0][2]
    assert "CAPTCHA third" in sent[1][0][2]
    assert "vevor.de" in sent[1][0][2]
    assert "amazon.co.uk" in sent[1][0][2]
    assert "<th>Domaine</th>" in sent[1][0][2]

    clock[0] += 1_800
    empty = flush_captcha_recap(database=database, now=clock[0])
    assert empty == {"sent": False, "kind": None, "pending": 0}
    assert len(sent) == 2


def test_recap_cron_bootstraps_legacy_audit_without_replaying_email(tmp_path, monkeypatch):
    monkeypatch.setenv("CAPTCHA_ALERT_ALLOW_DURING_TESTS", "1")
    database = tmp_path / "captcha-bootstrap.db"
    with sqlite3.connect(database) as conn:
        conn.executescript("CREATE TABLE shops (id INTEGER PRIMARY KEY); INSERT INTO shops VALUES (1);")
    captcha_alerts._record_activity(
        [1],
        {
            "captcha": True,
            "provider": "vevor",
            "detectionSource": "chrome_listing_capture",
            "url": "https://www.vevor.de/legacy-p_000000000003",
            "incidentKey": "legacy",
        },
        20_000,
        "legacy-dedupe",
        database,
    )
    sent = []
    monkeypatch.setattr(
        "projects.seller_workspace.services.email.send_email",
        lambda *args, **kwargs: sent.append((args, kwargs)),
    )

    result = flush_captcha_recap(database=database, now=21_000)

    assert result == {"sent": False, "kind": "bootstrap", "pending": 0}
    assert sent == []
