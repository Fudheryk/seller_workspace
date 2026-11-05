#!/usr/bin/env python3
import argparse
import os
import sqlite3
import smtplib
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from email.mime.text import MIMEText
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen
from zoneinfo import ZoneInfo

PROJECT_ROOT = Path(__file__).resolve().parents[4]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
os.chdir(PROJECT_ROOT)

from projects.seller_workspace.core.logging import LogLevel, console  # noqa: E402
from projects.seller_workspace.core.database import DATABASE  # noqa: E402
from projects.seller_workspace.scripts.maintenance import (  # noqa: E402
    check_sqlite_storage_health as sqlite_health,
)
from projects.seller_workspace.services.ebay.marketplace_calendar import (  # noqa: E402
    last_completed_civil_day,
    traffic_daily_authorized,
)


OPERATIONAL_EVENT_WINDOW_SECONDS = 24 * 60 * 60
OPERATIONAL_TASK_OVERDUE_GRACE_SECONDS = 6 * 60 * 60
DAILY_TRAFFIC_GRACE_HOUR = 8
EXPECTED_TERMINAL_SUPPLIER_ERRORS = frozenset({"SOURCE_NO_LONGER_MONITORED"})


@dataclass
class CheckResult:
    name: str
    ok: bool
    detail: str
    severity: str = "OK"


def load_env_file(path: Path):
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def run_http_check(base_url: str, route: str, timeout_seconds: int) -> CheckResult:
    url = f"{base_url.rstrip('/')}/{route}"
    try:
        with urlopen(url, timeout=timeout_seconds) as response:
            body = response.read().decode("utf-8", errors="replace")
            if response.status != 200:
                return CheckResult(route, False, f"HTTP {response.status}: {body[:200]}")
            if "erreur" in body.lower():
                return CheckResult(route, False, body[:200])
            return CheckResult(route, True, body[:200] or "OK")
    except URLError as exc:
        return CheckResult(route, False, f"URLError: {exc}")
    except Exception as exc:
        return CheckResult(route, False, f"Exception: {exc}")


def run_routes_check(base_url: str, timeout_seconds: int) -> CheckResult:
    expected_routes = [
        "/crawl",
    ]
    url = f"{base_url.rstrip('/')}/routes"
    try:
        with urlopen(url, timeout=timeout_seconds) as response:
            body = response.read().decode("utf-8", errors="replace")
            if response.status != 200:
                return CheckResult("routes_check", False, f"HTTP {response.status}")
            missing = [route for route in expected_routes if route not in body]
            if missing:
                return CheckResult("routes_check", False, f"routes manquantes: {missing}")
            return CheckResult("routes_check", True, "all required routes registered")
    except Exception as exc:
        return CheckResult("routes_check", False, str(exc))


def run_command_check(name: str, command: list[str], timeout_seconds: int) -> CheckResult:
    try:
        completed = subprocess.run(
            command,
            cwd=str(PROJECT_ROOT),
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
        )
        output = (completed.stdout + "\n" + completed.stderr).strip()
        if completed.returncode != 0:
            return CheckResult(name, False, output[:300] or f"exit={completed.returncode}")
        return CheckResult(name, True, output[:200] or "OK")
    except Exception as exc:
        return CheckResult(name, False, str(exc))


def run_sqlite_storage_health_check(
    history_path: Path = sqlite_health.DEFAULT_HISTORY_PATH,
    *,
    now: int | None = None,
    maximum_age_seconds: int = 30 * 60 * 60,
) -> CheckResult:
    observed_at = int(time.time() if now is None else now)
    try:
        history = sqlite_health.load_history(history_path)
        if not history:
            return CheckResult(
                "sqlite_storage_health", False, "TECHNICAL_ERROR: no storage snapshot", "TECHNICAL_ERROR"
            )
        snapshot = max(history, key=lambda item: int(item.get("timestamp", 0)))
        age = observed_at - int(snapshot.get("timestamp", 0))
        if age < 0 or age > maximum_age_seconds:
            return CheckResult(
                "sqlite_storage_health",
                False,
                f"TECHNICAL_ERROR: latest snapshot age is {age} seconds",
                "TECHNICAL_ERROR",
            )
        alerts = snapshot.get("alerts", [])
        code = sqlite_health.result_exit_code(alerts)
        if code == sqlite_health.CRITICAL:
            return CheckResult(
                "sqlite_storage_health", False,
                sqlite_health.render_human(snapshot, alerts, top=0), "CRITICAL",
            )
        if code == sqlite_health.WARNING:
            return CheckResult(
                "sqlite_storage_health", True,
                sqlite_health.render_human(snapshot, alerts, top=0), "WARNING",
            )
        return CheckResult("sqlite_storage_health", True, "latest snapshot OK", "OK")
    except Exception as exc:
        return CheckResult(
            "sqlite_storage_health", False, f"TECHNICAL_ERROR: {exc}", "TECHNICAL_ERROR"
        )


