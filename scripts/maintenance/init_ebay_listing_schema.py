#!/usr/bin/env python3
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from projects.seller_workspace.services.ebay.listing.schema import (  # noqa: E402
    ASSISTED_PUBLICATION_SCHEMA,
    DRAFT_REVIEW_SCHEMA,
    EBAY_DRAFT_SUBMISSION_SCHEMA,
    EBAY_ITEM_DRAFT_SCHEMA,
    EBAY_PENDING_OFFER_SCHEMA,
    IMAGE_CACHE_SCHEMA,
    VIDEO_CACHE_SCHEMA,
    LISTING_PIPELINE_AUDIT_SCHEMA,
    SELLER_MARKETPLACE_CONFIG_SCHEMA,
    MARKETPLACE_ITEM_LOCATION_SCHEMA,
    LISTING_COMPLIANCE_SCHEMA,
    SHOP_PUBLICATION_SETTINGS_SCHEMA,
    SHOP_PRICING_SCHEMA,
    SOURCE_CAPTURE_SCHEMA,
    SOURCE_CAPTURE_OWNERSHIP_SCHEMA,
    TAXONOMY_CACHE_SCHEMA,
    apply_listing_schema_change,
    initialize_taxonomy_aspect_max_length_schema,
    initialize_video_cache_schema,
    initialize_listing_regeneration_schema,
    initialize_listing_regeneration_log_schema,
    initialize_listing_compliance_schema,
)
from projects.seller_workspace.services.ebay.listing_routes import initialize_ebay_listing_routes_schema  # noqa: E402
from projects.seller_workspace.services.ebay.sku_identity import initialize_sku_identity_schema  # noqa: E402
from projects.seller_workspace.services.ebay.listing.aspect_resolution import initialize_aspect_resolution_schema  # noqa: E402
from projects.seller_workspace.services.ebay.listing_economics import ensure_economics_schema  # noqa: E402


def main() -> int:
    result = apply_listing_schema_change(
        "011-listing-mvp-schema",
        SELLER_MARKETPLACE_CONFIG_SCHEMA
        + MARKETPLACE_ITEM_LOCATION_SCHEMA
        + LISTING_COMPLIANCE_SCHEMA
        + DRAFT_REVIEW_SCHEMA
        + TAXONOMY_CACHE_SCHEMA
        + SHOP_PUBLICATION_SETTINGS_SCHEMA
        + SHOP_PRICING_SCHEMA
        + SOURCE_CAPTURE_SCHEMA
        + SOURCE_CAPTURE_OWNERSHIP_SCHEMA
        + LISTING_PIPELINE_AUDIT_SCHEMA
        + IMAGE_CACHE_SCHEMA
        + VIDEO_CACHE_SCHEMA
        + EBAY_DRAFT_SUBMISSION_SCHEMA
        + EBAY_ITEM_DRAFT_SCHEMA
        + EBAY_PENDING_OFFER_SCHEMA
        + ASSISTED_PUBLICATION_SCHEMA,
    )
    aspect_limit_result = initialize_taxonomy_aspect_max_length_schema()
    video_result = initialize_video_cache_schema()
    route_result = initialize_ebay_listing_routes_schema()
    initialize_sku_identity_schema()
    regeneration_result = initialize_listing_regeneration_schema()
    regeneration_log_result = initialize_listing_regeneration_log_schema()
    initialize_listing_compliance_schema()
    initialize_aspect_resolution_schema()
    ensure_economics_schema()
    backup = str(result.backup_path) if result.backup_path else "none (new database)"
    print("eBay listing MVP schema is ready.")
    print(f"SQLite backup: {backup}")
    if aspect_limit_result.backup_path:
        print(f"Taxonomy constraint migration backup: {aspect_limit_result.backup_path}")
    if video_result.backup_path:
        print(f"Video cache migration backup: {video_result.backup_path}")
    if route_result.backup_path:
        print(f"Listing route migration backup: {route_result.backup_path}")
    if regeneration_result.backup_path:
        print(f"Listing regeneration migration backup: {regeneration_result.backup_path}")
    if regeneration_log_result.backup_path:
        print(f"Listing regeneration log migration backup: {regeneration_log_result.backup_path}")
    print("Listing compliance schema: ready")
    print("Dynamic aspect resolution schema: ready")
    print("Canonical eBay SKU identity schema: ready")
    print("Marketplace profit settings schema: ready")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
