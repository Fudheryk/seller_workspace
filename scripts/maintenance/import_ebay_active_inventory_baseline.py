#!/usr/bin/env python3
"""Generate and import a read-only eBay active inventory migration baseline."""

import argparse
import json
import os
import sys
from dataclasses import asdict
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

from projects.seller_workspace.services.ebay.active_inventory_report import (  # noqa: E402
    EbayActiveInventoryReportClient,
    parse_active_inventory_report,
    persist_active_inventory_baseline,
    wait_for_active_inventory_report,
)
from projects.seller_workspace.services.ebay.client import EbayApiError, EbayConfigurationError  # noqa: E402


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Create, wait for and import an eBay LMS active inventory report "
            "as the read-only API migration baseline. No listing is modified."
        )
    )
    parser.add_argument("--shop-id", type=int, required=True)
    parser.add_argument("--timeout-seconds", type=int, default=180)
    args = parser.parse_args(argv)
    try:
        client = EbayActiveInventoryReportClient(args.shop_id)
        task_id = client.create()
        print(f"eBay active inventory report requested: {task_id}", flush=True)
        task = wait_for_active_inventory_report(
            client, task_id, timeout_seconds=args.timeout_seconds
        )
        print(f"eBay report status: {task.get('status')}", flush=True)
        rows = parse_active_inventory_report(client.download(task_id))
        result = persist_active_inventory_baseline(args.shop_id, task_id, rows)
    except (EbayApiError, EbayConfigurationError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(asdict(result), ensure_ascii=False, indent=2))
    print("No eBay listing write was performed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
