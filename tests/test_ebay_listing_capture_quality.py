from dataclasses import replace

from projects.seller_workspace.services.ebay.listing.capture_quality import refresh_capture_would_degrade
from projects.seller_workspace.services.ebay.listing.models import CanonicalProduct
from projects.seller_workspace.services.ebay.listing.repository import create_product_source
from projects.seller_workspace.services.ebay.listing.schema import (
    initialize_draft_review_schema,
    initialize_listing_pipeline_audit_schema,
    initialize_source_capture_ownership_schema,
    initialize_source_capture_schema,
)
from projects.seller_workspace.tests.sqlite_test_support import ensure_core_parent_tables


def test_dynamic_supplier_shell_does_not_replace_rich_capture():
    rich_raw = {
        "source_price": 191.99,
        "supplier_layout": {"blocks": [{}, {}], "specs": [{}, {}, {}]},
    }
    rich_canonical = {
        "description": "Detailed product evidence. " * 20,
        "facts": {"brand": "MERACH", "model": "S26B2", "material": "Steel"},
    }
    shell_raw = {"source_price": None, "supplier_layout": {"blocks": [], "specs": []}}
    shell_canonical = {
        "description": "Smarter Shopping, Better Living! Aliexpress.com",
        "facts": {"product_id": "1005008677540190"},
    }

    assert refresh_capture_would_degrade(
        rich_raw, rich_canonical, shell_raw, shell_canonical
    ) is True


def test_complete_refresh_is_not_considered_degraded():
    previous_raw = {"source_price": 191.99}
    previous = {"description": "Old description " * 20, "facts": {"a": 1, "b": 2, "c": 3}}
    incoming_raw = {"source_price": 179.99}
    incoming = {"description": "New description " * 20, "facts": {"a": 1, "b": 2, "c": 3}}

    assert refresh_capture_would_degrade(previous_raw, previous, incoming_raw, incoming) is False


def test_refresh_keeps_previous_rich_capture_when_dynamic_page_is_only_a_shell(tmp_path):
    database = tmp_path / "capture-quality.db"
    ensure_core_parent_tables(database, shop_ids=(1,))
    backups = tmp_path / "backups"
    initialize_source_capture_schema(database=database, backup_dir=backups)
    initialize_source_capture_ownership_schema(database=database, backup_dir=backups)
    initialize_draft_review_schema(database=database, backup_dir=backups)
    initialize_listing_pipeline_audit_schema(database=database, backup_dir=backups)
    images = ("https://ae-pic-a1.aliexpress-media.com/kf/product.jpg",)
    rich_product = CanonicalProduct(
        "aliexpress",
        "1005008677540190",
        "https://www.aliexpress.com/item/1005008677540190.html",
        "MERACH S26B2 Heimtrainer",
        "Detailed product evidence. " * 20,
        {"brand": "MERACH", "model": "S26B2", "material": "Steel"},
        images,
    )
    rich = create_product_source(
        {
            "source_price": 191.99,
            "source_currency": "EUR",
            "supplier_layout": {"blocks": [{}, {}], "specs": [{}, {}, {}]},
        },
        rich_product,
        shop_id=1,
        marketplace_id="EBAY_DE",
        database=database,
    )

    refreshed = create_product_source(
        {"source_price": None, "supplier_layout": {"blocks": [], "specs": []}},
        replace(
            rich_product,
            description="Smarter Shopping, Better Living! Aliexpress.com",
            facts={"product_id": rich_product.source_id},
        ),
        shop_id=1,
        marketplace_id="EBAY_DE",
        refresh=True,
        database=database,
    )

    assert refreshed.capture_id == rich.capture_id
    assert refreshed.canonical_payload["description"] == rich_product.description
    assert refreshed.raw_payload["source_price"] == 191.99
