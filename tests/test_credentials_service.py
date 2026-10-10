import json
from unittest.mock import Mock

import projects.seller_workspace.services.credentials as CS


def test_fetch_shop_credentials_operation_reads_json():
    cursor = Mock()
    cursor.fetchone.return_value = (json.dumps({"project_id": "p"}),)

    assert CS.fetch_shop_credentials_operation(cursor, 7) == {"project_id": "p"}
    cursor.execute.assert_called_once_with("SELECT credentials FROM shopCredentials WHERE shopId = ?", (7,))


def test_fetch_shop_credentials_operation_raises_when_missing():
    cursor = Mock()
    cursor.fetchone.return_value = None

    try:
        CS.fetch_shop_credentials_operation(cursor, 7)
    except Exception as exc:
        assert "No credentials found" in str(exc)
    else:
        raise AssertionError("expected exception")


def test_get_shop_credentials_builds_service_account(monkeypatch):
    monkeypatch.setattr(CS, "console", lambda *args, **kwargs: None)
    conn = Mock()
    monkeypatch.setattr(CS.sqlite3, "connect", Mock(return_value=conn))
    monkeypatch.setattr(CS, "retry_operation", Mock(return_value={"project_id": "p"}))
    monkeypatch.setattr(CS.ServiceAccountCredentials, "from_service_account_info", Mock(return_value="creds"))

    assert CS.get_shop_credentials(7) == "creds"
    CS.ServiceAccountCredentials.from_service_account_info.assert_called_once_with(
        {"project_id": "p"},
        scopes=CS.SCOPES,
    )
    conn.close.assert_called_once()


def test_get_shop_credentials_returns_none_on_database_error(monkeypatch):
    monkeypatch.setattr(CS, "console", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        CS.sqlite3,
        "connect",
        Mock(side_effect=CS.sqlite3.Error("db down")),
    )

    assert CS.get_shop_credentials(7) is None


def test_get_shop_credentials_closes_connection_on_generic_error(monkeypatch):
    monkeypatch.setattr(CS, "console", lambda *args, **kwargs: None)
    conn = Mock()
    monkeypatch.setattr(CS.sqlite3, "connect", Mock(return_value=conn))
    monkeypatch.setattr(CS, "retry_operation", Mock(side_effect=RuntimeError("boom")))

    assert CS.get_shop_credentials(7) is None
    conn.close.assert_called_once()
