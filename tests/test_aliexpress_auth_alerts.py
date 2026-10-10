import json
from unittest.mock import Mock

import projects.seller_workspace.services.aliexpress_auth_alerts as ALERTS


def test_reauthorization_alert_is_sent_once_per_incident(tmp_path, monkeypatch):
    state_path = tmp_path / "alert-state.json"
    send_email = Mock()
    monkeypatch.setattr(ALERTS, "send_email", send_email)
    monkeypatch.setattr(ALERTS, "get_alert_recipient", lambda: "ops@example.com")

    assert ALERTS.send_reauthorization_alert("token expired", "https://auth.test", state_path) is True
    assert ALERTS.send_reauthorization_alert("token expired", "https://auth.test", state_path) is False

    assert send_email.call_count == 1
    assert send_email.call_args.kwargs["recipient_override"] == "ops@example.com"
    assert "token expired" in send_email.call_args.args[2]
    assert json.loads(state_path.read_text(encoding="utf-8"))["reason"] == "token expired"


def test_recovery_email_closes_alert_incident(tmp_path, monkeypatch):
    state_path = tmp_path / "alert-state.json"
    state_path.write_text('{"reason":"expired"}', encoding="utf-8")
    send_email = Mock()
    monkeypatch.setattr(ALERTS, "send_email", send_email)
    monkeypatch.setattr(ALERTS, "get_alert_recipient", lambda: "ops@example.com")

    assert ALERTS.send_recovery_alert("seller@example.com", state_path) is True
    assert not state_path.exists()
    assert send_email.call_args.args[1] == ALERTS.RECOVERY_SUBJECT
    assert "seller@example.com" in send_email.call_args.args[2]


def test_recovery_without_prior_alert_sends_nothing(tmp_path, monkeypatch):
    send_email = Mock()
    monkeypatch.setattr(ALERTS, "send_email", send_email)

    assert ALERTS.send_recovery_alert(state_path=tmp_path / "missing.json") is False
    send_email.assert_not_called()
