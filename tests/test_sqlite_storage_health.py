from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from projects.seller_workspace.scripts.maintenance import check_sqlite_storage_health as health


NOW = int(datetime(2026, 10, 22, 12, tzinfo=timezone.utc).timestamp())
DAY = 24 * 60 * 60


def test_versioned_cron_runs_module_from_repository_root():
    cron = (
        Path(__file__).resolve().parents[1] / "ops" / "root_crontab.txt"
    ).read_text(encoding="utf-8").splitlines()
    line = next(item for item in cron if "check_sqlite_storage_health" in item)

    assert line.startswith("50 6 * * * cd /home/frederic/project && ")
    assert "/usr/bin/flock -n /tmp/project-sqlite-storage-health.lock " in line
    assert (
        "/home/frederic/project/projects/infra/.venv/bin/python -m "
        "projects.seller_workspace.scripts.maintenance.check_sqlite_storage_health"
    ) in line


def _database(tmp_path):
    database = tmp_path / "storage.db"
    with sqlite3.connect(database) as conn:
        conn.executescript(
            """
            CREATE TABLE supplierMonitorJobs (
                id INTEGER PRIMARY KEY,
                status TEXT,
                jobKind TEXT,
                completedAt INTEGER
            );
            CREATE TABLE supplierMonitorObservations (
                id INTEGER PRIMARY KEY,
                jobId INTEGER
            );
            CREATE TABLE supplierMonitorMaintenance (
                id INTEGER PRIMARY KEY,
                lastPrunedAt INTEGER NOT NULL
            );
            CREATE TABLE ebayListingDailyMetrics (
                shopId INTEGER,
                ebayId TEXT,
                day TEXT,
                PRIMARY KEY(shopId, ebayId, day)
            );
            CREATE TABLE ebayAccountDeletionNotifications (
                notificationId TEXT PRIMARY KEY,
                received INTEGER NOT NULL
            );
            """
        )
        conn.execute("INSERT INTO supplierMonitorMaintenance VALUES (1, ?)", (NOW,))
        conn.execute(
            "INSERT INTO supplierMonitorJobs VALUES (1, 'succeeded', 'catalog', ?)",
            (NOW,),
        )
        conn.execute("INSERT INTO supplierMonitorObservations VALUES (1, 1)")
        conn.execute("INSERT INTO ebayListingDailyMetrics VALUES (1, '10', '2026-10-22')")
        conn.execute("INSERT INTO ebayAccountDeletionNotifications VALUES ('n1', ?)", (NOW,))
    return database


def _snapshot(*, timestamp=NOW, filesystem=10.0, wal=0, table_bytes=20 * health.MIB):
    return {
        "timestamp": timestamp,
        "timestampUtc": "2026-10-22T12:00:00+00:00",
        "database": "/tmp/test.db",
        "databaseBytes": table_bytes,
        "walBytes": wal,
        "filesystem": {"path": "/tmp", "usedPercent": filesystem},
        "pageCount": 1,
        "freelistCount": 0,
        "tables": {
            "example": {
                "rows": 1,
                "tableBytes": table_bytes,
                "indexBytes": 0,
                "totalBytes": table_bytes,
            }
        },
        "retention": {},
        "purge": {},
    }


def _checks(alerts):
    return {(item["severity"], item["check"]) for item in alerts}


def test_normal_state_is_read_only_and_returns_ok(tmp_path, monkeypatch):
    database = _database(tmp_path)
    history = tmp_path / "history.json"
    activities = []
    monkeypatch.setattr(health, "log_activity", activities.append)
    before = database.read_bytes()
    assert health.run(
        database=database,
        history_path=history,
        thresholds=health.Thresholds(),
        now=NOW,
        filesystem_usage_percent=20.0,
    ) == health.OK
    assert database.read_bytes() == before
    payload = health.load_history(history)
    assert len(payload) == 1
    assert payload[0]["alerts"] == []
    event = activities[0].split("] ", 1)[1]
    assert '"severity":"OK"' in event


def test_warning_is_written_to_existing_activity_log(tmp_path, monkeypatch):
    database = _database(tmp_path)
    activities = []
    monkeypatch.setattr(health, "log_activity", activities.append)
    assert health.run(
        database=database,
        history_path=tmp_path / "history.json",
        thresholds=health.Thresholds(),
        now=NOW,
        filesystem_usage_percent=85.0,
    ) == health.WARNING
    event = activities[0]
    for field in ("severity", "check", "resource", "current", "reason", "timestamp"):
        assert f'"{field}"' in event
    assert '"severity":"WARNING"' in event