def _readonly_database(database: str | Path) -> sqlite3.Connection:
    path = Path(database).resolve()
    connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    return connection


def _daily_traffic_retry_still_ahead(conn, shop_id: int, marketplace_id: str, day: str, now: int) -> bool:
    row = conn.execute(
        """
        SELECT 1 FROM ebayListingDailyTrafficRetries
        WHERE shopId=? AND marketplaceId=? AND day=? AND status='pending'
          AND nextRetryAt IS NOT NULL AND nextRetryAt>?
        """,
        (int(shop_id), marketplace_id, day, int(now)),
    ).fetchone()
    return row is not None


def run_operational_events_check(
    database: str | Path = DATABASE,
    *,
    now: int | None = None,
    window_seconds: int = OPERATIONAL_EVENT_WINDOW_SECONDS,
) -> CheckResult:
    """Report recent errors and unresolved operational blockers without mutating state.

    Recent immutable audit events are warnings: they appear in the 12:15
    heartbeat but do not make the hourly Health fail. A missing final Traffic
    day after the daily collector grace period is an active service failure and
    therefore makes the global Health fail through its existing email path.
    A day whose next daily retry is still ahead is not that failure.
    """

    observed_at = int(time.time() if now is None else now)
    cutoff = observed_at - max(1, int(window_seconds))
    warnings: list[str] = []
    critical: list[str] = []
    try:
        with _readonly_database(database) as conn:
            audit_rows = conn.execute(
                """
                SELECT category, action, subjectId, created
                FROM ebayActivityEvents
                WHERE created>=? AND lower(outcome) IN ('error','failed','warning')
                ORDER BY created DESC, id DESC
                """,
                (cutoff,),
            ).fetchall()
            if audit_rows:
                samples = ", ".join(
                    f"{row['category']}/{row['action']}:{row['subjectId'] or '-'}"
                    for row in audit_rows[:5]
                )
                warnings.append(f"audit events={len(audit_rows)} [{samples}]")

            due_retry = conn.execute(
                """
                SELECT COUNT(*) AS total, MIN(day) AS oldest
                FROM ebayListingPerformanceRetries
                WHERE status='pending' AND nextRetryAt IS NOT NULL AND nextRetryAt<=?
                """,
                (observed_at,),
            ).fetchone()
            if due_retry and int(due_retry["total"] or 0):
                warnings.append(
                    f"overdue performance retries={int(due_retry['total'])} "
                    f"(oldest={due_retry['oldest']})"
                )

            ad_tasks = conn.execute(
                """
                SELECT COUNT(*) AS total, MIN(day) AS oldest
                FROM ebayListingAdReportTasks
                WHERE (status='failed' AND updated>=?)
                   OR (status IN ('awaiting','retry') AND nextRetryAt IS NOT NULL
                       AND nextRetryAt<=?)
                """,
                (cutoff, observed_at - OPERATIONAL_TASK_OVERDUE_GRACE_SECONDS),
            ).fetchone()
            if ad_tasks and int(ad_tasks["total"] or 0):
                warnings.append(
                    f"stalled advertising reports={int(ad_tasks['total'])} "
                    f"(oldest={ad_tasks['oldest']})"
                )

            placeholders = ",".join("?" for _item in EXPECTED_TERMINAL_SUPPLIER_ERRORS)
            supplier_rows = conn.execute(
                f"""
                SELECT j.id, j.productId, j.lastErrorCode
                FROM supplierMonitorJobs j
                WHERE j.status='failed' AND j.completedAt>=?
                  AND IFNULL(j.lastErrorCode, '') NOT IN ({placeholders})
                  AND EXISTS (
                      SELECT 1 FROM listings l
                      WHERE l.shopId=j.shopId AND l.productId=j.productId
                  )
                  AND NOT EXISTS (
                      SELECT 1 FROM supplierMonitorJobs newer
                      WHERE newer.shopId=j.shopId AND newer.productId=j.productId
                        AND newer.jobKind=j.jobKind AND newer.id>j.id
                        AND newer.status='succeeded'
                  )
                ORDER BY j.completedAt DESC, j.id DESC
                """,
                (cutoff, *sorted(EXPECTED_TERMINAL_SUPPLIER_ERRORS)),
            ).fetchall()
            if supplier_rows:
                samples = ", ".join(
                    f"product {row['productId']}:{row['lastErrorCode'] or 'UNKNOWN'}"
                    for row in supplier_rows[:5]
                )
                warnings.append(f"active supplier failures={len(supplier_rows)} [{samples}]")

            observation_rows = conn.execute(
                """
                SELECT o.id, o.productId, IFNULL(o.applyError, '') AS applyError
                FROM supplierMonitorObservations o
                JOIN supplierMonitorJobs j ON j.id=o.jobId
                WHERE o.applyStatus='failed' AND o.receivedAt>=?
                  AND EXISTS (
                      SELECT 1 FROM listings l
                      WHERE l.shopId=j.shopId AND l.productId=o.productId
                  )
                  AND NOT EXISTS (
                      SELECT 1 FROM supplierMonitorObservations newer
                      WHERE newer.productId=o.productId AND newer.id>o.id
                        AND newer.applyStatus='applied'
                  )
                ORDER BY o.receivedAt DESC, o.id DESC
                """,
                (cutoff,),
            ).fetchall()
            if observation_rows:
                samples = ", ".join(
                    f"product {row['productId']}:{str(row['applyError'])[:60] or 'UNKNOWN'}"
                    for row in observation_rows[:5]
                )
                warnings.append(
                    f"unresolved supplier observations={len(observation_rows)} [{samples}]"
                )

            paris_now = datetime.fromtimestamp(observed_at, ZoneInfo("Europe/Paris"))
            if paris_now.hour >= DAILY_TRAFFIC_GRACE_HOUR:
                expected_pairs = conn.execute(
                    """
                    SELECT DISTINCT d.shopId, d.marketplaceId
                    FROM ebayDiscoveredListings d
                    JOIN shopEbayAccounts a ON a.shopId=d.shopId AND a.enabled=1
                    WHERE d.remoteState='active'
                    ORDER BY d.shopId, d.marketplaceId
                    """
                ).fetchall()
                missing: list[str] = []
                waiting: list[str] = []
                moment = datetime.fromtimestamp(observed_at, timezone.utc)
                retry_table = conn.execute(
                    """
                    SELECT 1 FROM sqlite_master
                    WHERE type='table' AND name='ebayListingDailyTrafficRetries'
                    """
                ).fetchone()
                for row in expected_pairs:
                    market = str(row["marketplaceId"] or "")
                    if not traffic_daily_authorized(market):
                        continue
                    day = last_completed_civil_day(market, moment).isoformat()
                    stored = conn.execute(
                        """
                        SELECT status FROM ebayListingTrafficDays
                        WHERE shopId=? AND marketplaceId=? AND day=?
                        """,
                        (int(row["shopId"]), market, day),
                    ).fetchone()
                    if stored is not None and str(stored["status"]) == "validated":
                        continue
                    status = "missing" if stored is None else str(stored["status"])
                    label = f"shop {row['shopId']} {market} {day}:{status}"
                    if retry_table and _daily_traffic_retry_still_ahead(
                        conn, int(row["shopId"]), market, day, observed_at,
                    ):
                        waiting.append(label)
                    else:
                        missing.append(label)
                if waiting:
                    warnings.append("daily traffic retry scheduled [" + ", ".join(waiting) + "]")
                if missing:
                    critical.append("daily traffic not validated [" + ", ".join(missing) + "]")
    except Exception as exc:
        return CheckResult(
            "operational_events", False, f"TECHNICAL_ERROR: {exc}", "TECHNICAL_ERROR"
        )

    if critical:
        detail = "; ".join(critical + warnings)
        return CheckResult("operational_events", False, detail, "CRITICAL")
    if warnings:
        return CheckResult("operational_events", True, "; ".join(warnings), "WARNING")
    return CheckResult("operational_events", True, "no active operational errors", "OK")


