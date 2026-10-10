#!/usr/bin/env python3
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

from projects.seller_workspace.product.unconfirmed_archive import list_captures, maintain_archive


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="List or clean archived HTML sources for AMAZON_UNCONFIRMED decisions."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    list_parser = subparsers.add_parser("list", help="List recent captures and their gzip source files.")
    list_parser.add_argument("--product-id", type=int, help="Limit captures to one product.")
    list_parser.add_argument("--limit", type=int, default=20, help="Maximum captures returned (default: 20).")

    subparsers.add_parser("cleanup", help="Apply retention and disk-size limits immediately.")
    args = parser.parse_args(argv)

    if args.command == "cleanup":
        payload = maintain_archive()
    else:
        payload = list_captures(product_id=args.product_id, limit=args.limit)
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
