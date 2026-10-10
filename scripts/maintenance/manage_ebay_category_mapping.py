#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import asdict
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from projects.seller_workspace.core.database import DATABASE  # noqa: E402
from projects.seller_workspace.services.ebay.listing.models import ListingContractError, SUPPORTED_MARKETPLACES  # noqa: E402
from projects.seller_workspace.services.ebay.taxonomy.client import EbayTaxonomyClient  # noqa: E402
from projects.seller_workspace.services.ebay.taxonomy.repository import TaxonomyRepository  # noqa: E402
from projects.seller_workspace.services.ebay.taxonomy.resolver import (  # noqa: E402
    VALIDATED_CATEGORY_MAPPING_MIN_COUNT,
    LazyTaxonomyResolver,
    normalize_taxonomy_query,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Manage explicit provider/product-type to eBay category mappings; "
            "never creates or publishes a listing."
        )
    )
    parser.add_argument("--database", default=DATABASE, help="SQLite database path")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="List mappings and whether their validation threshold is met")
    validate = commands.add_parser(
        "validate",
        help="Confirm one mapping after human review; repeat on another reviewed product to make it reusable",
    )
    validate.add_argument("--source-type", required=True, help="Canonical provider key, e.g. amazon or vevor")
    validate.add_argument("--source-product-type", required=True, help="Stable localized type, e.g. tapis de course")
    validate.add_argument("--marketplace", choices=sorted(SUPPORTED_MARKETPLACES), required=True)
    validate.add_argument("--category-id", required=True)
    return parser


def run(args: argparse.Namespace) -> int:
    repository = TaxonomyRepository(args.database)
    if args.command == "list":
        mappings = []
        for mapping in repository.list_category_mappings():
            payload = asdict(mapping)
            payload["reusable"] = mapping.validated_count >= VALIDATED_CATEGORY_MAPPING_MIN_COUNT
            payload["required_validations"] = VALIDATED_CATEGORY_MAPPING_MIN_COUNT
            mappings.append(payload)
        return render({"mappings": mappings, "count": len(mappings)})

    source_type = args.source_type.strip().casefold()
    product_type = normalize_taxonomy_query(args.source_product_type)
    if not source_type or not product_type:
        raise ListingContractError("source type and source product type must not be empty")
    resolver = LazyTaxonomyResolver(repository, EbayTaxonomyClient())
    category = resolver.confirm_category_leaf(args.marketplace, args.category_id)
    metadata = repository.get_tree_metadata(args.marketplace)
    if metadata is None:
        raise ListingContractError("Taxonomy tree metadata is unavailable after category validation")
    mapping = repository.validate_category_mapping(
        source_type,
        product_type,
        args.marketplace,
        category.category_id,
        metadata.category_tree_version,
        int(time.time()),
    )
    payload = asdict(mapping)
    payload["reusable"] = mapping.validated_count >= VALIDATED_CATEGORY_MAPPING_MIN_COUNT
    payload["required_validations"] = VALIDATED_CATEGORY_MAPPING_MIN_COUNT
    return render(payload)


def render(payload: dict) -> int:
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def main(argv=None) -> int:
    try:
        return run(build_parser().parse_args(argv))
    except (ListingContractError, ValueError) as exc:
        print(f"Mapping error: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"Technical error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