def send_alert_email(recipient: str, failed_checks: list[CheckResult]):
    sender = os.getenv("SMTP_SENDER", "robot-alert-app@gmx.com")
    smtp_password = os.getenv("SMTP_PASSWORD", "")
    smtp_server = os.getenv("SMTP_SERVER", "mail.gmx.com")
    smtp_port = int(os.getenv("SMTP_PORT", "587"))
    if not smtp_password:
        raise RuntimeError("SMTP_PASSWORD manquant pour envoyer l'alerte healthcheck")

    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    details = "\n".join(f"- {check.name}: {check.detail}" for check in failed_checks)
    body = f"[NOK] Hourly healthcheck failed at {now}\n\n{details}\n"
    message = MIMEText(body, "plain", "utf-8")
    message["Subject"] = "[ALERT] Project healthcheck NOK"
    message["From"] = sender
    message["To"] = recipient

    with smtplib.SMTP(smtp_server, smtp_port) as server:
        server.starttls()
        server.login(sender, smtp_password)
        server.sendmail(sender, [recipient], message.as_string())


def send_ok_email(recipient: str, checks: list[CheckResult]):
    sender = os.getenv("SMTP_SENDER", "robot-alert-app@gmx.com")
    smtp_password = os.getenv("SMTP_PASSWORD", "")
    smtp_server = os.getenv("SMTP_SERVER", "mail.gmx.com")
    smtp_port = int(os.getenv("SMTP_PORT", "587"))
    if not smtp_password:
        raise RuntimeError("SMTP_PASSWORD manquant pour envoyer le heartbeat OK")

    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    details = "\n".join(f"- {check.name}: {check.detail}" for check in checks)
    warning = any(check.severity == "WARNING" for check in checks)
    label = "WARNING" if warning else "OK"
    body = f"[{label}] Hourly healthcheck passed at {now}\n\n{details}\n"
    message = MIMEText(body, "plain", "utf-8")
    message["Subject"] = f"[{label}] Project healthcheck"
    message["From"] = sender
    message["To"] = recipient

    with smtplib.SMTP(smtp_server, smtp_port) as server:
        server.starttls()
        server.login(sender, smtp_password)
        server.sendmail(sender, [recipient], message.as_string())


