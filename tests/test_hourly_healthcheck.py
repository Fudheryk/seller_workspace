from __future__ import annotations

import sqlite3
from datetime import datetime
from zoneinfo import ZoneInfo

from projects.seller_workspace.scripts.maintenance import check_sqlite_storage_health as storage
from projects.seller_workspace.scripts.maintenance import hourly_healthcheck as global_health


NOW = 1_800_000_000


def _snapshot(severity: str | None = None):
    alerts = [] if severity is None else [{
        "severity": severity,
        "check": "filesystem_usage",
        "resource": "/srv",
        "current": 93,
        "reason": ">= 92%",
    }]
    return {
        "timestamp": NOW,
        "timestampUtc": "2027-01-15T08:00:00+00:00",
        "database": "/srv/database.db",
        "databaseBytes": 1,
        "walBytes": 0,
        "filesystem": {"path": "/srv", "usedPercent": 93},
        "pageCount": 1,
        "freelistCount": 0,
        "tables": {},
        "retention": {},
        "purge": {},
        "alerts": alerts,
    }


def _history(tmp_path, severity: str | None = None):
    path = tmp_path / "history.json"
    storage.save_history(path, [_snapshot(severity)])
    return path


def _operational_database(tmp_path):
    database = tmp_path / "database.db"
    with sqlite3.connect(database) as conn:
        conn.executescript(
            """
            CREATE TABLE ebayActivityEvents (
                id INTEGER PRIMARY KEY, category TEXT, action TEXT,
                subjectId TEXT, created INTEGER, outcome TEXT
            );
            CREATE TABLE ebayListingPerformanceRetries (
                shopId INTEGER, day TEXT, status TEXT, nextRetryAt INTEGER
            );
            CREATE TABLE ebayListingAdReportTasks (
                shopId INTEGER, day TEXT, marketplaceId TEXT, batchKey TEXT,
                status TEXT, nextRetryAt INTEGER, updated INTEGER
            );
            CREATE TABLE supplierMonitorJobs (
                id INTEGER PRIMARY KEY, productId INTEGER, shopId INTEGER,
                jobKind TEXT, status TEXT, completedAt INTEGER,
                lastErrorCode TEXT
            );
            CREATE TABLE listings (shopId INTEGER, productId INTEGER);
            CREATE TABLE supplierMonitorObservations (
                id INTEGER PRIMARY KEY, jobId INTEGER, productId INTEGER,
                applyStatus TEXT, receivedAt INTEGER, applyError TEXT
            );
            CREATE TABLE ebayDiscoveredListings (
                shopId INTEGER, marketplaceId TEXT, remoteState TEXT
            );
            CREATE TABLE shopEbayAccounts (shopId INTEGER, enabled INTEGER);
            CREATE TABLE ebayListingTrafficDays (
                shopId INTEGER, marketplaceId TEXT, day TEXT, status TEXT
            );
            """
        )
    return database


def test_sqlite_ok_does_not_alter_global_health(tmp_path):
    result = global_health.run_sqlite_storage_health_check(_history(tmp_path), now=NOW)
    assert result.ok is True
    assert result.severity == "OK"


def test_sqlite_warning_keeps_global_health_ok(tmp_path):
    result = global_health.run_sqlite_storage_health_check(
        _history(tmp_path, "WARNING"), now=NOW
    )
    assert result.ok is True
    assert result.severity == "WARNING"
    assert "filesystem_usage" in result.detail


def test_sqlite_critical_makes_global_health_fail(tmp_path):
    result = global_health.run_sqlite_storage_health_check(
        _history(tmp_path, "CRITICAL"), now=NOW
    )
    assert result.ok is False
    assert result.severity == "CRITICAL"


def test_stale_or_missing_snapshot_is_a_distinct_technical_failure(tmp_path):
    missing = global_health.run_sqlite_storage_health_check(
        tmp_path / "missing.json", now=NOW
    )
    stale = global_health.run_sqlite_storage_health_check(
        _history(tmp_path), now=NOW + 31 * 60 * 60
    )
    assert (missing.ok, missing.severity) == (False, "TECHNICAL_ERROR")
    assert (stale.ok, stale.severity) == (False, "TECHNICAL_ERROR")


