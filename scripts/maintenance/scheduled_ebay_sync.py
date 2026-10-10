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

from projects.seller_workspace.core.database import DATABASE, sqlite3  # noqa: E402
from projects.seller_workspace.services.ebay.accounts import is_shop_api_enabled  # noqa: E402
from projects.seller_workspace.shop.sheet_actions import main_generate_export  # noqa: E402


def get_shop_token(shop_id: int) -> str | None:
    with sqlite3.connect(DATABASE) as conn:
        row = conn.execute("SELECT token FROM shopParameters WHERE shopId = ?", (shop_id,)).fetchone()
    return str(row[0]) if row and row[0] else None


def run_scheduled_sync(shop_id: int) -> int:
    if not is_shop_api_enabled(shop_id):
        print(f"Shop {shop_id}: eBay API disabled or account not connected; skipped")
        return 0
    token = get_shop_token(shop_id)
    if not token:
        print(f"Shop {shop_id}: shop token missing", file=sys.stderr)
        return 1
    print(f"Shop {shop_id}: starting scheduled Google Sheet to eBay synchronization")
    return main_generate_export(["--token", token])


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Run the existing shop export workflow through the eBay API.")
    parser.add_argument("--shop-id", type=int, required=True)
    args = parser.parse_args(argv)
    return run_scheduled_sync(args.shop_id)


if __name__ == "__main__":
    raise SystemExit(main())
