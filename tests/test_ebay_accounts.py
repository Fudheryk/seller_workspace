import sqlite3
import time

from cryptography.fernet import Fernet

import projects.seller_workspace.services.ebay.accounts as EA
from projects.seller_workspace.tests.sqlite_test_support import ensure_core_parent_tables


class FakeResponse:
    def raise_for_status(self):
        return None

    def json(self):
        return {"access_token": "refreshed-access", "expires_in": 7200}


class FakeSession:
    def __init__(self):
        self.calls = []

    def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return FakeResponse()


def configure(monkeypatch):
    monkeypatch.setenv("EBAY_TOKEN_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    monkeypatch.setenv("EBAY_CLIENT_ID", "client")
    monkeypatch.setenv("EBAY_CLIENT_SECRET", "secret")
    monkeypatch.setenv("EBAY_RUNAME", "ru-name")


def token_payload():
    return {
        "access_token": "initial-access",
        "expires_in": 7200,
        "refresh_token": "long-refresh-token",
        "refresh_token_expires_in": 47304000,
    }


def test_oauth_state_is_one_time_and_expires(tmp_path):
    database = str(tmp_path / "database.db")
    ensure_core_parent_tables(database, shop_ids=(1, 11, 12))
    EA.create_oauth_state(11, "state", int(time.time()) + 60, database)

    assert EA.consume_oauth_state("state", database) == 11
    assert EA.consume_oauth_state("state", database) is None

    EA.create_oauth_state(12, "expired", int(time.time()) - 1, database)
    assert EA.consume_oauth_state("expired", database) is None


def test_connection_encrypts_tokens_and_starts_in_read_only_api_mode(tmp_path, monkeypatch):
    configure(monkeypatch)
    database = str(tmp_path / "database.db")
    ensure_core_parent_tables(database, shop_ids=(1, 11, 12))

    account_id = EA.save_oauth_connection(
        11,
        "production",
        3,
        "EBAY_GB",
        "seller-name",
        "stable-eias-token",
        token_payload(),
        ("scope",),
        database,
    )

    connection = EA.get_shop_connection(11, database)
    assert connection.account_id == account_id
    assert connection.enabled is False
    assert connection.update_mode == "dry_run"
    assert EA.decrypt_secret(connection.access_token_encrypted) == "initial-access"
    with sqlite3.connect(database) as conn:
        stored = conn.execute(
            "SELECT userIdEncrypted, refreshTokenEncrypted FROM ebayAccounts WHERE id = ?", (account_id,)
        ).fetchone()
    assert "seller-name" not in stored
    assert "long-refresh-token" not in stored


def test_connected_shop_can_be_activated_and_returned_to_csv(tmp_path, monkeypatch):
    configure(monkeypatch)
    database = str(tmp_path / "database.db")
    ensure_core_parent_tables(database, shop_ids=(1, 11, 12))
    EA.save_oauth_connection(
        11,
        "production",
        3,
        "EBAY_GB",
        "seller-name",
        "stable-eias-token",
        token_payload(),
        ("scope",),
        database,
    )

    EA.configure_shop_api(11, True, "api", 500, True, database)
    connection = EA.get_shop_connection(11, database)
    assert connection.enabled is True
    assert connection.update_mode == "api"
    assert connection.max_updates_per_run == 500
    assert connection.allow_zero_quantity is True

    EA.configure_shop_api(11, False, "csv", 500, False, database)
    connection = EA.get_shop_connection(11, database)
    assert connection.enabled is False
    assert connection.update_mode == "csv"
    assert connection.allow_zero_quantity is False


def test_access_token_cache_and_forced_refresh_are_persisted(tmp_path, monkeypatch):
    configure(monkeypatch)
    database = str(tmp_path / "database.db")
    ensure_core_parent_tables(database, shop_ids=(1, 11, 12))
    EA.save_oauth_connection(
        11,
        "production",
        3,
        "EBAY_GB",
        "seller-name",
        "stable-eias-token",
        token_payload(),
        ("scope-a", "scope-b"),
        database,
    )
    session = FakeSession()

    assert EA.get_valid_access_token(11, session=session, database=database) == "initial-access"
    assert session.calls == []
    assert EA.get_valid_access_token(11, force_refresh=True, session=session, database=database) == "refreshed-access"
    assert session.calls[0][1]["data"]["scope"] == "scope-a scope-b"
    assert EA.get_valid_access_token(11, session=session, database=database) == "refreshed-access"


def test_account_deletion_removes_only_matching_connection(tmp_path, monkeypatch):
    configure(monkeypatch)
    database = str(tmp_path / "database.db")
    ensure_core_parent_tables(database, shop_ids=(1, 11, 12))
    EA.save_oauth_connection(
        11,
        "production",
        3,
        "EBAY_GB",
        "seller-name",
        "stable-eias-token",
        token_payload(),
        ("scope",),
        database,
    )

    assert EA.delete_account_for_notification("other", database) == 0
    assert EA.get_shop_connection(11, database) is not None
    assert EA.delete_account_for_notification("stable-eias-token", database) == 1
    assert EA.get_shop_connection(11, database) is None


def test_sync_run_records_only_technical_outcome(tmp_path):
    database = str(tmp_path / "database.db")
    ensure_core_parent_tables(database, shop_ids=(1, 11, 12))
    EA.initialize_ebay_account_tables(database)
    with EA.connect_database(database) as conn:
        conn.execute(
            """
            INSERT INTO ebayAccounts (
                id,
                environment,
                identityHash,
                refreshTokenEncrypted,
                scopes
            ) VALUES (?, ?, ?, ?, ?)
            """,
            (
                99,
                "production",
                "test-account-99",
                "encrypted-refresh-token",
                "https://api.ebay.com/oauth/api_scope",
            ),
        )

    run_id = EA.start_sync_run(1, 99, "api", 4, database, origin="manual_sync")
    EA.finish_sync_run(run_id, "completed", 3, 1, database=database)

    with sqlite3.connect(database) as conn:
        row = conn.execute(
            "SELECT mode, origin, status, requestedCount, updatedCount, failedCount, errorSummary FROM ebaySyncRuns"
        ).fetchone()
    assert row == ("api", "manual_sync", "completed", 4, 3, 1, None)
