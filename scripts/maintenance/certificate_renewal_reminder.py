#!/usr/bin/env python3
import argparse
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
os.chdir(PROJECT_ROOT)

from projects.seller_workspace.services.certificate_reminder import (  # noqa: E402
    DEFAULT_DOMAIN,
    DEFAULT_IP,
    DEFAULT_PORT,
    DEFAULT_REMINDER_DAYS,
    configured_recipient,
    fetch_certificate_status,
    marker_path,
    reminder_stage,
    send_renewal_reminder,
)
from projects.seller_workspace.services.email import _load_env_file  # noqa: E402


def main(argv=None):
    _load_env_file(PROJECT_ROOT / "projects" / "infra" / ".env")
    parser = argparse.ArgumentParser(description="Send staged Let's Encrypt certificate renewal reminders.")
    parser.add_argument("--domain", default=os.getenv("LE_CERT_DOMAIN", DEFAULT_DOMAIN))
    parser.add_argument("--ip", default=os.getenv("LE_CERT_EXPECTED_IP", DEFAULT_IP))
    parser.add_argument("--port", type=int, default=int(os.getenv("LE_CERT_PORT", str(DEFAULT_PORT))))
    parser.add_argument(
        "--days",
        type=int,
        default=int(os.getenv("LE_RENEWAL_REMINDER_DAYS", str(DEFAULT_REMINDER_DAYS))),
    )
    parser.add_argument("--email", default=None)
    parser.add_argument("--force", action="store_true", help="Send an email even outside the reminder window.")
    parser.add_argument("--dry-run", action="store_true", help="Display status without sending an email.")
    args = parser.parse_args(argv)

    status = fetch_certificate_status(args.domain, args.port)
    resolved = ",".join(status.resolved_ips)
    print(
        f"domain={status.domain} ip_expected={args.ip} ip_resolved={resolved} "
        f"port={status.port} expires={status.expires_at.isoformat()} days_remaining={status.days_remaining}"
    )
    stage = reminder_stage(status.days_remaining, args.days)
    if args.force and stage is None:
        stage = "forced"
    if stage is None:
        print(f"No reminder required before {args.days} remaining days.")
        return 0

    state_path = marker_path(status, stage)
    if state_path.exists() and not args.force:
        print(f"Reminder already sent for stage {stage}: {state_path}")
        return 0
    if args.dry_run:
        print(f"Reminder would be sent for stage {stage} to {args.email or configured_recipient()}.")
        return 0

    recipient = args.email or configured_recipient()
    send_renewal_reminder(status, args.ip, recipient)
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(f"recipient={recipient}\n", encoding="utf-8")
    print(f"Reminder sent for stage {stage} to {recipient}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
