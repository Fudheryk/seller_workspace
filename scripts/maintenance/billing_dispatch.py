import argparse
import os
import sys
from datetime import date, timedelta
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
os.chdir(PROJECT_ROOT)


def load_env_file(path: Path):
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


load_env_file(PROJECT_ROOT / "projects" / "infra" / ".env")

from projects.seller_workspace.core.logging import LogLevel, console  # noqa: E402
from projects.seller_workspace.shop.billing_dispatch import dispatch_billing  # noqa: E402

PAYMENT_REMINDERS_ENABLED = False
MONTH_END_REMINDERS_ENABLED = False


def _is_last_day_of_month(current_date: date) -> bool:
    return (current_date + timedelta(days=1)).month != current_date.month


def _is_dispatch_day(current_date: date) -> bool:
    # Billing calendar: invoice on the 5th. Reminder dispatches are paused.
    return current_date.day == 5 or (
        PAYMENT_REMINDERS_ENABLED
        and (current_date.day == 15 or (MONTH_END_REMINDERS_ENABLED and _is_last_day_of_month(current_date)))
    )


def _dispatch_marker_path(dispatch_date: date) -> Path:
    return PROJECT_ROOT / "cache" / f"billing-dispatch-{dispatch_date.isoformat()}.done"


def _dispatch_completed(actions) -> bool:
    return bool(actions) and all(action.get("status") == "updated" for action in actions)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Run scheduled billing dispatch.")
    parser.add_argument("--date", help="Override dispatch date in YYYY-MM-DD format.")
    parser.add_argument("--dry-run", action="store_true", help="Compute actions without sending emails.")
    parser.add_argument("--force", action="store_true", help="Ignore the already-sent marker and dispatch again.")
    parser.add_argument(
        "--dry-run-email",
        help="Send dry-run preview emails (with fictive PDFs) to this recipient.",
    )
    parser.add_argument(
        "--dry-run-real-invoices",
        action="store_true",
        help="Attach real invoice PDFs to dry-run preview emails instead of the fictive PDF.",
    )
    args = parser.parse_args(argv)
    if args.dry_run_real_invoices and not args.dry_run_email:
        parser.error("--dry-run-real-invoices requires --dry-run-email")
    if args.dry_run_email and not args.dry_run:
        # Safety guard: preview email implies test mode, never live-send to clients.
        args.dry_run = True
        console(LogLevel.INFO, "dry-run forced because --dry-run-email is set", False)

    today = date.fromisoformat(args.date) if args.date else date.today()
    if not _is_dispatch_day(today):
        console(LogLevel.INFO, f"Billing dispatch skipped for {today} (not a dispatch day)", False)
        return 0

    marker_path = _dispatch_marker_path(today)
    if not args.dry_run and marker_path.exists() and not args.force:
        console(LogLevel.INFO, f"Billing dispatch skipped for {today} (already sent)", False)
        return 0
    if not args.dry_run and marker_path.exists() and args.force:
        console(LogLevel.WARN, f"Billing dispatch forced for {today} despite existing marker", False)

    actions = dispatch_billing(
        today=today,
        dry_run=args.dry_run,
        dry_run_notify_email=args.dry_run_email,
        dry_run_real_invoices=args.dry_run_real_invoices,
    )
    if not args.dry_run:
        if not _dispatch_completed(actions):
            console(LogLevel.ERROR, f"Billing dispatch {today} incomplete, marker not written: {actions}", False)
            return 1
        marker_path.parent.mkdir(parents=True, exist_ok=True)
        marker_path.write_text(f"sent_at={date.today().isoformat()}\n", encoding="utf-8")
    console(LogLevel.INFO, f"Billing dispatch {today}: {actions}", False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
