import hashlib
import os
import re
import time

from flask import jsonify, request

from projects.seller_workspace.core.database import DATABASE, connect_database, sqlite3
from projects.seller_workspace.core.logging import LogLevel, console
from projects.seller_workspace.services.ebay.accounts import delete_account_for_notification

DEFAULT_ENDPOINT = "https://w3line.pro/eb/adne"
TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9_-]{32,80}$")
TOPIC = "MARKETPLACE_ACCOUNT_DELETION"


def get_verification_token() -> str:
    return os.getenv("EBAY_MARKETPLACE_DELETION_VERIFICATION_TOKEN", "")


def get_notification_endpoint() -> str:
    return os.getenv("EBAY_MARKETPLACE_DELETION_ENDPOINT", DEFAULT_ENDPOINT)


def validate_configuration(token: str, endpoint: str) -> None:
    if not TOKEN_PATTERN.fullmatch(token):
        raise ValueError("eBay deletion verification token must contain 32-80 alphanumeric, '_' or '-' characters")
    if not endpoint.startswith("https://"):
        raise ValueError("eBay deletion notification endpoint must use HTTPS")


def challenge_response(challenge_code: str, token: str, endpoint: str) -> str:
    validate_configuration(token, endpoint)
    value = f"{challenge_code}{token}{endpoint}".encode("utf-8")
    return hashlib.sha256(value).hexdigest()


def _hash_optional(value) -> str | None:
    if value is None or value == "":
        return None
    return hashlib.sha256(str(value).encode("utf-8")).hexdigest()


def _initialize_table(conn) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS ebayAccountDeletionNotifications (
            notificationId TEXT PRIMARY KEY,
            eventDate TEXT,
            received INTEGER NOT NULL,
            userIdHash TEXT,
            usernameHash TEXT,
            eiasTokenHash TEXT,
            payloadHash TEXT NOT NULL,
            signaturePresent INTEGER NOT NULL DEFAULT 0
        )
        """)


def record_notification(payload: dict, raw_payload: bytes, signature_present: bool) -> bool:
    notification = payload["notification"]
    data = notification["data"]
    with connect_database(DATABASE) as conn:
        _initialize_table(conn)
        cursor = conn.execute(
            """
            INSERT OR IGNORE INTO ebayAccountDeletionNotifications (
                notificationId,
                eventDate,
                received,
                userIdHash,
                usernameHash,
                eiasTokenHash,
                payloadHash,
                signaturePresent
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                notification["notificationId"],
                notification.get("eventDate"),
                int(time.time()),
                _hash_optional(data.get("userId")),
                _hash_optional(data.get("username")),
                _hash_optional(data.get("eiasToken")),
                hashlib.sha256(raw_payload).hexdigest(),
                int(signature_present),
            ),
        )
        return cursor.rowcount == 1


def validate_notification(payload) -> str | None:
    if not isinstance(payload, dict):
        return "JSON object required"
    metadata = payload.get("metadata")
    notification = payload.get("notification")
    if not isinstance(metadata, dict) or metadata.get("topic") != TOPIC:
        return f"metadata.topic must be {TOPIC}"
    if not isinstance(notification, dict):
        return "notification object required"
    notification_id = notification.get("notificationId")
    if not isinstance(notification_id, str) or not notification_id or len(notification_id) > 200:
        return "valid notification.notificationId required"
    if not isinstance(notification.get("data"), dict):
        return "notification.data object required"
    return None


def init_app(app) -> None:
    @app.get("/eb/adne")
    def ebay_account_deletion_challenge():
        challenge_code = request.args.get("challenge_code", "")
        if not challenge_code:
            return jsonify({"error": "challenge_code is required"}), 400
        try:
            response_hash = challenge_response(
                challenge_code,
                get_verification_token(),
                get_notification_endpoint(),
            )
        except ValueError as exc:
            console(LogLevel.ERROR, f"eBay deletion endpoint is not configured: {exc}")
            return jsonify({"error": "endpoint is not configured"}), 503
        return jsonify({"challengeResponse": response_hash}), 200

    @app.post("/eb/adne")
    def ebay_account_deletion_notification():
        raw_payload = request.get_data(cache=True)
        payload = request.get_json(silent=True)
        validation_error = validate_notification(payload)
        if validation_error:
            return jsonify({"error": validation_error}), 400
        created = record_notification(payload, raw_payload, bool(request.headers.get("X-EBAY-SIGNATURE")))
        notification_id = payload["notification"]["notificationId"]
        removed_accounts = delete_account_for_notification(
            payload["notification"]["data"].get("eiasToken"),
            database=DATABASE,
        )
        action = "received" if created else "already acknowledged"
        console(LogLevel.INFO, f"eBay account deletion notification {action}: {notification_id}")
        if removed_accounts:
            console(LogLevel.INFO, f"Deleted {removed_accounts} local eBay account connection(s)")
        return "", 204