def test_critical_is_written_to_existing_activity_log(tmp_path, monkeypatch):
    database = _database(tmp_path)
    activities = []
    monkeypatch.setattr(health, "log_activity", activities.append)
    assert health.run(
        database=database,
        history_path=tmp_path / "history.json",
        thresholds=health.Thresholds(),
        now=NOW,
        filesystem_usage_percent=92.0,
    ) == health.CRITICAL
    assert '"severity":"CRITICAL"' in activities[0]


def test_filesystem_warning_and_critical():
    thresholds = health.Thresholds()
    warning = health.evaluate_snapshot(_snapshot(filesystem=85.0), [], thresholds)
    critical = health.evaluate_snapshot(_snapshot(filesystem=92.0), [], thresholds)
    assert ("WARNING", "filesystem_usage") in _checks(warning)
    assert ("CRITICAL", "filesystem_usage") in _checks(critical)


def test_wal_warning_and_critical():
    thresholds = health.Thresholds()
    warning = health.evaluate_snapshot(_snapshot(wal=100 * health.MIB), [], thresholds)
    critical = health.evaluate_snapshot(_snapshot(wal=250 * health.MIB), [], thresholds)
    assert ("WARNING", "wal_size") in _checks(warning)
    assert ("CRITICAL", "wal_size") in _checks(critical)


def test_normal_growth_and_missing_baseline_do_not_alert():
    current = _snapshot(table_bytes=24 * health.MIB)
    recent_only = [_snapshot(timestamp=NOW - DAY, table_bytes=10 * health.MIB)]
    old_small_change = [_snapshot(timestamp=NOW - 8 * DAY, table_bytes=20 * health.MIB)]
    assert not any(item["check"] == "table_growth" for item in health.evaluate_snapshot(
        current, recent_only, health.Thresholds()
    ))
    assert not any(item["check"] == "table_growth" for item in health.evaluate_snapshot(
        current, old_small_change, health.Thresholds()
    ))


def test_abnormal_growth_uses_seven_day_baseline():
    baseline = _snapshot(timestamp=NOW - 8 * DAY, table_bytes=20 * health.MIB)
    current = _snapshot(table_bytes=40 * health.MIB)
    alerts = health.evaluate_snapshot(current, [baseline], health.Thresholds())
    alert = next(item for item in alerts if item["check"] == "table_growth")
    assert alert["severity"] == "CRITICAL"
    assert alert["current"] == {"bytes": 20 * health.MIB, "percent": 100.0}


def test_source_capture_bulk_refresh_uses_larger_relative_growth_noise_floor():
    baseline = _snapshot(timestamp=NOW - 8 * DAY, table_bytes=10 * health.MIB)
    current = _snapshot(table_bytes=29 * health.MIB)
    baseline["tables"]["ebaySourceCaptures"] = baseline["tables"].pop("example")
    current["tables"]["ebaySourceCaptures"] = current["tables"].pop("example")

    alerts = health.evaluate_snapshot(current, [baseline], health.Thresholds())

    assert not any(item["check"] == "table_growth" for item in alerts)


def _retention_alerts(snapshot, history=None):
    return [
        item for item in health.evaluate_snapshot(
            snapshot, history or [], health.Thresholds()
        )
        if item["check"] == "retention"
    ]


def test_supplier_recent_prune_and_expired_rows_are_healthy(tmp_path):
    database = _database(tmp_path)
    with sqlite3.connect(database) as conn:
        conn.execute(
            "UPDATE supplierMonitorMaintenance SET lastPrunedAt=? WHERE id=1",
            (NOW - 5 * 60 * 60,),
        )
        conn.execute(
            "INSERT INTO supplierMonitorJobs VALUES (2, 'succeeded', 'catalog', ?)",
            (NOW - health.SUCCESS_HISTORY_RETENTION_SECONDS - 1,),
        )
        conn.execute("INSERT INTO supplierMonitorObservations VALUES (2, 2)")
    snapshot = health.collect_snapshot(database, now=NOW, filesystem_usage_percent=10.0)
    assert snapshot["retention"]["supplier_monitor"]["expiredJobs"] == 1
    assert snapshot["retention"]["supplier_monitor"]["overdueJobs"] == 0
    assert not _retention_alerts(snapshot)
    assert not any(item["check"] == "purge_activity" for item in health.evaluate_snapshot(
        snapshot, [], health.Thresholds()
    ))


def test_notifications_inside_grace_are_metrics_only(tmp_path):
    database = _database(tmp_path)
    with sqlite3.connect(database) as conn:
        conn.execute(
            "INSERT INTO ebayAccountDeletionNotifications VALUES ('old', ?)",
            (NOW - health.NOTIFICATION_RETENTION_SECONDS - 1,),
        )
    snapshot = health.collect_snapshot(database, now=NOW, filesystem_usage_percent=10.0)
    state = snapshot["retention"]["ebay_account_deletion_notifications"]
    assert state["expiredRows"] == 1
    assert state["overdueRows"] == 0
    assert not _retention_alerts(snapshot)


