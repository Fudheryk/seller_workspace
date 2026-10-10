#!/usr/bin/env python3
import argparse
import os
import smtplib
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime
from email.mime.text import MIMEText
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen

PROJECT_ROOT = Path(__file__).resolve().parents[4]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
os.chdir(PROJECT_ROOT)

from projects.seller_workspace.core.logging import LogLevel, console  # noqa: E402


@dataclass
class CheckResult:
    name: str
    ok: bool
    detail: str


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
        "/generateLinksSheet",
        "/generateExportShop",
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


def run_billing_dispatch_check(timeout_seconds: int) -> CheckResult:
    cmd = [
        str(PROJECT_ROOT / "projects" / "infra" / ".venv" / "bin" / "python"),
        str(PROJECT_ROOT / "scripts" / "maintenance" / "billing_dispatch.py"),
        "--dry-run",
    ]
    try:
        completed = subprocess.run(
            cmd,
            cwd=str(PROJECT_ROOT),
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
        )
        output = (completed.stdout + "\n" + completed.stderr).strip()
        if completed.returncode != 0:
            return CheckResult("billing_dispatch_dry_run", False, output[:300])
        return CheckResult("billing_dispatch_dry_run", True, output[:200] or "OK")
    except Exception as exc:
        return CheckResult("billing_dispatch_dry_run", False, str(exc))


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
    body = f"[OK] Hourly healthcheck passed at {now}\n\n{details}\n"
    message = MIMEText(body, "plain", "utf-8")
    message["Subject"] = "[OK] Project healthcheck"
    message["From"] = sender
    message["To"] = recipient

    with smtplib.SMTP(smtp_server, smtp_port) as server:
        server.starttls()
        server.login(sender, smtp_password)
        server.sendmail(sender, [recipient], message.as_string())


def main(argv=None):
    load_env_file(PROJECT_ROOT / "projects" / "infra" / ".env")
    parser = argparse.ArgumentParser(description="Hourly healthcheck for Google Sheet endpoints and billing dispatch.")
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
                str(PROJECT_ROOT / "scripts" / "app_actions" / "refreshProductsSheet.py"),
                str(PROJECT_ROOT / "scripts" / "app_actions" / "generateLinksSheet.py"),
                str(PROJECT_ROOT / "scripts" / "app_actions" / "generateExportShop.py"),
                str(PROJECT_ROOT / "scripts" / "app_actions" / "crawl_website.py"),
            ],
            args.timeout,
        ),
        run_billing_dispatch_check(args.timeout),
    ]

    failed = [check for check in checks if not check.ok]
    for check in checks:
        level = LogLevel.INFO if check.ok else LogLevel.ERROR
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