def main(argv=None):
    load_env_file(PROJECT_ROOT / "projects" / "infra" / ".env")
    parser = argparse.ArgumentParser(description="Hourly healthcheck for the seller workspace.")
    parser.add_argument("--base-url", default=os.getenv("HEALTHCHECK_BASE_URL", "http://127.0.0.1:5000"))
    parser.add_argument("--timeout", type=int, default=int(os.getenv("HEALTHCHECK_TIMEOUT", "120")))
    parser.add_argument("--alert-email", default=os.getenv("HEALTHCHECK_ALERT_EMAIL", "frederic.gilgarcia@gmail.com"))
    parser.add_argument("--notify-ok", action="store_true", help="Send an OK heartbeat email when all checks pass.")
    args = parser.parse_args(argv)

    checks = [
        run_command_check("project_flask_service", ["systemctl", "is-active", "project-flask.service"], args.timeout),
        run_http_check(args.base_url, "data", args.timeout),
        run_routes_check(args.base_url, args.timeout),
        run_command_check(
            "py_compile_actions",
            [
                str(PROJECT_ROOT / "projects" / "infra" / ".venv" / "bin" / "python"),
                "-m",
                "py_compile",
                str(PROJECT_ROOT / "projects" / "seller_workspace" / "scripts" / "app_actions" / "crawl_website.py"),
            ],
            args.timeout,
        ),
        run_sqlite_storage_health_check(),
        run_operational_events_check(),
    ]

    failed = [check for check in checks if not check.ok]
    for check in checks:
        level = LogLevel.WARN if check.severity == "WARNING" else (LogLevel.INFO if check.ok else LogLevel.ERROR)
        console(level, f"[healthcheck] {check.name}: {check.detail}", False)

    if failed:
        try:
            send_alert_email(args.alert_email, failed)
            console(LogLevel.ERROR, f"Healthcheck NOK: alerte envoyée à {args.alert_email}", False)
        except Exception as exc:
            console(LogLevel.ERROR, f"Healthcheck NOK + échec envoi alerte: {exc}", False)
        return 1

    if args.notify_ok:
        try:
            send_ok_email(args.alert_email, checks)
            console(LogLevel.INFO, f"Healthcheck OK: heartbeat envoyé à {args.alert_email}", False)
        except Exception as exc:
            console(LogLevel.ERROR, f"Healthcheck OK mais échec envoi heartbeat: {exc}", False)
            return 1

    console(LogLevel.INFO, "Healthcheck OK (all checks passed)", False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
