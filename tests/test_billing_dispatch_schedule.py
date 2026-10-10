from datetime import date

import pytest

import projects.seller_workspace.scripts.maintenance.billing_dispatch as MBD


def test_is_dispatch_day_for_invoice_only_while_reminders_are_paused():
    assert MBD._is_dispatch_day(date(2026, 7, 5)) is True
    assert MBD._is_dispatch_day(date(2026, 7, 15)) is False  # reminders disabled
    assert MBD._is_dispatch_day(date(2026, 9, 30)) is False  # month-end reminders disabled
    assert MBD._is_dispatch_day(date(2026, 7, 31)) is False  # month-end reminders disabled
    assert MBD._is_dispatch_day(date(2026, 7, 30)) is False


def test_main_writes_marker_only_after_successful_live_dispatch(monkeypatch, tmp_path):
    marker = tmp_path / "billing-dispatch-2026-08-05.done"
    monkeypatch.setattr(MBD, "_dispatch_marker_path", lambda dispatch_date: marker)
    monkeypatch.setattr(
        MBD,
        "dispatch_billing",
        lambda **kwargs: [{"shop_id": 11, "status": "updated", "detail": "invoice sent"}],
    )

    assert MBD.main(["--date", "2026-08-05"]) == 0
    assert marker.exists()


def test_main_does_not_write_marker_when_live_dispatch_fails(monkeypatch, tmp_path):
    marker = tmp_path / "billing-dispatch-2026-08-05.done"
    monkeypatch.setattr(MBD, "_dispatch_marker_path", lambda dispatch_date: marker)
    monkeypatch.setattr(
        MBD,
        "dispatch_billing",
        lambda **kwargs: [{"shop_id": 11, "status": "failed", "detail": "SMTP_PASSWORD is missing"}],
    )

    assert MBD.main(["--date", "2026-08-05"]) == 1
    assert not marker.exists()


def test_main_skips_day_15_while_reminders_are_paused(monkeypatch):
    called = False

    def fake_dispatch_billing(**kwargs):
        nonlocal called
        called = True
        return []

    monkeypatch.setattr(MBD, "dispatch_billing", fake_dispatch_billing)

    assert MBD.main(["--date", "2026-07-15"]) == 0
    assert called is False


def test_main_skips_month_end_dispatch_while_disabled(monkeypatch):
    called = False

    def fake_dispatch_billing(**kwargs):
        nonlocal called
        called = True
        return []

    monkeypatch.setattr(MBD, "dispatch_billing", fake_dispatch_billing)

    assert MBD.main(["--date", "2026-07-31"]) == 0
    assert called is False


def test_main_force_ignores_existing_marker(monkeypatch, tmp_path):
    marker = tmp_path / "billing-dispatch-2026-08-05.done"
    marker.write_text("sent_at=2026-08-07\n", encoding="utf-8")
    captured = {}
    monkeypatch.setattr(MBD, "_dispatch_marker_path", lambda dispatch_date: marker)

    def fake_dispatch_billing(**kwargs):
        captured.update(kwargs)
        return [{"shop_id": 11, "status": "updated", "detail": "invoice sent"}]

    monkeypatch.setattr(MBD, "dispatch_billing", fake_dispatch_billing)

    assert MBD.main(["--date", "2026-08-05", "--force"]) == 0
    assert captured["today"] == date(2026, 8, 5)


def test_main_forwards_real_invoice_dry_run_option(monkeypatch, tmp_path):
    marker = tmp_path / "billing-dispatch-2026-08-05.done"
    captured = {}
    monkeypatch.setattr(MBD, "_dispatch_marker_path", lambda dispatch_date: marker)

    def fake_dispatch_billing(**kwargs):
        captured.update(kwargs)
        return [{"shop_id": 11, "status": "planned", "detail": "preview"}]

    monkeypatch.setattr(MBD, "dispatch_billing", fake_dispatch_billing)

    assert (
        MBD.main(
            [
                "--date",
                "2026-08-05",
                "--dry-run-email",
                "frederic.gilgarcia@gmail.com",
                "--dry-run-real-invoices",
            ]
        )
        == 0
    )
    assert captured["dry_run"] is True
    assert captured["dry_run_notify_email"] == "frederic.gilgarcia@gmail.com"
    assert captured["dry_run_real_invoices"] is True
    assert not marker.exists()


def test_main_requires_preview_email_for_real_invoice_dry_run():
    with pytest.raises(SystemExit):
        MBD.main(["--date", "2026-08-05", "--dry-run-real-invoices"])
