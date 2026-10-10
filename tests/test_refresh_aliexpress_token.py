import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import projects.seller_workspace.scripts.maintenance.refresh_aliexpress_token as RT


def test_redacted_token_body_hides_sensitive_values():
    body = {"access_token": "access", "refresh_token": "refresh", "code": "0"}

    assert RT.redacted_token_body(body) == {
        "access_token": "***redacted***",
        "refresh_token": "***redacted***",
        "code": "0",
    }


def test_load_refresh_token_reads_current_json(tmp_path):
    token_path = tmp_path / "tokens.json"
    token_path.write_text(json.dumps({"refresh_token": "refresh", "refresh_token_valid_time": 123}), encoding="utf-8")

    assert RT.load_refresh_token(token_path) == ("refresh", 123)


def test_load_refresh_token_fails_when_missing(tmp_path):
    with pytest.raises(SystemExit):
        RT.load_refresh_token(tmp_path / "missing.json")

    token_path = tmp_path / "tokens.json"
    token_path.write_text(json.dumps({}), encoding="utf-8")
    with pytest.raises(SystemExit):
        RT.load_refresh_token(token_path)


def test_expired_refresh_token_writes_marker(tmp_path, monkeypatch):
    monkeypatch.setattr(RT, "now_paris", lambda: "now")
    monkeypatch.setattr(RT.AE, "get_authorization_url", lambda: "https://auth.test")
    alert_path = tmp_path / "logs" / "marker.txt"
    email_state_path = tmp_path / "logs" / "email-state.json"
    send_alert = Mock(return_value=True)
    monkeypatch.setattr(RT, "send_reauthorization_alert", send_alert)

    with pytest.raises(SystemExit):
        RT.ensure_refresh_token_not_expired(
            1,
            alert_path=alert_path,
            email_state_path=email_state_path,
        )

    marker = alert_path.read_text(encoding="utf-8")
    assert "Action humaine requise" in marker
    assert "https://auth.test" in marker
    send_alert.assert_called_once_with(
        "refresh token expire depuis 1970-01-01 01:00:00 Europe/Paris",
        "https://auth.test",
        state_path=email_state_path,
    )


def test_warn_if_refresh_token_expires_soon_writes_marker(tmp_path, monkeypatch):
    monkeypatch.setattr(RT, "now_paris", lambda: "now")
    monkeypatch.setattr(RT.AE, "get_authorization_url", lambda: "https://auth.test")
    alert_path = tmp_path / "logs" / "marker.txt"
    email_state_path = tmp_path / "logs" / "email-state.json"
    monkeypatch.setattr(RT, "send_reauthorization_alert", Mock(return_value=True))

    assert (
        RT.warn_if_refresh_token_expires_soon(
            {"refresh_expires_in": 3600},
            alert_path=alert_path,
            email_state_path=email_state_path,
        )
        is True
    )

    assert "1.0 heures restantes" in alert_path.read_text(encoding="utf-8")


def test_refresh_token_success_saves_tokens_and_clears_marker(tmp_path, monkeypatch):
    token_path = tmp_path / "tokens.json"
    alert_path = tmp_path / "logs" / "marker.txt"
    email_state_path = tmp_path / "logs" / "email-state.json"
    alert_path.parent.mkdir()
    alert_path.write_text("old marker", encoding="utf-8")
    token_path.write_text(json.dumps({"refresh_token": "old-refresh"}), encoding="utf-8")

    response_body = {
        "code": "0",
        "access_token": "new-access",
        "refresh_token": "new-refresh",
        "refresh_expires_in": 999999,
    }
    client = Mock()
    client.execute.return_value = SimpleNamespace(body=response_body)
    request = Mock()
    monkeypatch.setattr(RT.iop, "IopClient", Mock(return_value=client))
    monkeypatch.setattr(RT.iop, "IopRequest", Mock(return_value=request))
    monkeypatch.setattr(RT, "now_paris", lambda: "now")
    recovery = Mock(return_value=True)
    monkeypatch.setattr(RT, "send_recovery_alert", recovery)

    assert (
        RT.refresh_token(
            tokens_path=token_path,
            alert_path=alert_path,
            email_state_path=email_state_path,
        )
        == 0
    )

    request.add_api_param.assert_called_once_with("refresh_token", "old-refresh")
    saved = json.loads(token_path.read_text(encoding="utf-8"))
    assert saved["access_token"] == "new-access"
    assert saved["refresh_token"] == "new-refresh"
    assert not alert_path.exists()
    recovery.assert_called_once_with(None, state_path=email_state_path)


def test_refresh_token_illegal_refresh_token_writes_marker(tmp_path, monkeypatch):
    token_path = tmp_path / "tokens.json"
    alert_path = tmp_path / "logs" / "marker.txt"
    email_state_path = tmp_path / "logs" / "email-state.json"
    token_path.write_text(json.dumps({"refresh_token": "old-refresh"}), encoding="utf-8")

    client = Mock()
    client.execute.return_value = SimpleNamespace(body={"code": "IllegalRefreshToken"})
    monkeypatch.setattr(RT.iop, "IopClient", Mock(return_value=client))
    monkeypatch.setattr(RT.iop, "IopRequest", Mock(return_value=Mock()))
    monkeypatch.setattr(RT, "now_paris", lambda: "now")
    monkeypatch.setattr(RT.AE, "get_authorization_url", lambda: "https://auth.test")
    send_alert = Mock(return_value=True)
    monkeypatch.setattr(RT, "send_reauthorization_alert", send_alert)

    with pytest.raises(SystemExit):
        RT.refresh_token(
            tokens_path=token_path,
            alert_path=alert_path,
            email_state_path=email_state_path,
        )

    assert "IllegalRefreshToken" in alert_path.read_text(encoding="utf-8")
    send_alert.assert_called_once_with(
        "AliExpress a retourne IllegalRefreshToken",
        "https://auth.test",
        state_path=email_state_path,
    )
