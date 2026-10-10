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
from projects.seller_workspace.services.ebay.listing.models import ListingContractError, SUPPORTED_MARKETPLACES  # noqa: E402
from projects.seller_workspace.services.ebay.listing.validator import (  # noqa: E402
    ListingValidationError,
    validate_category_resolution,
)
from projects.seller_workspace.services.ebay.listing.workflow import (  # noqa: E402
    build_persisted_category_request,
    build_persisted_listing_request,
    prepare_persisted_listing_draft,
)
from projects.seller_workspace.services.ebay.llm import create_listing_llm_provider  # noqa: E402
from projects.seller_workspace.services.ebay.llm.prompt_contracts import (  # noqa: E402
    category_prompt_contract,
    listing_fields_prompt_contract,
    render_chat_prompt,
)
from projects.seller_workspace.services.ebay.taxonomy.client import EbayTaxonomyClient  # noqa: E402
from projects.seller_workspace.services.ebay.taxonomy.repository import TaxonomyRepository  # noqa: E402
from projects.seller_workspace.services.ebay.taxonomy.resolver import LazyTaxonomyResolver  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Prepare a persisted internal eBay listing draft through lazy Taxonomy and two LLM steps; "
            "never writes to eBay."
        )
    )
    parser.add_argument("--product-draft-id", type=int, required=True, help="Canonical ebayProductDrafts ID")
    parser.add_argument("--shop-id", type=int, help="Required for stage=draft; owner of the internal listing draft")
    parser.add_argument("--marketplace", choices=sorted(SUPPORTED_MARKETPLACES), required=True)
    parser.add_argument(
        "--taxonomy-query",
        help="Optional localized product-type query; defaults to the canonical source title",
    )
    parser.add_argument(
        "--stage",
        choices=("category-context", "category-prompt", "listing-context", "listing-prompt", "draft"),
        default="draft",
        help="Generate Chat/API contexts or prompts, or persist the complete internal draft",
    )
    parser.add_argument(
        "--llm-mode",
        choices=("mock", "api"),
        default=os.getenv("EBAY_LISTING_LLM_MODE", "mock").strip().lower(),
    )
    parser.add_argument("--category-response-json", type=Path, help="Manual mock response for category selection")
    parser.add_argument("--listing-response-json", type=Path, help="Manual mock response for listing fields")
    parser.add_argument("--database", default=DATABASE, help="SQLite database path")
    parser.add_argument("--output-json", type=Path, help="Also write the result/context JSON to this file")
    parser.add_argument("--output-prompt", type=Path, help="Also write a generated Chat prompt to this text file")
    return parser


def create_provider(args):
    listing_response_path = args.listing_response_json
    if (
        args.llm_mode == "mock"
        and args.stage in {"listing-context", "listing-prompt"}
        and listing_response_path is None
    ):
        # The provider contract requires both paths, but stage=listing-context
        # invokes category resolution only.
        listing_response_path = args.category_response_json
    return create_listing_llm_provider(
        args.llm_mode,
        category_response_path=args.category_response_json,
        listing_response_path=listing_response_path,
        api_key=os.getenv("OPENAI_API_KEY", ""),
        category_model=os.getenv("EBAY_LISTING_LLM_CATEGORY_MODEL", "gpt-5.4-nano"),
        fields_model=os.getenv("EBAY_LISTING_LLM_FIELDS_MODEL", "gpt-5.4-nano"),
        fallback_model=os.getenv("EBAY_LISTING_LLM_FALLBACK_MODEL", "gpt-5.4-mini") or None,
        timeout_seconds=float(os.getenv("EBAY_LISTING_LLM_TIMEOUT_SECONDS", "30")),
    )


def create_taxonomy(database):
    return LazyTaxonomyResolver(TaxonomyRepository(database), EbayTaxonomyClient())


def run(args: argparse.Namespace) -> int:
    if args.product_draft_id <= 0:
        raise ListingContractError("--product-draft-id must be greater than zero")
    if args.stage == "draft" and (args.shop_id is None or args.shop_id <= 0):
        raise ListingContractError("--shop-id is required and must be greater than zero for stage=draft")
    if args.llm_mode == "mock":
        if args.stage in {"listing-context", "listing-prompt", "draft"} and args.category_response_json is None:
            raise ListingContractError("mock listing-context/listing-prompt/draft requires --category-response-json")
        if args.stage == "draft" and args.listing_response_json is None:
            raise ListingContractError("mock draft requires --listing-response-json")

    taxonomy = create_taxonomy(args.database)
    category_request = build_persisted_category_request(
        args.product_draft_id,
        args.marketplace,
        taxonomy,
        taxonomy_query=args.taxonomy_query,
        database=args.database,
    )
    if args.stage == "category-context":
        return render({"stage": "CATEGORY", "request": category_request.to_dict()}, args.output_json)
    if args.stage == "category-prompt":
        prompt = render_chat_prompt(category_prompt_contract(category_request))
        return render_text(prompt, getattr(args, "output_prompt", None))

    provider = create_provider(args)
    if args.stage == "draft":
        stored = prepare_persisted_listing_draft(
            args.product_draft_id,
            args.shop_id,
            args.marketplace,
            provider,
            taxonomy,
            taxonomy_query=args.taxonomy_query,
            reuse_validated_category=args.llm_mode != "mock",
            database=args.database,
        )
        return render(
            {
                "stage": "DRAFT",
                "draft_id": stored.draft_id,
                "product_draft_id": args.product_draft_id,
                "shop_id": stored.shop_id,
                "marketplace_id": stored.marketplace_id,
                "status": stored.status,
            },
            args.output_json,
        )

    category = provider.resolve_category(category_request)
    validate_category_resolution(category_request, category)
    listing_request = build_persisted_listing_request(category_request, category, taxonomy)
    if args.stage in {"listing-context", "listing-prompt"}:
        if args.stage == "listing-prompt":
            prompt = render_chat_prompt(listing_fields_prompt_contract(listing_request))
            return render_text(prompt, getattr(args, "output_prompt", None))
        return render(
            {
                "stage": "FIELDS",
                "selected_category": category.__dict__,
                "request": listing_request.to_dict(),
            },
            args.output_json,
        )

    raise ListingContractError(f"unsupported stage: {args.stage}")


def render(payload: dict, output_path: Path | None) -> int:
    content = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if output_path:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(content, encoding="utf-8")
    print(content, end="")
    return 0


def render_text(content: str, output_path: Path | None) -> int:
    if output_path:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(content, encoding="utf-8")
    print(content, end="")
    return 0


def main(argv=None) -> int:
    try:
        return run(build_parser().parse_args(argv))
    except (ListingContractError, ListingValidationError, ValueError) as exc:
        print(f"Contract error: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"Technical error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
