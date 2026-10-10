from __future__ import annotations

import hashlib
import secrets
import time
from dataclasses import dataclass
from pathlib import Path

from werkzeug.security import check_password_hash, generate_password_hash

from projects.seller_workspace.core.database import DATABASE, sqlite3

DEFAULT_SESSION_TTL_SECONDS = 7 * 24 * 60 * 60
MIN_PASSWORD_LENGTH = 10
MAX_PASSWORD_LENGTH = 512

WEB_AUTH_SCHEMA = """
CREATE TABLE IF NOT EXISTS webUsers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT NOT NULL UNIQUE,
    passwordHash TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active'
        CHECK(status IN ('active', 'disabled')),
    lastLoginAt INTEGER,
    created INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    updated INTEGER NOT NULL DEFAULT (strftime('%s', 'now'))
);

CREATE TABLE IF NOT EXISTS webUserShops (
    userId INTEGER NOT NULL,
    shopId INTEGER NOT NULL,
    created INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    PRIMARY KEY(userId, shopId),
    FOREIGN KEY(userId) REFERENCES webUsers(id),
    FOREIGN KEY(shopId) REFERENCES shops(id)
);

CREATE TABLE IF NOT EXISTS webSessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    userId INTEGER NOT NULL,
    tokenHash TEXT NOT NULL UNIQUE,
    expiresAt INTEGER NOT NULL,
    revokedAt INTEGER,
    created INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    FOREIGN KEY(userId) REFERENCES webUsers(id)
);

CREATE INDEX IF NOT EXISTS idx_webSessions_active
    ON webSessions(tokenHash, expiresAt, revokedAt);
"""


class WebAuthError(ValueError):
    pass


@dataclass(frozen=True)
class WebUser:
    user_id: int
    email: str
    shop_ids: tuple[int, ...]

    def to_dict(self) -> dict:
        return {
            "userId": self.user_id,
            "email": self.email,
            "shopIds": list(self.shop_ids),
        }


@dataclass(frozen=True)
class CreatedWebSession:
    token: str
    user: WebUser
    expires_at: int


@dataclass(frozen=True)
class PasswordResetResult:
    user: WebUser
    sessions_revoked: int


def initialize_web_auth_schema(database: str | Path = DATABASE) -> None:
    with sqlite3.connect(database) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.executescript(WEB_AUTH_SCHEMA)


def create_web_user(
    email: str,
    password: str,
    shop_ids,
    *,
    database: str | Path = DATABASE,
) -> WebUser:
    normalized_email = _normalize_email(email)
    _validate_password(password)
    normalized_shop_ids = tuple(sorted({int(shop_id) for shop_id in shop_ids}))
    if not normalized_shop_ids or any(shop_id <= 0 for shop_id in normalized_shop_ids):
        raise WebAuthError("at least one positive shop ID is required")
    initialize_web_auth_schema(database)
    with sqlite3.connect(database) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        placeholders = ",".join("?" for _ in normalized_shop_ids)
        existing_shops = {
            int(row[0])
            for row in conn.execute(
                f"SELECT id FROM shops WHERE id IN ({placeholders})",
                normalized_shop_ids,
            ).fetchall()
        }
        missing = sorted(set(normalized_shop_ids) - existing_shops)
        if missing:
            raise WebAuthError(f"unknown shop IDs: {', '.join(map(str, missing))}")
        try:
            cursor = conn.execute(
                "INSERT INTO webUsers (email, passwordHash) VALUES (?, ?)",
                (normalized_email, generate_password_hash(password)),
            )
        except sqlite3.IntegrityError as exc:
            raise WebAuthError("a web user already exists for this email") from exc
        user_id = int(cursor.lastrowid)
        conn.executemany(
            "INSERT INTO webUserShops (userId, shopId) VALUES (?, ?)",
            ((user_id, shop_id) for shop_id in normalized_shop_ids),
        )
    user = get_web_user_by_email(normalized_email, database=database)
    if user is None:
        raise WebAuthError("unable to reload the created web user")
    return user


def authenticate_web_user(
    email: str,
    password: str,
    *,
    now: int | None = None,
    ttl_seconds: int = DEFAULT_SESSION_TTL_SECONDS,
    database: str | Path = DATABASE,
) -> CreatedWebSession | None:
    normalized_email = _normalize_email(email)
    if not isinstance(password, str) or len(password) > MAX_PASSWORD_LENGTH:
        return None
    if ttl_seconds < 300:
        raise WebAuthError("session TTL must be at least 300 seconds")
    initialize_web_auth_schema(database)
    current_time = int(time.time()) if now is None else int(now)
    with sqlite3.connect(database) as conn:
        row = conn.execute(
            "SELECT id, passwordHash, status FROM webUsers WHERE email = ?",
            (normalized_email,),
        ).fetchone()
        if row is None or str(row[2]) != "active" or not check_password_hash(str(row[1]), password):
            return None
        user_id = int(row[0])
        token = secrets.token_urlsafe(32)
        expires_at = current_time + int(ttl_seconds)
        conn.execute(
            "INSERT INTO webSessions (userId, tokenHash, expiresAt) VALUES (?, ?, ?)",
            (user_id, _token_hash(token), expires_at),
        )
        conn.execute(
            "UPDATE webUsers SET lastLoginAt=?, updated=? WHERE id=?",
            (current_time, current_time, user_id),
        )
    user = get_web_user(user_id, database=database)
    if user is None:
        raise WebAuthError("unable to reload the authenticated web user")
    return CreatedWebSession(token, user, expires_at)


