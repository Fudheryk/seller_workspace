#!/usr/bin/env python3
"""Read-only SQLite storage health check with a bounded snapshot history."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[4]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from projects.seller_workspace.core.paths import CACHE_DIR, DATABASE_PATH  # noqa: E402
from projects.seller_workspace.core.logging import log_activity  # noqa: E402
from projects.seller_workspace.services.ebay.deletion import (  # noqa: E402
    NOTIFICATION_RETENTION_SECONDS,
)
from projects.seller_workspace.services.ebay.listing_daily_metrics import (  # noqa: E402
    DAILY_METRICS_RETENTION_DAYS,
)
from projects.seller_workspace.services.supplier_monitor.repository import (  # noqa: E402
    FAILED_HISTORY_RETENTION_SECONDS,
    HISTORY_PRUNE_INTERVAL_SECONDS,
    SUCCESS_HISTORY_RETENTION_SECONDS,
)

OK = 0
WARNING = 1
CRITICAL = 2
TECHNICAL_ERROR = 3
MIB = 1024 * 1024
HISTORY_VERSION = 1
SNAPSHOT_RETENTION_DAYS = 35
MAX_SNAPSHOTS = 64
GROWTH_WINDOW_DAYS = 7
PERCENT_GROWTH_MIN_BYTES = 10 * MIB
# Source captures are deliberately refreshed in marketplace-wide batches. A
# larger relative-growth noise floor avoids classifying one bounded recapture
# campaign as critical; the generic absolute 50/100 MiB limits still apply.
PERCENT_GROWTH_MIN_BYTES_BY_TABLE = {
    "ebaySourceCaptures": 25 * MIB,
}
NOTIFICATION_RETENTION_GRACE_SECONDS = 7 * 24 * 60 * 60
DAILY_METRICS_RETENTION_GRACE_DAYS = 2
DEFAULT_HISTORY_PATH = CACHE_DIR / "sqlite-storage-health-history.json"


@dataclass(frozen=True)
class Thresholds:
    filesystem_warning_percent: float = 85.0
    filesystem_critical_percent: float = 92.0
    wal_warning_bytes: int = 100 * MIB
    wal_critical_bytes: int = 250 * MIB
    growth_warning_percent: float = 25.0
    growth_critical_percent: float = 50.0
    growth_warning_bytes: int = 50 * MIB
    growth_critical_bytes: int = 100 * MIB


def _env_float(name: str, default: float) -> float:
    value = os.getenv(name)
    return default if value is None else float(value)


def _env_mb(name: str, default_mb: int) -> int:
    return int(_env_float(name, float(default_mb)) * MIB)


def thresholds_from_environment() -> Thresholds:
    return Thresholds(
        filesystem_warning_percent=_env_float("SQLITE_STORAGE_FS_WARNING_PERCENT", 85.0),
        filesystem_critical_percent=_env_float("SQLITE_STORAGE_FS_CRITICAL_PERCENT", 92.0),
        wal_warning_bytes=_env_mb("SQLITE_STORAGE_WAL_WARNING_MB", 100),
        wal_critical_bytes=_env_mb("SQLITE_STORAGE_WAL_CRITICAL_MB", 250),
        growth_warning_percent=_env_float("SQLITE_STORAGE_GROWTH_WARNING_PERCENT", 25.0),
        growth_critical_percent=_env_float("SQLITE_STORAGE_GROWTH_CRITICAL_PERCENT", 50.0),
        growth_warning_bytes=_env_mb("SQLITE_STORAGE_GROWTH_WARNING_MB", 50),
        growth_critical_bytes=_env_mb("SQLITE_STORAGE_GROWTH_CRITICAL_MB", 100),
    )


def _connect_readonly(database: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(f"file:{database.resolve()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA query_only=ON")
    return connection


def _table_exists(connection: sqlite3.Connection, table: str) -> bool:
    return connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone() is not None


def _table_stats(connection: sqlite3.Connection) -> dict[str, dict[str, int]]:
    sizes = {
        str(row[0]): int(row[1] or 0)
        for row in connection.execute("SELECT name, SUM(pgsize) FROM dbstat GROUP BY name")
    }
    tables = [
        str(row[0])
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        )
    ]
    result: dict[str, dict[str, int]] = {}
    for table in tables:
        quoted = table.replace('"', '""')
        rows = int(connection.execute(f'SELECT COUNT(*) FROM "{quoted}"').fetchone()[0])
        indexes = [
            str(row[1]) for row in connection.execute(f'PRAGMA index_list("{quoted}")')
        ]
        table_bytes = sizes.get(table, 0)
        index_bytes = sum(sizes.get(index, 0) for index in indexes)
        result[table] = {
            "rows": rows,
            "tableBytes": table_bytes,
            "indexBytes": index_bytes,
            "totalBytes": table_bytes + index_bytes,
        }
    return result


def _retention_state(
    connection: sqlite3.Connection, *, now: int, today: str
) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    retention: dict[str, dict[str, Any]] = {}
    purge: dict[str, Any] = {}

    if _table_exists(connection, "supplierMonitorJobs"):
        success_cutoff = now - SUCCESS_HISTORY_RETENTION_SECONDS
        failed_cutoff = now - FAILED_HISTORY_RETENTION_SECONDS
        success_overdue_cutoff = success_cutoff - HISTORY_PRUNE_INTERVAL_SECONDS
        failed_overdue_cutoff = failed_cutoff - HISTORY_PRUNE_INTERVAL_SECONDS
        row = connection.execute(
            """SELECT
                   SUM(CASE WHEN status='succeeded' AND completedAt<? THEN 1 ELSE 0 END),
                   SUM(CASE WHEN status='failed' AND completedAt<? THEN 1 ELSE 0 END),
                   SUM(CASE WHEN status='succeeded' AND completedAt<? THEN 1 ELSE 0 END),
                   SUM(CASE WHEN status='failed' AND completedAt<? THEN 1 ELSE 0 END),
                   MAX(CASE
                       WHEN status='succeeded' THEN ?-completedAt-?
                       WHEN status='failed' THEN ?-completedAt-?
                       ELSE 0 END)
               FROM supplierMonitorJobs
               WHERE IFNULL(jobKind, 'catalog')='catalog'""",
            (
                success_cutoff, failed_cutoff,
                success_overdue_cutoff, failed_overdue_cutoff,
                now, SUCCESS_HISTORY_RETENTION_SECONDS,
                now, FAILED_HISTORY_RETENTION_SECONDS,
            ),
        ).fetchone()
        expired_jobs = int(row[0] or 0) + int(row[1] or 0)
        overdue_jobs = int(row[2] or 0) + int(row[3] or 0)
        max_age_past_retention = max(0, int(row[4] or 0))
        expired_observations = 0
        overdue_observations = 0
        if _table_exists(connection, "supplierMonitorObservations"):
            observation_row = connection.execute(
                """SELECT
                       SUM(CASE WHEN
                           (j.status='succeeded' AND j.completedAt<?)
                           OR (j.status='failed' AND j.completedAt<?)
                           THEN 1 ELSE 0 END),
                       SUM(CASE WHEN
                           (j.status='succeeded' AND j.completedAt<?)
                           OR (j.status='failed' AND j.completedAt<?)
                           THEN 1 ELSE 0 END)
                   FROM supplierMonitorObservations o
                   JOIN supplierMonitorJobs j ON j.id=o.jobId
                   WHERE IFNULL(j.jobKind, 'catalog')='catalog'""",
                (
                    success_cutoff, failed_cutoff,
                    success_overdue_cutoff, failed_overdue_cutoff,
                ),
            ).fetchone()
            expired_observations = int(observation_row[0] or 0)
            overdue_observations = int(observation_row[1] or 0)
        retention["supplier_monitor"] = {
            "expiredJobs": expired_jobs,
            "expiredObservations": expired_observations,
            "overdueJobs": overdue_jobs,
            "overdueObservations": overdue_observations,
            "successRetentionSeconds": SUCCESS_HISTORY_RETENTION_SECONDS,
            "failedRetentionSeconds": FAILED_HISTORY_RETENTION_SECONDS,
            "graceSeconds": HISTORY_PRUNE_INTERVAL_SECONDS,
            "maxAgePastRetentionSeconds": max_age_past_retention,
        }
        last_pruned_at = None
        if _table_exists(connection, "supplierMonitorMaintenance"):
            maintenance = connection.execute(
                "SELECT lastPrunedAt FROM supplierMonitorMaintenance WHERE id=1"
            ).fetchone()
            last_pruned_at = None if maintenance is None else int(maintenance[0])
        purge["supplier_monitor"] = {
            "lastPrunedAt": last_pruned_at,
            "ageSeconds": None if last_pruned_at is None else max(0, now - last_pruned_at),
            "expectedIntervalSeconds": HISTORY_PRUNE_INTERVAL_SECONDS,
        }

    if _table_exists(connection, "ebayListingDailyMetrics"):
        row = connection.execute(
            """SELECT
                   SUM(CASE WHEN day < date(?, ?) THEN 1 ELSE 0 END),
                   SUM(CASE WHEN day < date(?, ?) THEN 1 ELSE 0 END),
                   MAX(CASE WHEN day < date(?, ?)
                       THEN CAST(julianday(?) - julianday(day) AS INTEGER) - ?
                       ELSE 0 END)
               FROM ebayListingDailyMetrics""",
            (
                today, f"-{DAILY_METRICS_RETENTION_DAYS} days",
                today, f"-{DAILY_METRICS_RETENTION_DAYS + DAILY_METRICS_RETENTION_GRACE_DAYS} days",
                today, f"-{DAILY_METRICS_RETENTION_DAYS} days",
                today, DAILY_METRICS_RETENTION_DAYS,
            ),
        ).fetchone()
        retention["ebay_listing_daily_metrics"] = {
            "expiredRows": int(row[0] or 0),
            "overdueRows": int(row[1] or 0),
            "retentionDays": DAILY_METRICS_RETENTION_DAYS,
            "graceSeconds": DAILY_METRICS_RETENTION_GRACE_DAYS * 24 * 60 * 60,
            "maxAgePastRetentionSeconds": max(0, int(row[2] or 0)) * 24 * 60 * 60,
        }

    if _table_exists(connection, "ebayAccountDeletionNotifications"):
        cutoff = now - NOTIFICATION_RETENTION_SECONDS
        overdue_cutoff = cutoff - NOTIFICATION_RETENTION_GRACE_SECONDS
        row = connection.execute(
            """SELECT
                   SUM(CASE WHEN received<? THEN 1 ELSE 0 END),
                   SUM(CASE WHEN received<? THEN 1 ELSE 0 END),
                   MAX(CASE WHEN received<? THEN ?-received-? ELSE 0 END)
               FROM ebayAccountDeletionNotifications""",
            (
                cutoff, overdue_cutoff, cutoff,
                now, NOTIFICATION_RETENTION_SECONDS,
            ),
        ).fetchone()
        retention["ebay_account_deletion_notifications"] = {
            "expiredRows": int(row[0] or 0),
            "overdueRows": int(row[1] or 0),
            "retentionSeconds": NOTIFICATION_RETENTION_SECONDS,
            "graceSeconds": NOTIFICATION_RETENTION_GRACE_SECONDS,
            "maxAgePastRetentionSeconds": max(0, int(row[2] or 0)),
        }

    return retention, purge


def collect_snapshot(
    database: str | Path,
    *,
    now: int | None = None,
    filesystem_usage_percent: float | None = None,
) -> dict[str, Any]:
    database_path = Path(database)
    observed_at = int(time.time() if now is None else now)
    today = datetime.fromtimestamp(observed_at, timezone.utc).date().isoformat()
    wal_path = Path(f"{database_path}-wal")
    disk = shutil.disk_usage(database_path.parent)
    usage_percent = (
        (disk.used / disk.total * 100.0) if filesystem_usage_percent is None else filesystem_usage_percent
    )
    with _connect_readonly(database_path) as connection:
        page_size = int(connection.execute("PRAGMA page_size").fetchone()[0])
        page_count = int(connection.execute("PRAGMA page_count").fetchone()[0])
        freelist_count = int(connection.execute("PRAGMA freelist_count").fetchone()[0])
        tables = _table_stats(connection)
        retention, purge = _retention_state(connection, now=observed_at, today=today)
    return {
        "timestamp": observed_at,
        "timestampUtc": datetime.fromtimestamp(observed_at, timezone.utc).isoformat(),
        "database": str(database_path.resolve()),
        "databaseBytes": database_path.stat().st_size,
        "walBytes": wal_path.stat().st_size if wal_path.exists() else 0,
        "filesystem": {
            "path": str(database_path.parent.resolve()),
            "totalBytes": disk.total,
            "usedBytes": disk.used,
            "freeBytes": disk.free,
            "usedPercent": round(float(usage_percent), 2),
        },
        "pageSize": page_size,
        "pageCount": page_count,
        "freelistCount": freelist_count,
        "freelistBytes": freelist_count * page_size,
        "tables": tables,
        "retention": retention,
        "purge": purge,
    }


def load_history(path: str | Path) -> list[dict[str, Any]]:
    history_path = Path(path)
    if not history_path.exists():
        return []
    payload = json.loads(history_path.read_text(encoding="utf-8"))
    if payload.get("version") != HISTORY_VERSION or not isinstance(payload.get("snapshots"), list):
        raise ValueError("unsupported SQLite storage snapshot history")
    return [item for item in payload["snapshots"] if isinstance(item, dict)]


def prune_snapshots(
    snapshots: list[dict[str, Any]], *, now: int, retention_days: int = SNAPSHOT_RETENTION_DAYS
) -> list[dict[str, Any]]:
    cutoff = now - retention_days * 24 * 60 * 60
    retained = [item for item in snapshots if int(item.get("timestamp", 0)) >= cutoff]
    retained.sort(key=lambda item: int(item.get("timestamp", 0)))
    return retained[-MAX_SNAPSHOTS:]


def save_history(path: str | Path, snapshots: list[dict[str, Any]]) -> None:
    history_path = Path(path)
    history_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"version": HISTORY_VERSION, "snapshots": snapshots}
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=history_path.parent, prefix=f".{history_path.name}.", delete=False
    ) as handle:
        json.dump(payload, handle, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        handle.write("\n")
        temporary = Path(handle.name)
    os.replace(temporary, history_path)


def _alert(severity: str, check: str, resource: str, current: Any, reason: str) -> dict[str, Any]:
    return {
        "severity": severity,
        "check": check,
        "resource": resource,
        "current": current,
        "reason": reason,
    }


def _growth_baseline(history: list[dict[str, Any]], now: int) -> dict[str, Any] | None:
    target = now - GROWTH_WINDOW_DAYS * 24 * 60 * 60
    candidates = [item for item in history if int(item.get("timestamp", 0)) <= target]
    return max(candidates, key=lambda item: int(item.get("timestamp", 0)), default=None)


def _overdue_count(state: dict[str, Any]) -> int:
    return sum(int(state.get(field, 0) or 0) for field in ("overdueRows", "overdueJobs"))


def _overdue_persisted_for_grace(
    previous: dict[str, Any] | None,
    current: dict[str, Any],
    key: str,
    grace_seconds: int,
) -> bool:
    if previous is None or _overdue_count(previous.get("retention", {}).get(key, {})) == 0:
        return False
    elapsed = int(current.get("timestamp", 0)) - int(previous.get("timestamp", 0))
    return elapsed >= grace_seconds


def evaluate_snapshot(
    snapshot: dict[str, Any], history: list[dict[str, Any]], thresholds: Thresholds
) -> list[dict[str, Any]]:
    alerts: list[dict[str, Any]] = []
    fs_percent = float(snapshot["filesystem"]["usedPercent"])
    if fs_percent >= thresholds.filesystem_critical_percent:
        alerts.append(_alert("CRITICAL", "filesystem_usage", snapshot["filesystem"]["path"], fs_percent,
                             f">= {thresholds.filesystem_critical_percent}%"))
    elif fs_percent >= thresholds.filesystem_warning_percent:
        alerts.append(_alert("WARNING", "filesystem_usage", snapshot["filesystem"]["path"], fs_percent,
                             f">= {thresholds.filesystem_warning_percent}%"))

    wal_bytes = int(snapshot["walBytes"])
    if wal_bytes >= thresholds.wal_critical_bytes:
        alerts.append(_alert("CRITICAL", "wal_size", f"{snapshot['database']}-wal", wal_bytes,
                             f">= {thresholds.wal_critical_bytes} bytes"))
    elif wal_bytes >= thresholds.wal_warning_bytes:
        alerts.append(_alert("WARNING", "wal_size", f"{snapshot['database']}-wal", wal_bytes,
                             f">= {thresholds.wal_warning_bytes} bytes"))

    baseline = _growth_baseline(history, int(snapshot["timestamp"]))
    if baseline is not None:
        previous_tables = baseline.get("tables", {})
        for table, current in snapshot.get("tables", {}).items():
            previous_bytes = int(previous_tables.get(table, {}).get("totalBytes", 0) or 0)
            current_bytes = int(current.get("totalBytes", 0) or 0)
            if previous_bytes <= 0 or current_bytes <= previous_bytes:
                continue
            growth_bytes = current_bytes - previous_bytes
            growth_percent = growth_bytes / previous_bytes * 100.0
            percentage_eligible = growth_bytes >= PERCENT_GROWTH_MIN_BYTES_BY_TABLE.get(
                table, PERCENT_GROWTH_MIN_BYTES
            )
            critical = growth_bytes >= thresholds.growth_critical_bytes or (
                percentage_eligible and growth_percent >= thresholds.growth_critical_percent
            )
            warning = growth_bytes >= thresholds.growth_warning_bytes or (
                percentage_eligible and growth_percent >= thresholds.growth_warning_percent
            )
            if critical or warning:
                severity = "CRITICAL" if critical else "WARNING"
                alerts.append(_alert(
                    severity, "table_growth", table,
                    {"bytes": growth_bytes, "percent": round(growth_percent, 2)},
                    f"growth over {GROWTH_WINDOW_DAYS} days from {previous_bytes} to {current_bytes} bytes",
                ))

    previous = max(history, key=lambda item: int(item.get("timestamp", 0)), default=None)
    for key, state in snapshot.get("retention", {}).items():
        overdue = _overdue_count(state)
        if overdue:
            grace_seconds = int(state.get("graceSeconds", 0) or 0)
            far_overdue = int(state.get("maxAgePastRetentionSeconds", 0) or 0) >= grace_seconds * 2
            persistent = _overdue_persisted_for_grace(
                previous, snapshot, key, grace_seconds
            )
            severity = "CRITICAL" if far_overdue or persistent else "WARNING"
            alerts.append(_alert(
                severity, "retention", key, overdue,
                "overdue data persists beyond the grace period"
                if persistent else (
                    "data age exceeds retention plus two grace periods"
                    if far_overdue else "data age exceeds retention plus grace period"
                ),
            ))

    supplier_purge = snapshot.get("purge", {}).get("supplier_monitor")
    if supplier_purge:
        age = supplier_purge.get("ageSeconds")
        interval = int(supplier_purge["expectedIntervalSeconds"])
        if age is None:
            alerts.append(_alert("WARNING", "purge_activity", "supplier_monitor", None,
                                 "supplierMonitorMaintenance.lastPrunedAt is missing"))
        elif int(age) >= interval * 4:
            alerts.append(_alert("CRITICAL", "purge_activity", "supplier_monitor", age,
                                 f"lastPrunedAt age >= {interval * 4} seconds"))
        elif int(age) >= interval * 2:
            alerts.append(_alert("WARNING", "purge_activity", "supplier_monitor", age,
                                 f"lastPrunedAt age >= {interval * 2} seconds"))
    return alerts


def result_exit_code(alerts: list[dict[str, Any]]) -> int:
    if any(item["severity"] == "CRITICAL" for item in alerts):
        return CRITICAL
    if alerts:
        return WARNING
    return OK


def record_health_activity(snapshot: dict[str, Any], alerts: list[dict[str, Any]]) -> None:
    timestamp = int(snapshot["timestamp"])
    if not alerts:
        events = [{
            "severity": "OK",
            "check": "sqlite_storage_health",
            "resource": snapshot["database"],
            "current": "ok",
            "reason": "no alert",
            "timestamp": timestamp,
        }]
    else:
        events = [
            {
                "severity": item["severity"],
                "check": item["check"],
                "resource": item["resource"],
                "current": item["current"],
                "reason": item["reason"],
                "timestamp": timestamp,
            }
            for item in alerts
        ]
    for event in events:
        log_activity(
            "[sqlite_storage_health] "
            + json.dumps(event, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        )


def render_human(snapshot: dict[str, Any], alerts: list[dict[str, Any]], *, top: int = 10) -> str:
    code = result_exit_code(alerts)
    status = {OK: "OK", WARNING: "WARNING", CRITICAL: "CRITICAL"}[code]
    lines = [
        f"SQLite storage health: {status}",
        f"timestamp: {snapshot['timestampUtc']}",
        f"database: {snapshot['databaseBytes'] / MIB:.2f} MB",
        f"WAL: {snapshot['walBytes'] / MIB:.2f} MB",
        f"filesystem: {snapshot['filesystem']['usedPercent']:.2f}% used",
        f"pages: {snapshot['pageCount']} (free: {snapshot['freelistCount']})",
        "top tables:",
    ]
    tables = sorted(snapshot["tables"].items(), key=lambda item: item[1]["totalBytes"], reverse=True)[:top]
    for name, state in tables:
        lines.append(
            f"  {name}: rows={state['rows']} table={state['tableBytes'] / MIB:.2f} MB "
            f"indexes={state['indexBytes'] / MIB:.2f} MB total={state['totalBytes'] / MIB:.2f} MB"
        )
    lines.append("alerts:")
    if not alerts:
        lines.append("  none")
    for item in alerts:
        lines.append(
            f"  [{item['severity']}] check={item['check']} resource={item['resource']} "
            f"current={item['current']} reason={item['reason']}"
        )
    return "\n".join(lines)


def run(
    *,
    database: str | Path,
    history_path: str | Path,
    thresholds: Thresholds,
    now: int | None = None,
    output_json: bool = False,
    filesystem_usage_percent: float | None = None,
) -> int:
    observed_at = int(time.time() if now is None else now)
    history = load_history(history_path)
    snapshot = collect_snapshot(
        database, now=observed_at, filesystem_usage_percent=filesystem_usage_percent
    )
    alerts = evaluate_snapshot(snapshot, history, thresholds)
    snapshot["alerts"] = alerts
    save_history(history_path, prune_snapshots([*history, snapshot], now=observed_at))
    record_health_activity(snapshot, alerts)
    if output_json:
        print(json.dumps({"status": result_exit_code(alerts), "snapshot": snapshot}, sort_keys=True))
    else:
        print(render_human(snapshot, alerts))
    return result_exit_code(alerts)


def _parser() -> argparse.ArgumentParser:
    defaults = thresholds_from_environment()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DATABASE_PATH)
    parser.add_argument("--history", type=Path, default=DEFAULT_HISTORY_PATH)
    parser.add_argument("--json", action="store_true", help="Emit one machine-readable JSON document")
    parser.add_argument("--fs-warning", type=float, default=defaults.filesystem_warning_percent)
    parser.add_argument("--fs-critical", type=float, default=defaults.filesystem_critical_percent)
    parser.add_argument("--wal-warning-mb", type=float, default=defaults.wal_warning_bytes / MIB)
    parser.add_argument("--wal-critical-mb", type=float, default=defaults.wal_critical_bytes / MIB)
    parser.add_argument("--growth-warning-percent", type=float, default=defaults.growth_warning_percent)
    parser.add_argument("--growth-critical-percent", type=float, default=defaults.growth_critical_percent)
    parser.add_argument("--growth-warning-mb", type=float, default=defaults.growth_warning_bytes / MIB)
    parser.add_argument("--growth-critical-mb", type=float, default=defaults.growth_critical_bytes / MIB)
    return parser


def main(argv: list[str] | None = None) -> int:
    try:
        args = _parser().parse_args(argv)
        thresholds = Thresholds(
            filesystem_warning_percent=args.fs_warning,
            filesystem_critical_percent=args.fs_critical,
            wal_warning_bytes=int(args.wal_warning_mb * MIB),
            wal_critical_bytes=int(args.wal_critical_mb * MIB),
            growth_warning_percent=args.growth_warning_percent,
            growth_critical_percent=args.growth_critical_percent,
            growth_warning_bytes=int(args.growth_warning_mb * MIB),
            growth_critical_bytes=int(args.growth_critical_mb * MIB),
        )
        if thresholds.filesystem_warning_percent >= thresholds.filesystem_critical_percent:
            raise ValueError("filesystem warning threshold must be below critical")
        if thresholds.wal_warning_bytes >= thresholds.wal_critical_bytes:
            raise ValueError("WAL warning threshold must be below critical")
        return run(
            database=args.database,
            history_path=args.history,
            thresholds=thresholds,
            output_json=args.json,
        )
    except Exception as exc:
        try:
            log_activity(
                "[sqlite_storage_health] "
                + json.dumps(
                    {
                        "severity": "TECHNICAL_ERROR",
                        "check": "sqlite_storage_health",
                        "resource": "monitor",
                        "current": None,
                        "reason": str(exc),
                        "timestamp": int(time.time()),
                    },
                    ensure_ascii=False,
                    separators=(",", ":"),
                    sort_keys=True,
                )
            )
        except Exception:
            pass
        print(f"SQLite storage health: TECHNICAL_ERROR\nerror: {exc}", file=sys.stderr)
        return TECHNICAL_ERROR


if __name__ == "__main__":
    raise SystemExit(main())
