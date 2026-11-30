import argparse
import importlib.util
import json
from pathlib import Path

from projects.seller_workspace.services.ebay.listing.models import AspectDefinition, CanonicalProduct, CategoryCandidate
from projects.seller_workspace.services.ebay.listing.repository import create_product_source
from projects.seller_workspace.services.ebay.listing.schema import (
    DRAFT_REVIEW_SCHEMA,
    LISTING_PIPELINE_AUDIT_SCHEMA,
    SOURCE_CAPTURE_SCHEMA,
    apply_listing_schema_change,
)
from projects.seller_workspace.services.ebay.llm.mock_provider import MockListingLlmProvider
from projects.seller_workspace.tests.sqlite_test_support import ensure_core_parent_tables

SCRIPT = (
    Path(__file__).parents[3]
    / "projects"
    / "seller_workspace"
    / "scripts"
    / "maintenance"
    / "prepare_ebay_product_draft.py"
)
SPEC = importlib.util.spec_from_file_location("prepare_ebay_product_draft", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(MODULE)


class Taxonomy:
    def get_category_candidates(self, marketplace_id, query):
        return (CategoryCandidate("2", "Fans", ("Home", "Fans"), True),)

    def get_or_refresh_category_aspects(self, marketplace_id, category_id):
        return (AspectDefinition("Brand", True, "FREE_TEXT", "SINGLE", ()),)


def fixtures(tmp_path):
    database = tmp_path / "database.db"
    ensure_core_parent_tables(database, shop_ids=(1,))
    apply_listing_schema_change(
        "cli-pipeline",
        SOURCE_CAPTURE_SCHEMA + DRAFT_REVIEW_SCHEMA + LISTING_PIPELINE_AUDIT_SCHEMA,
        database=database,
        backup_dir=tmp_path / "backup",
    )
    product = CanonicalProduct(
        "amazon",
        "B0FXG8GV2B",
        "https://www.amazon.co.uk/dp/B0FXG8GV2B",
        "ACME fan",
        "USB fan",
        {"brand": "ACME"},
        ("https://m.media-amazon.com/images/I/main.jpg",),
    )
    product_id = create_product_source({"title": "ACME fan"}, product, database=database).product_draft_id
    category = tmp_path / "category.json"
    listing = tmp_path / "listing.json"
    category.write_text(
        json.dumps({"selected_category_id": "2", "reason": "Fan", "evidence": "fan"}),
        encoding="utf-8",
    )
    listing.write_text(
        json.dumps(
            {
                "title": "ACME fan",
                "description": "USB fan",
                "aspects": [{"name": "Brand", "value": "ACME", "evidence": "ACME"}],
                "images": ["https://m.media-amazon.com/images/I/main.jpg"],
                "primary_image": "https://m.media-amazon.com/images/I/main.jpg",
            }
        ),
        encoding="utf-8",
    )
    return database, product_id, category, listing


def arguments(database, product_id, category, listing, output, stage="draft"):
    return argparse.Namespace(
        product_draft_id=product_id,
        shop_id=1,
        marketplace="EBAY_GB",
        taxonomy_query=None,
        stage=stage,
        llm_mode="mock",
        category_response_json=category,
        listing_response_json=listing,
        database=str(database),
        output_json=output,
        output_prompt=None,
    )


def test_cli_persists_internal_draft_without_ebay_write(monkeypatch, tmp_path):
    database, product_id, category, listing = fixtures(tmp_path)
    provider = MockListingLlmProvider(category, listing)
    monkeypatch.setattr(MODULE, "create_taxonomy", lambda database: Taxonomy())
    monkeypatch.setattr(MODULE, "create_provider", lambda args: provider)
    output = tmp_path / "draft.json"

    assert MODULE.run(arguments(database, product_id, category, listing, output)) == 0
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["status"] == "NEEDS_REVIEW"
    assert report["draft_id"] == 1
    assert [call.step for call in provider.call_history] == ["CATEGORY", "FIELDS"]


def test_cli_category_context_does_not_invoke_llm(monkeypatch, tmp_path):
    database, product_id, category, listing = fixtures(tmp_path)
    monkeypatch.setattr(MODULE, "create_taxonomy", lambda database: Taxonomy())
    monkeypatch.setattr(MODULE, "create_provider", lambda args: (_ for _ in ()).throw(AssertionError("LLM called")))
    output = tmp_path / "category-context.json"

    assert MODULE.run(arguments(database, product_id, category, listing, output, "category-context")) == 0
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["stage"] == "CATEGORY"
    assert report["request"]["category_candidates"][0]["category_id"] == "2"


def test_cli_generates_self_contained_manual_chat_prompts(monkeypatch, tmp_path):
    database, product_id, category, listing = fixtures(tmp_path)
    monkeypatch.setattr(MODULE, "create_taxonomy", lambda database: Taxonomy())

    category_prompt = tmp_path / "category_prompt.txt"
    category_args = arguments(database, product_id, category, listing, None, "category-prompt")
    category_args.output_prompt = category_prompt
    assert MODULE.run(category_args) == 0
    category_text = category_prompt.read_text(encoding="utf-8")
    assert "EBAY LISTING WORKFLOW - CATEGORY" in category_text
    assert '"category_id": "2"' in category_text
    assert "EXPECTED RESPONSE JSON SCHEMA" in category_text

    fields_prompt = tmp_path / "listing_fields_prompt.txt"
    listing_args = arguments(database, product_id, category, listing, None, "listing-prompt")
    listing_args.output_prompt = fields_prompt
    assert MODULE.run(listing_args) == 0
    fields_text = fields_prompt.read_text(encoding="utf-8")
    assert "EBAY LISTING WORKFLOW - FIELDS" in fields_text
    assert "REQUIRED EBAY ASPECT NAMES" in fields_text
    assert '"Brand"' in fields_text
    assert '"required": true' in fields_text
    assert '"owner": "server_supplier_template"' in fields_text
    assert '"required": [\n    "title",\n    "aspects"' in fields_text