def test_critical_uses_the_existing_global_health_email_path(monkeypatch):
    successful = global_health.CheckResult("base", True, "OK")
    critical = global_health.CheckResult("sqlite_storage_health", False, "critical", "CRITICAL")
    command_results = iter([successful, successful])
    monkeypatch.setattr(global_health, "load_env_file", lambda _path: None)
    monkeypatch.setattr(global_health, "run_http_check", lambda *_args: successful)
    monkeypatch.setattr(global_health, "run_routes_check", lambda *_args: successful)
    monkeypatch.setattr(global_health, "run_command_check", lambda *_args: next(command_results))
    monkeypatch.setattr(global_health, "run_sqlite_storage_health_check", lambda: critical)
    monkeypatch.setattr(
        global_health,
        "run_operational_events_check",
        lambda: global_health.CheckResult("operational_events", True, "OK"),
    )
    monkeypatch.setattr(global_health, "console", lambda *_args, **_kwargs: None)
    sent = []
    monkeypatch.setattr(
        global_health,
        "send_alert_email",
        lambda recipient, failed: sent.append((recipient, failed)),
    )

    assert global_health.main(["--alert-email", "ops@example.test"]) == 1
    assert sent[0][0] == "ops@example.test"
    assert sent[0][1] == [critical]


def test_operational_warning_uses_the_existing_daily_heartbeat(monkeypatch):
    successful = global_health.CheckResult("base", True, "OK")
    warning = global_health.CheckResult(
        "operational_events", True, "audit events=1", "WARNING"
    )
    command_results = iter([successful, successful])
    monkeypatch.setattr(global_health, "load_env_file", lambda _path: None)
    monkeypatch.setattr(global_health, "run_http_check", lambda *_args: successful)
    monkeypatch.setattr(global_health, "run_routes_check", lambda *_args: successful)
    monkeypatch.setattr(global_health, "run_command_check", lambda *_args: next(command_results))
    monkeypatch.setattr(global_health, "run_sqlite_storage_health_check", lambda: successful)
    monkeypatch.setattr(global_health, "run_operational_events_check", lambda: warning)
    monkeypatch.setattr(global_health, "console", lambda *_args, **_kwargs: None)
    alerts = []
    heartbeats = []
    monkeypatch.setattr(
        global_health,
        "send_alert_email",
        lambda recipient, failed: alerts.append((recipient, failed)),
    )
    monkeypatch.setattr(
        global_health,
        "send_ok_email",
        lambda recipient, checks: heartbeats.append((recipient, checks)),
    )

    assert global_health.main(["--notify-ok", "--alert-email", "ops@example.test"]) == 0
    assert alerts == []
    assert heartbeats[0][0] == "ops@example.test"
    assert warning in heartbeats[0][1]


def test_operational_events_clean_database_is_ok(tmp_path):
    result = global_health.run_operational_events_check(
        _operational_database(tmp_path), now=NOW
    )
    assert (result.ok, result.severity) == (True, "OK")


def test_recent_audit_error_and_overdue_retry_are_daily_warnings(tmp_path):
    database = _operational_database(tmp_path)
    with sqlite3.connect(database) as conn:
        conn.execute(
            "INSERT INTO ebayActivityEvents VALUES (1,'supplier_scrape','failed','42',?,'error')",
            (NOW - 60,),
        )
        conn.execute(
            "INSERT INTO ebayListingPerformanceRetries VALUES (1,'2027-01-10','pending',?)",
            (NOW - 1,),
        )
    result = global_health.run_operational_events_check(database, now=NOW)
    assert (result.ok, result.severity) == (True, "WARNING")
    assert "audit events=1" in result.detail
    assert "overdue performance retries=1" in result.detail


def test_only_truly_stalled_advertising_reports_are_warnings(tmp_path):
    database = _operational_database(tmp_path)
    with sqlite3.connect(database) as conn:
        conn.execute(
            "INSERT INTO ebayListingAdReportTasks VALUES (1,'2027-01-14','EBAY_DE','fresh','awaiting',?,?)",
            (NOW - 60, NOW - 60),
        )
    fresh = global_health.run_operational_events_check(database, now=NOW)
    assert (fresh.ok, fresh.severity) == (True, "OK")

    with sqlite3.connect(database) as conn:
        conn.execute(
            "UPDATE ebayListingAdReportTasks SET nextRetryAt=? WHERE batchKey='fresh'",
            (NOW - 7 * 60 * 60,),
        )
    stalled = global_health.run_operational_events_check(database, now=NOW)
    assert (stalled.ok, stalled.severity) == (True, "WARNING")
    assert "stalled advertising reports=1" in stalled.detail


