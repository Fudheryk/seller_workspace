import hashlib
import sqlite3

from flask import Flask

import projects.seller_workspace.services.ebay.deletion as ED

TOKEN = "verification-token-with-at-least-32-chars"
ENDPOINT = "https://w3line.pro:2590/eb/adne"


def make_app(monkeypatch, tmp_path):
    database = tmp_path / "database.db"
    monkeypatch.setattr(ED, "DATABASE", str(database))
    monkeypatch.setenv("EBAY_MARKETPLACE_DELETION_VERIFICATION_TOKEN", TOKEN)
    monkeypatch.setenv("EBAY_MARKETPLACE_DELETION_ENDPOINT", ENDPOINT)
    app = Flask(__name__)
    ED.init_app(app)
    return app, database


def notification_payload(notification_id="notification-1"):
    return {
        "metadata": {"topic": "MARKETPLACE_ACCOUNT_DELETION", "schemaVersion": "1.0"},
        "notification": {
            "notificationId": notification_id,
            "eventDate": "2026-08-25T10:00:00.000Z",
            "publishDate": "2026-08-25T10:00:01.000Z",
            "publishAttemptCount": 1,
            "data": {"username": "buyer", "userId": "user-1", "eiasToken": "legacy-token"},
        },
    }


def test_challenge_returns_required_sha256_json(monkeypatch, tmp_path):
    app, _database = make_app(monkeypatch, tmp_path)

    response = app.test_client().get("/eb/adne?challenge_code=challenge-123")

    expected = hashlib.sha256(f"challenge-123{TOKEN}{ENDPOINT}".encode()).hexdigest()
    assert response.status_code == 200
    assert response.content_type == "application/json"
    assert response.get_json() == {"challengeResponse": expected}


def test_challenge_requires_code_and_valid_configuration(monkeypatch, tmp_path):
    app, _database = make_app(monkeypatch, tmp_path)
    client = app.test_client()

    assert client.get("/eb/adne").status_code == 400
    monkeypatch.setenv("EBAY_MARKETPLACE_DELETION_VERIFICATION_TOKEN", "too-short")
    assert client.get("/eb/adne?challenge_code=value").status_code == 503


def test_post_acknowledges_and_records_only_hashed_user_identifiers(monkeypatch, tmp_path):
    app, database = make_app(monkeypatch, tmp_path)
    payload = notification_payload()

    response = app.test_client().post(
        "/eb/adne",
        json=payload,
        headers={"X-EBAY-SIGNATURE": "signature"},
    )

    assert response.status_code == 204
    with sqlite3.connect(database) as conn:
        row = conn.execute("""
            SELECT notificationId, userIdHash, usernameHash, eiasTokenHash, signaturePresent
            FROM ebayAccountDeletionNotifications
            """).fetchone()
    assert row == (
        "notification-1",
        hashlib.sha256(b"user-1").hexdigest(),
        hashlib.sha256(b"buyer").hexdigest(),
        hashlib.sha256(b"legacy-token").hexdigest(),
        1,
    )


def test_post_is_idempotent_for_ebay_retries(monkeypatch, tmp_path):
    app, database = make_app(monkeypatch, tmp_path)
    client = app.test_client()
    payload = notification_payload()

    assert client.post("/eb/adne", json=payload).status_code == 204
    assert client.post("/eb/adne", json=payload).status_code == 204
    with sqlite3.connect(database) as conn:
        assert conn.execute("SELECT COUNT(*) FROM ebayAccountDeletionNotifications").fetchone() == (1,)


def test_post_rejects_malformed_or_unrelated_notifications(monkeypatch, tmp_path):
    app, _database = make_app(monkeypatch, tmp_path)
    client = app.test_client()

    assert client.post("/eb/adne", data="not-json", content_type="text/plain").status_code == 400
    payload = notification_payload()
    payload["metadata"]["topic"] = "OTHER_TOPIC"
    assert client.post("/eb/adne", json=payload).status_code == 400