def test_notification_overdue_warning_and_temporal_critical(tmp_path):
    database = _database(tmp_path)
    age = health.NOTIFICATION_RETENTION_SECONDS + health.NOTIFICATION_RETENTION_GRACE_SECONDS + 1
    with sqlite3.connect(database) as conn:
        conn.execute(
            "INSERT INTO ebayAccountDeletionNotifications VALUES ('overdue', ?)",
            (NOW - age,),
        )
    current = health.collect_snapshot(database, now=NOW, filesystem_usage_percent=10.0)
    assert _retention_alerts(current)[0]["severity"] == "WARNING"
    close_snapshot = {**current, "timestamp": NOW - 60}
    assert _retention_alerts(current, [close_snapshot])[0]["severity"] == "WARNING"
    old_snapshot = {
        **current,
        "timestamp": NOW - health.NOTIFICATION_RETENTION_GRACE_SECONDS,
    }
    assert _retention_alerts(current, [old_snapshot])[0]["severity"] == "CRITICAL"


def test_daily_metrics_inside_daily_grace_are_healthy(tmp_path):
    database = _database(tmp_path)
    with sqlite3.connect(database) as conn:
        conn.execute("INSERT INTO ebayListingDailyMetrics VALUES (1, '11', '2026-04-24')")
    snapshot = health.collect_snapshot(database, now=NOW, filesystem_usage_percent=10.0)
    state = snapshot["retention"]["ebay_listing_daily_metrics"]
    assert state["expiredRows"] == 1
    assert state["overdueRows"] == 0
    assert not _retention_alerts(snapshot)


def test_daily_metrics_beyond_daily_grace_warn(tmp_path):
    database = _database(tmp_path)
    with sqlite3.connect(database) as conn:
        conn.execute("INSERT INTO ebayListingDailyMetrics VALUES (1, '11', '2026-04-22')")
    snapshot = health.collect_snapshot(database, now=NOW, filesystem_usage_percent=10.0)
    alerts = _retention_alerts(snapshot)
    assert len(alerts) == 1
    assert alerts[0]["severity"] == "WARNING"


def test_supplier_monitor_last_pruned_at_warning_and_critical(tmp_path):
    database = _database(tmp_path)
    with sqlite3.connect(database) as conn:
        conn.execute(
            "UPDATE supplierMonitorMaintenance SET lastPrunedAt=? WHERE id=1",
            (NOW - 13 * 60 * 60,),
        )
    snapshot = health.collect_snapshot(database, now=NOW, filesystem_usage_percent=10.0)
    alerts = health.evaluate_snapshot(snapshot, [], health.Thresholds())
    assert ("WARNING", "purge_activity") in _checks(alerts)
    with sqlite3.connect(database) as conn:
        conn.execute(
            "UPDATE supplierMonitorMaintenance SET lastPrunedAt=? WHERE id=1",
            (NOW - 25 * 60 * 60,),
        )
    snapshot = health.collect_snapshot(database, now=NOW, filesystem_usage_percent=10.0)
    alerts = health.evaluate_snapshot(snapshot, [], health.Thresholds())
    assert ("CRITICAL", "purge_activity") in _checks(alerts)


def test_snapshot_history_pruning_is_bounded():
    snapshots = [
        {"timestamp": NOW - offset * DAY, "sequence": offset}
        for offset in range(80)
    ]
    retained = health.prune_snapshots(snapshots, now=NOW)
    assert len(retained) == 36
    assert min(item["timestamp"] for item in retained) == NOW - 35 * DAY
    many_recent = [{"timestamp": NOW - offset, "sequence": offset} for offset in range(100)]
    assert len(health.prune_snapshots(many_recent, now=NOW)) == health.MAX_SNAPSHOTS


def test_exit_codes_and_technical_error(tmp_path, monkeypatch):
    activities = []
    monkeypatch.setattr(health, "log_activity", activities.append)
    assert health.result_exit_code([]) == health.OK
    assert health.result_exit_code([{"severity": "WARNING"}]) == health.WARNING
    assert health.result_exit_code([{"severity": "CRITICAL"}]) == health.CRITICAL
    assert health.main([
        "--database", str(tmp_path / "missing.db"),
        "--history", str(tmp_path / "history.json"),
    ]) == health.TECHNICAL_ERROR
    assert '"severity":"TECHNICAL_ERROR"' in activities[-1]
    assert not hasattr(health, "send_alert_email")
