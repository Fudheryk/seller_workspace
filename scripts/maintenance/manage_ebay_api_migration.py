#!/usr/bin/env python3
"""Prepare and evaluate a safe NO API to API shop migration."""

import argparse
import json
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def load_env_file(path: Path) -> None:
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


load_env_file(PROJECT_ROOT / "projects" / "infra" / ".env")

from projects.seller_workspace.core.database import DATABASE  # noqa: E402
from projects.seller_workspace.services.ebay.api_migration import (  # noqa: E402
    ApiMigrationError,
    evaluate_api_migration,
    get_api_migration_state,
    start_api_migration,
)
from projects.seller_workspace.services.ebay.api_cutover import (  # noqa: E402
    ApiCutoverError,
    apply_api_cutover,
    build_api_cutover_dry_run,
    rollback_api_cutover,
)
from projects.seller_workspace.services.ebay.api_cutover_verification import (  # noqa: E402
    verify_api_cutover_pilot,
)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Prepare or evaluate a NO API to API migration without enabling "
            "eBay writes or changing the shop update channel."
        )
    )
    parser.add_argument(
        "command",
        choices=(
            "status", "start", "evaluate", "plan", "cutover", "verify",
            "rollback",
        ),
    )
    parser.add_argument("--shop-id", type=int, required=True)
    parser.add_argument("--database", default=DATABASE)
    parser.add_argument("--max-baseline-age-hours", type=int, default=24)
    parser.add_argument("--confirm")
    parser.add_argument(
        "--pilot-ebay-id",
        help="Existing reconciled Item ID used for the one-listing API pilot",
    )
    args = parser.parse_args(argv)
    try:
        if args.command == "rollback":
            pilot = rollback_api_cutover(
                args.shop_id, args.confirm or "", database=args.database
            )
            print(json.dumps(pilot.to_dict(), ensure_ascii=False, indent=2))
            print("Manual CSV writer restored; no eBay call was performed")
            return 0
        if args.command == "verify":
            verification = verify_api_cutover_pilot(
                args.shop_id, database=args.database
            )
            print(json.dumps(verification.to_dict(), ensure_ascii=False, indent=2))
            if verification.matched:
                print("Pilot verified; the one-listing write lock is released")
                return 0
            print("Pilot mismatch; API writes remain blocked and Review was opened")
            return 2
        if args.command in {"plan", "cutover"}:
            if not args.pilot_ebay_id:
                parser.error(f"{args.command} requires --pilot-ebay-id")
        if args.command == "cutover":
            pilot = apply_api_cutover(
                args.shop_id,
                args.pilot_ebay_id,
                args.confirm or "",
                database=args.database,
            )
            print(json.dumps(pilot.to_dict(), ensure_ascii=False, indent=2))
            print("Local API writer cutover completed; no eBay call was performed")
            print("Automatic synchronization remains disabled pending pilot verification")
            return 0
        if args.command == "plan":
            plan = build_api_cutover_dry_run(
                args.shop_id, args.pilot_ebay_id, database=args.database
            )
            print(json.dumps(plan.to_dict(), ensure_ascii=False, indent=2))
            print("No local state or eBay write was performed")
            return 0 if plan.allowed else 2
        if args.command == "start":
            expected = f"START-API-MIGRATION-{args.shop_id}"
            if args.confirm != expected:
                parser.error(f"start requires --confirm {expected}")
            state = start_api_migration(
                args.shop_id,
                max_baseline_age_seconds=args.max_baseline_age_hours * 3600,
                database=args.database,
            )
        elif args.command == "evaluate":
            state = evaluate_api_migration(args.shop_id, database=args.database)
        else:
            state = get_api_migration_state(args.shop_id, database=args.database)
    except (ApiMigrationError, ApiCutoverError) as exc:
        parser.error(str(exc))
    print(json.dumps(state.to_dict(), ensure_ascii=False, indent=2))
    print("No eBay write or API cutover was performed")
    if state.state == "api_pending_oauth":
        print("Next: generate the seller OAuth URL, then wait for discovery")
    elif state.state == "reconciling":
        print("Resolve the reported differences before any API activation")
    elif state.state == "ready_for_cutover":
        print("Reconciliation passed; API activation still requires a separate command")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