def get_authenticated_web_user(
    token: str | None,
    *,
    now: int | None = None,
    database: str | Path = DATABASE,
) -> WebUser | None:
    if not isinstance(token, str) or not token:
        return None
    current_time = int(time.time()) if now is None else int(now)
    initialize_web_auth_schema(database)
    with sqlite3.connect(database) as conn:
        row = conn.execute(
            """
            SELECT user.id
            FROM webSessions session
            JOIN webUsers user ON user.id = session.userId
            WHERE session.tokenHash = ?
              AND session.revokedAt IS NULL
              AND session.expiresAt > ?
              AND user.status = 'active'
            LIMIT 1
            """,
            (_token_hash(token), current_time),
        ).fetchone()
    return get_web_user(int(row[0]), database=database) if row else None


def revoke_web_session(
    token: str | None,
    *,
    revoked_at: int | None = None,
    database: str | Path = DATABASE,
) -> bool:
    if not isinstance(token, str) or not token:
        return False
    initialize_web_auth_schema(database)
    timestamp = int(time.time()) if revoked_at is None else int(revoked_at)
    with sqlite3.connect(database) as conn:
        cursor = conn.execute(
            """
            UPDATE webSessions SET revokedAt = ?
            WHERE tokenHash = ? AND revokedAt IS NULL
            """,
            (timestamp, _token_hash(token)),
        )
    return cursor.rowcount == 1


def reset_web_user_password(
    email: str,
    password: str,
    *,
    reset_at: int | None = None,
    database: str | Path = DATABASE,
) -> PasswordResetResult:
    """Replace one password hash and revoke every active web session."""

    normalized_email = _normalize_email(email)
    _validate_password(password)
    initialize_web_auth_schema(database)
    timestamp = int(time.time()) if reset_at is None else int(reset_at)
    with sqlite3.connect(database) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT id, status FROM webUsers WHERE email=?",
            (normalized_email,),
        ).fetchone()
        if row is None or str(row[1]) != "active":
            raise WebAuthError("active web user not found")
        user_id = int(row[0])
        conn.execute(
            "UPDATE webUsers SET passwordHash=?, updated=? WHERE id=?",
            (generate_password_hash(password), timestamp, user_id),
        )
        revoked = conn.execute(
            "UPDATE webSessions SET revokedAt=? WHERE userId=? AND revokedAt IS NULL",
            (timestamp, user_id),
        ).rowcount
    user = get_web_user(user_id, database=database)
    if user is None:
        raise WebAuthError("unable to reload the web user after password reset")
    return PasswordResetResult(user, int(revoked))


def web_user_can_access_shop(user: WebUser, shop_id: int) -> bool:
    return int(shop_id) in user.shop_ids


def get_web_user(user_id: int, *, database: str | Path = DATABASE) -> WebUser | None:
    initialize_web_auth_schema(database)
    with sqlite3.connect(database) as conn:
        row = conn.execute(
            "SELECT id, email FROM webUsers WHERE id=? AND status='active'",
            (int(user_id),),
        ).fetchone()
        if row is None:
            return None
        shop_ids = tuple(
            int(value[0])
            for value in conn.execute(
                "SELECT shopId FROM webUserShops WHERE userId=? ORDER BY shopId",
                (int(user_id),),
            ).fetchall()
        )
    return WebUser(int(row[0]), str(row[1]), shop_ids)


def get_web_user_by_email(email: str, *, database: str | Path = DATABASE) -> WebUser | None:
    normalized_email = _normalize_email(email)
    initialize_web_auth_schema(database)
    with sqlite3.connect(database) as conn:
        row = conn.execute(
            "SELECT id FROM webUsers WHERE email=? AND status='active'",
            (normalized_email,),
        ).fetchone()
    return get_web_user(int(row[0]), database=database) if row else None


def _normalize_email(value: str) -> str:
    email = str(value or "").strip().casefold()
    if not email or "@" not in email or len(email) > 254:
        raise WebAuthError("a valid email is required")
    return email


def _validate_password(value: str) -> None:
    if not isinstance(value, str) or not MIN_PASSWORD_LENGTH <= len(value) <= MAX_PASSWORD_LENGTH:
        raise WebAuthError(
            f"password length must be between {MIN_PASSWORD_LENGTH} and {MAX_PASSWORD_LENGTH} characters"
        )


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()
