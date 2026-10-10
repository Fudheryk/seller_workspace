#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def load_env_file(path: Path) -> None:
    """Load project settings without overriding service/shell variables."""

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
from projects.seller_workspace.providers.amazon.client import fetch_with_retry  # noqa: E402
from projects.seller_workspace.services.ebay.listing.amazon_source import (  # noqa: E402
    adapt_amazon_response,
    canonicalize_amazon_product_url,
    canonical_product_to_dict,
)
from projects.seller_workspace.services.ebay.listing.models import ListingContractError  # noqa: E402
from projects.seller_workspace.services.ebay.listing.repository import create_product_source  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Capture Amazon product pages as canonical internal products; "
            "does not call a LLM or write to eBay."
        )
    )
    parser.add_argument("--url", action="append", default=[], help="Amazon product URL; repeat for a batch")
    parser.add_argument("--urls-file", type=Path, help="Text file containing one Amazon product URL per line")
    parser.add_argument("--persist", action="store_true", help="Persist source evidence and canonical products in SQLite")
    parser.add_argument("--database", default=DATABASE, help="SQLite database path used with --persist")
    parser.add_argument(
        "--max-retries",
        type=int,
        default=1,
        help="Immediate HTTP attempts per URL (default: 1; scheduled CAPTCHA retries remain separate)",
    )
    parser.add_argument("--output-json", type=Path, help="Write the non-sensitive validation report to this file")
    return parser


def load_urls(direct_urls: list[str], urls_file: Path | None) -> tuple[str, ...]:
    values = list(direct_urls)
    if urls_file:
        try:
            values.extend(
                line.strip()
                for line in urls_file.read_text(encoding="utf-8").splitlines()
                if line.strip() and not line.lstrip().startswith("#")
            )
        except OSError as exc:
            raise ListingContractError(f"unable to read URL file: {urls_file}") from exc
    urls = tuple(dict.fromkeys(canonicalize_amazon_product_url(value)[1] for value in values))
    if not urls:
        raise ListingContractError("provide at least one --url or --urls-file")
    return urls


def run(args: argparse.Namespace) -> int:
    if args.max_retries < 1 or args.max_retries > 3:
        raise ListingContractError("--max-retries must be between 1 and 3")
    urls = load_urls(args.url, args.urls_file)
    results = []
    failure_count = 0
    for url in urls:
        try:
            response = fetch_with_retry(url, max_retries=args.max_retries)
            adapted = adapt_amazon_response(response, url)
            item = {
                "url": url,
                "status": "CANONICALIZED",
                "source": canonical_product_to_dict(adapted.canonical_product),
                "source_hash": adapted.raw_payload["html_sha256"],
            }
            if args.persist:
                stored = create_product_source(
                    adapted.raw_payload,
                    adapted.canonical_product,
                    database=args.database,
                )
                item["capture_id"] = stored.capture_id
                item["product_draft_id"] = stored.product_draft_id
            results.append(item)
        except Exception as exc:
            failure_count += 1
            results.append(
                {
                    "url": url,
                    "status": "FAILED",
                    "error": f"{type(exc).__name__}: {exc}",
                }
            )

    report = {
        "requested": len(urls),
        "canonicalized": len(urls) - failure_count,
        "failed": failure_count,
        "persisted": bool(args.persist),
        "items": results,
    }
    rendered = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True)
    if args.output_json:
        args.output_json.parent.mkdir(parents=True, exist_ok=True)
        args.output_json.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    return 1 if failure_count else 0


def main(argv=None) -> int:
    try:
        return run(build_parser().parse_args(argv))
    except ListingContractError as exc:
        print(f"Contract error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
