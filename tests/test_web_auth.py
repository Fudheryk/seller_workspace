import sqlite3

from projects.seller_workspace.services.web_auth import (
    WebAuthError,
    authenticate_web_user,
    create_web_user,
    get_authenticated_web_user,
    reset_web_user_password,
    revoke_web_session,
    web_user_can_access_shop,
)


def _database(tmp_path):
    database = tmp_path / "web-auth.db"
    with sqlite3.connect(database) as conn:
        conn.executescript("""
            CREATE TABLE shops (id INTEGER PRIMARY KEY);
            INSERT INTO shops VALUES (1), (11), (99);
            """)
    return database


def test_web_user_can_own_multiple_shops_and_password_is_hashed(tmp_path):
    database = _database(tmp_path)

    user = create_web_user(" Seller@Example.COM ", "a-long-test-password", [11, 1, 11], database=database)

    assert user.email == "seller@example.com"
    assert user.shop_ids == (1, 11)
    assert web_user_can_access_shop(user, 1) is True
    assert web_user_can_access_shop(user, 99) is False
    with sqlite3.connect(database) as conn:
        stored = conn.execute("SELECT passwordHash FROM webUsers").fetchone()[0]
    assert stored != "a-long-test-password"
    assert "a-long-test-password" not in stored


def test_authentication_session_can_be_revoked_without_changing_shops(tmp_path):
    database = _database(tmp_path)
    create_web_user("seller@example.com", "a-long-test-password", [1, 11], database=database)

    session = authenticate_web_user(
        "seller@example.com",
        "a-long-test-password",
        now=1000,
        ttl_seconds=600,
        database=database,
    )

    assert session is not None
    assert get_authenticated_web_user(session.token, now=1500, database=database) == session.user
    assert get_authenticated_web_user(session.token, now=1600, database=database) is None
    assert revoke_web_session(session.token, revoked_at=1200, database=database) is True
    assert get_authenticated_web_user(session.token, now=1300, database=database) is None
    with sqlite3.connect(database) as conn:
        assert conn.execute("SELECT COUNT(*) FROM shops").fetchone()[0] == 3


def test_invalid_credentials_and_unknown_shops_are_rejected(tmp_path):
    database = _database(tmp_path)
    create_web_user("seller@example.com", "a-long-test-password", [1], database=database)

    assert authenticate_web_user("seller@example.com", "wrong-password", database=database) is None
    try:
        create_web_user("other@example.com", "a-long-test-password", [404], database=database)
    except WebAuthError as exc:
        assert "unknown shop IDs" in str(exc)
    else:
        raise AssertionError("unknown shop must be rejected")


def test_raw_session_token_is_never_stored(tmp_path):
    database = _database(tmp_path)
    create_web_user("seller@example.com", "a-long-test-password", [1], database=database)
    session = authenticate_web_user("seller@example.com", "a-long-test-password", database=database)

    with sqlite3.connect(database) as conn:
        stored_hash = conn.execute("SELECT tokenHash FROM webSessions").fetchone()[0]
    assert session is not None
    assert stored_hash != session.token
    assert session.token not in stored_hash


def test_password_reset_revokes_sessions_without_changing_shop_access(tmp_path):
    database = _database(tmp_path)
    create_web_user("seller@example.com", "old-test-password", [1, 11], database=database)
    session = authenticate_web_user("seller@example.com", "old-test-password", database=database)

    result = reset_web_user_password(
        "seller@example.com",
        "new-test-password",
        reset_at=2000,
        database=database,
    )

    assert result.sessions_revoked == 1
    assert result.user.shop_ids == (1, 11)
    assert get_authenticated_web_user(session.token, now=2001, database=database) is None
    assert authenticate_web_user("seller@example.com", "old-test-password", database=database) is None
    assert authenticate_web_user("seller@example.com", "new-test-password", database=database) is not None