def test_expected_supplier_termination_is_not_reported(tmp_path):
    database = _operational_database(tmp_path)
    with sqlite3.connect(database) as conn:
        conn.execute("INSERT INTO listings VALUES (1,42)")
        conn.execute(
            "INSERT INTO supplierMonitorJobs VALUES (1,42,1,'catalog','failed',?,'SOURCE_NO_LONGER_MONITORED')",
            (NOW - 60,),
        )
    result = global_health.run_operational_events_check(database, now=NOW)
    assert (result.ok, result.severity) == (True, "OK")


def test_latest_unrecovered_supplier_failure_is_reported(tmp_path):
    database = _operational_database(tmp_path)
    with sqlite3.connect(database) as conn:
        conn.execute("INSERT INTO listings VALUES (1,42)")
        conn.execute(
            "INSERT INTO supplierMonitorJobs VALUES (1,42,1,'catalog','failed',?,'HTTP_502')",
            (NOW - 60,),
        )
    result = global_health.run_operational_events_check(database, now=NOW)
    assert (result.ok, result.severity) == (True, "WARNING")
    assert "active supplier failures=1" in result.detail

    with sqlite3.connect(database) as conn:
        conn.execute(
            "INSERT INTO supplierMonitorJobs VALUES (2,42,1,'catalog','succeeded',?,NULL)",
            (NOW - 30,),
        )
    recovered = global_health.run_operational_events_check(database, now=NOW)
    assert (recovered.ok, recovered.severity) == (True, "OK")


def test_missing_daily_traffic_after_grace_is_critical(tmp_path):
    database = _operational_database(tmp_path)
    noon = int(datetime(2027, 1, 15, 12, 15, tzinfo=ZoneInfo("Europe/Paris")).timestamp())
    with sqlite3.connect(database) as conn:
        conn.execute("INSERT INTO shopEbayAccounts VALUES (1,1)")
        conn.execute("INSERT INTO ebayDiscoveredListings VALUES (1,'EBAY_DE','active')")
    result = global_health.run_operational_events_check(database, now=noon)
    assert (result.ok, result.severity) == (False, "CRITICAL")
    assert "daily traffic not validated" in result.detail

    with sqlite3.connect(database) as conn:
        conn.execute(
            "INSERT INTO ebayListingTrafficDays VALUES (1,'EBAY_DE','2027-01-14','validated')"
        )
    recovered = global_health.run_operational_events_check(database, now=noon)
    assert (recovered.ok, recovered.severity) == (True, "OK")


def test_partial_day_with_a_future_retry_is_not_a_health_failure(tmp_path):
    database = _operational_database(tmp_path)
    noon = int(datetime(2027, 1, 15, 12, 15, tzinfo=ZoneInfo("Europe/Paris")).timestamp())
    with sqlite3.connect(database) as conn:
        conn.execute("INSERT INTO shopEbayAccounts VALUES (1,1)")
        conn.execute("INSERT INTO ebayDiscoveredListings VALUES (1,'EBAY_DE','active')")
        conn.execute(
            "INSERT INTO ebayListingTrafficDays VALUES (1,'EBAY_DE','2027-01-14','partial')"
        )
        conn.execute(
            """CREATE TABLE ebayListingDailyTrafficRetries (
                shopId INTEGER, marketplaceId TEXT, day TEXT, status TEXT, nextRetryAt INTEGER
            )"""
        )
        conn.execute(
            "INSERT INTO ebayListingDailyTrafficRetries VALUES (1,'EBAY_DE','2027-01-14','pending',?)",
            (noon + 3600,),
        )
    waiting = global_health.run_operational_events_check(database, now=noon)
    assert waiting.ok is True
    assert waiting.severity == "WARNING"
    assert "daily traffic retry scheduled" in waiting.detail
    assert "daily traffic not validated" not in waiting.detail

    with sqlite3.connect(database) as conn:
        conn.execute(
            "UPDATE ebayListingDailyTrafficRetries SET nextRetryAt=?",
            (noon - 1,),
        )
    overdue = global_health.run_operational_events_check(database, now=noon)
    assert overdue.ok is False
    assert overdue.severity == "CRITICAL"
    assert "daily traffic not validated" in overdue.detail
