#!/usr/bin/env python3
import argparse
import json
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

from projects.seller_workspace.services.ebay.listing_audit import audit_shop_seller_listings  # noqa: E402


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Read active listings from the connected eBay seller and compare "
            "them with local API routes. This command never writes to eBay."
        )
    )
    parser.add_argument("--shop-id", type=int, required=True)
    parser.add_argument("--database", default=None)
    parser.add_argument("--output-json", type=Path)
    args = parser.parse_args(argv)
    kwargs = {"database": args.database} if args.database else {}
    payload = audit_shop_seller_listings(args.shop_id, **kwargs).to_dict()
    rendered = json.dumps(payload, ensure_ascii=False, indent=2)
    print(rendered)
    if args.output_json:
        args.output_json.parent.mkdir(parents=True, exist_ok=True)
        args.output_json.write_text(rendered + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
