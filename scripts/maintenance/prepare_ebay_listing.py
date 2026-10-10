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

from projects.seller_workspace.services.ebay.listing.models import ListingContractError  # noqa: E402
from projects.seller_workspace.services.ebay.listing.repository import create_listing_draft  # noqa: E402
from projects.seller_workspace.services.ebay.listing.validator import ListingValidationError  # noqa: E402
from projects.seller_workspace.services.ebay.listing.workflow import load_development_input, prepare_development_draft  # noqa: E402
from projects.seller_workspace.services.ebay.llm import create_listing_llm_provider  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Prepare an eBay listing draft without publishing it.")
    parser.add_argument("--input-json", type=Path, required=True, help="Canonical source and local metadata JSON")
    parser.add_argument(
        "--llm-mode",
        choices=("mock", "api"),
        default=os.getenv("EBAY_LISTING_LLM_MODE", "mock").strip().lower(),
    )
    parser.add_argument("--category-response-json", type=Path, help="Developer-authored mock response for LLM call 1")
    parser.add_argument("--listing-response-json", type=Path, help="Developer-authored mock response for LLM call 2")
    parser.add_argument("--persist", action="store_true", help="Store the generated draft in SQLite for review")
    parser.add_argument("--shop-id", type=int, help="Required with --persist; owner of the internal draft")
    return parser


def run(args: argparse.Namespace) -> int:
    if args.persist and not args.shop_id:
        raise ListingContractError("--shop-id is required with --persist")
    source = load_development_input(args.input_json)
    provider = create_listing_llm_provider(
        args.llm_mode,
        category_response_path=args.category_response_json,
        listing_response_path=args.listing_response_json,
        api_key=os.getenv("OPENAI_API_KEY", ""),
        category_model=os.getenv("EBAY_LISTING_LLM_CATEGORY_MODEL", "gpt-5.4-nano"),
        fields_model=os.getenv("EBAY_LISTING_LLM_FIELDS_MODEL", "gpt-5.4-nano"),
        fallback_model=os.getenv("EBAY_LISTING_LLM_FALLBACK_MODEL", "gpt-5.4-mini") or None,
        timeout_seconds=float(os.getenv("EBAY_LISTING_LLM_TIMEOUT_SECONDS", "30")),
    )
    draft = prepare_development_draft(source, provider)
    output = draft.to_dict()
    if args.persist:
        stored = create_listing_draft(args.shop_id, draft)
        output["draft_id"] = stored.draft_id
    print(json.dumps(output, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return run(args)
    except (ListingContractError, ListingValidationError, ValueError) as exc:
        print(f"Contract error: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"Technical error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
