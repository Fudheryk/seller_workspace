import html
from datetime import UTC, datetime

import projects.seller_workspace.scripts.maintenance.certificate_renewal_reminder as SCRIPT
import projects.seller_workspace.services.certificate_reminder as CR


def status(days=30):
    return CR.CertificateStatus(
        domain="w3line.pro",
        port=2590,
        expires_at=datetime(2026, 11, 23, 11, 20, 56, tzinfo=UTC),
        days_remaining=days,
        resolved_ips=("193.181.212.109",),
    )


def test_reminder_stages_escalate_without_daily_duplicates():
    assert CR.reminder_stage(31) is None
    assert CR.reminder_stage(30) == "30-days"
    assert CR.reminder_stage(14) == "14-days"
    assert CR.reminder_stage(7) == "7-days"
    assert CR.reminder_stage(3) == "3-days"
    assert CR.reminder_stage(1) == "1-days"


def test_email_contains_server_and_complete_renewal_command():
    body = CR.build_email_body(status(), "193.181.212.109")

    assert "w3line.pro" in body
    assert "193.181.212.109" in body
    assert "https://w3line.pro:2590/eb/adne" in body
    assert html.escape(CR.renewal_command("w3line.pro")) in body
    assert "_acme-challenge.w3line.pro" in body


def test_main_skips_when_certificate_is_not_near_expiry(monkeypatch, capsys):
    monkeypatch.setattr(SCRIPT, "fetch_certificate_status", lambda domain, port: status(60))

    assert SCRIPT.main(["--dry-run"]) == 0
    assert "No reminder required" in capsys.readouterr().out


def test_main_sends_once_and_writes_marker(tmp_path, monkeypatch):
    sent = []
    state_path = tmp_path / "sent.done"
    monkeypatch.setattr(SCRIPT, "fetch_certificate_status", lambda domain, port: status(7))
    monkeypatch.setattr(SCRIPT, "marker_path", lambda cert_status, stage: state_path)
    monkeypatch.setattr(SCRIPT, "send_renewal_reminder", lambda *args: sent.append(args))

    assert SCRIPT.main(["--email", "ops@example.com"]) == 0
    assert len(sent) == 1
    assert state_path.exists()
    assert SCRIPT.main(["--email", "ops@example.com"]) == 0
    assert len(sent) == 1


def test_force_can_send_test_email_outside_window(tmp_path, monkeypatch):
    sent = []
    monkeypatch.setattr(SCRIPT, "fetch_certificate_status", lambda domain, port: status(60))
    monkeypatch.setattr(SCRIPT, "marker_path", lambda cert_status, stage: tmp_path / "forced.done")
    monkeypatch.setattr(SCRIPT, "send_renewal_reminder", lambda *args: sent.append(args))

    assert SCRIPT.main(["--email", "ops@example.com", "--force"]) == 0
    assert len(sent) == 1
