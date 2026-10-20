#!/usr/bin/env python3
import argparse
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
os.chdir(PROJECT_ROOT)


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

def run_scheduled_sync(shop_id: int) -> int:
    print(
        "Google Sheet to eBay synchronization is retired; "
        "use ebay_sync_dispatcher.py",
        file=sys.stderr,
    )
    return 2


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Run the existing shop export workflow through the eBay API.")
    parser.add_argument("--shop-id", type=int, required=True)
    args = parser.parse_args(argv)
    return run_scheduled_sync(args.shop_id)


if __name__ == "__main__":
    raise SystemExit(main())
