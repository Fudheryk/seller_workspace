import json
import sqlite3

import pytest

from projects.seller_workspace.services.ebay.listing.models import (
    AspectDefinition,
    CanonicalProduct,
    CategoryCandidate,
    CategoryResolution,
    CategoryResolutionRequest,
)
from projects.seller_workspace.services.ebay.listing.repository import create_product_source, get_listing_draft
from projects.seller_workspace.services.ebay.listing.schema import (
    DRAFT_REVIEW_SCHEMA,
    LISTING_PIPELINE_AUDIT_SCHEMA,
    SOURCE_CAPTURE_SCHEMA,
    apply_listing_schema_change,
)
from projects.seller_workspace.services.ebay.listing.validator import ListingValidationError
from projects.seller_workspace.services.ebay.listing.workflow import (
    MAX_CATEGORY_CANDIDATES,
    build_persisted_listing_request,
    build_persisted_category_request,
    prepare_persisted_listing_draft,
)
from projects.seller_workspace.services.ebay.llm.mock_provider import MockListingLlmProvider
from projects.seller_workspace.tests.sqlite_test_support import ensure_core_parent_tables


class Taxonomy:
    def __init__(self):
        self.queries = []
        self.aspect_categories = []

    def get_category_candidates(self, marketplace_id, query):
        self.queries.append((marketplace_id, query))
        return tuple(
            CategoryCandidate(str(index), f"Category {index}", ("Home", f"Category {index}"), True)
            for index in range(1, 26)
        )

    def get_validated_category_mapping(self, source_type, source_product_type, marketplace_id):
        return None

    def get_or_refresh_category_aspects(self, marketplace_id, category_id):
        self.aspect_categories.append((marketplace_id, category_id))
        return (AspectDefinition("Brand", True, "FREE_TEXT", "SINGLE", ()),)


def setup_database(tmp_path):
    database = tmp_path / "database.db"
    ensure_core_parent_tables(database, shop_ids=(1, 11), product_ids=(1,))
    apply_listing_schema_change(
        "test-pipeline",
        SOURCE_CAPTURE_SCHEMA + DRAFT_REVIEW_SCHEMA + LISTING_PIPELINE_AUDIT_SCHEMA,
        database=database,
        backup_dir=tmp_path / "backups",
    )
    product = CanonicalProduct(
        "amazon",
        "B0FXG8GV2B",
        "https://www.amazon.co.uk/dp/B0FXG8GV2B",
        "ACME blue USB fan",
        "Quiet USB fan",
        {"asin": "B0FXG8GV2B", "brand": "ACME"},
        ("https://m.media-amazon.com/images/I/main.jpg",),
    )
    stored = create_product_source({"title": product.title, "html_sha256": "a" * 64}, product, database=database)
    return database, stored.product_draft_id


def write_mock_files(tmp_path):
    category = tmp_path / "category.json"
    fields = tmp_path / "fields.json"
    category.write_text(
        json.dumps({"selected_category_id": "2", "reason": "It is a fan", "evidence": "fan"}),
        encoding="utf-8",
    )
    fields.write_text(
        json.dumps(
            {
                "title": "ACME blue USB fan",
                "description": "Quiet USB fan",
                "aspects": [{"name": "Brand", "value": "ACME", "evidence": "ACME"}],
                "images": ["https://m.media-amazon.com/images/I/main.jpg"],
                "primary_image": "https://m.media-amazon.com/images/I/main.jpg",
            }
        ),
        encoding="utf-8",
    )
    return category, fields


def test_persisted_pipeline_is_lazy_audited_and_stops_at_internal_draft(tmp_path):
    database, product_draft_id = setup_database(tmp_path)
    category_file, fields_file = write_mock_files(tmp_path)
    taxonomy = Taxonomy()
    provider = MockListingLlmProvider(category_file, fields_file)

    stored = prepare_persisted_listing_draft(
        product_draft_id,
        1,
        "EBAY_GB",
        provider,
        taxonomy,
        database=database,
    )

    assert stored.status == "NEEDS_REVIEW"
    assert get_listing_draft(stored.draft_id, database=database) == stored
    assert taxonomy.queries == [("EBAY_GB", "ACME blue USB fan")]
    assert taxonomy.aspect_categories == [("EBAY_GB", "2")]
    with sqlite3.connect(database) as conn:
        assert conn.execute(
            "SELECT productDraftId FROM ebayListingDraftSources WHERE listingDraftId = ?",
            (stored.draft_id,),
        ).fetchone() == (product_draft_id,)
        runs = conn.execute(
            "SELECT step, provider, model, mode, length(requestHash), status FROM ebayLlmRuns ORDER BY id"
        ).fetchall()
    assert runs == [
        ("CATEGORY", "mock", "manual-json", "mock", 64, "VALIDATED"),
        ("FIELDS", "mock", "manual-json", "mock", 64, "VALIDATED"),
    ]


def test_retry_reuses_existing_listing_draft_for_the_same_product(tmp_path):
    database, product_draft_id = setup_database(tmp_path)
    category_file, fields_file = write_mock_files(tmp_path)
    taxonomy = Taxonomy()
    first = prepare_persisted_listing_draft(
        product_draft_id, 1, "EBAY_GB", MockListingLlmProvider(category_file, fields_file), taxonomy,
        database=database,
    )

    retried = prepare_persisted_listing_draft(
        product_draft_id, 1, "EBAY_GB", MockListingLlmProvider(category_file, fields_file), taxonomy,
        database=database,
    )

    assert retried == first
    with sqlite3.connect(database) as conn:
        assert conn.execute("SELECT COUNT(*) FROM ebayListingDrafts").fetchone()[0] == 1


def test_vevor_creation_uses_supplier_description_template_by_default():
    source = CanonicalProduct(
        "vevor", "p_123456", "https://www.vevor.fr/example-p_123456.html", "Cric", "Description", {},
        ("https://vevor-goods.vevor.net/product.jpg",),
    )
    category = CategoryCandidate("2", "Cric", ("Outillage", "Cric"), True)
    request = CategoryResolutionRequest("EBAY_FR", source, (category,))
    listing_request = build_persisted_listing_request(
        request, CategoryResolution("2", "Cric", "Cric"), Taxonomy()
    )

    assert listing_request.description_template == "vevor_supplier_v1"


def test_category_context_sends_only_top_candidates(tmp_path):
    database, product_draft_id = setup_database(tmp_path)
    request = build_persisted_category_request(
        product_draft_id,
        "EBAY_GB",
        Taxonomy(),
        database=database,
    )
    assert len(request.candidates) == MAX_CATEGORY_CANDIDATES
    assert request.candidates[-1].category_id == "20"


def test_category_context_accepts_localized_query_override(tmp_path):
    database, product_draft_id = setup_database(tmp_path)
    taxonomy = Taxonomy()
    build_persisted_category_request(
        product_draft_id,
        "EBAY_FR",
        taxonomy,
        taxonomy_query="tapis de protection tapis roulant",
        database=database,
    )
    assert taxonomy.queries == [("EBAY_FR", "tapis de protection tapis roulant")]


def test_category_context_uses_validated_mapping_before_suggestions(tmp_path):
    database, product_draft_id = setup_database(tmp_path)

    class MappedTaxonomy(Taxonomy):
        def get_validated_category_mapping(self, source_type, source_product_type, marketplace_id):
            assert (source_type, source_product_type, marketplace_id) == (
                "amazon", "tapis de course", "EBAY_FR"
            )
            return CategoryCandidate("15280", "Tapis de course", ("Sports", "Tapis de course"), True)

    taxonomy = MappedTaxonomy()
    request = build_persisted_category_request(
        product_draft_id,
        "EBAY_FR",
        taxonomy,
        taxonomy_query="tapis de course",
        database=database,
    )

    assert [candidate.category_id for candidate in request.candidates] == ["15280"]
    assert taxonomy.queries == []


def test_retry_reuses_validated_category_when_only_fields_mock_is_corrected(tmp_path):
    database, product_draft_id = setup_database(tmp_path)
    category_file, fields_file = write_mock_files(tmp_path)
    invalid = json.loads(fields_file.read_text(encoding="utf-8"))
    invalid["title"] = "x" * 81
    fields_file.write_text(json.dumps(invalid), encoding="utf-8")
    taxonomy = Taxonomy()
    provider = MockListingLlmProvider(category_file, fields_file)

    with pytest.raises(ListingValidationError, match="title_too_long"):
        prepare_persisted_listing_draft(
            product_draft_id, 1, "EBAY_GB", provider, taxonomy, database=database
        )

    _, valid_fields = write_mock_files(tmp_path)
    assert valid_fields == fields_file
    stored = prepare_persisted_listing_draft(
        product_draft_id, 1, "EBAY_GB", provider, taxonomy, database=database
    )

    assert stored.status == "NEEDS_REVIEW"
    assert [call.step for call in provider.call_history] == ["CATEGORY", "FIELDS", "FIELDS"]
    with sqlite3.connect(database) as conn:
        assert conn.execute("SELECT COUNT(*) FROM ebayLlmRuns WHERE step = 'CATEGORY'").fetchone()[0] == 1


def test_manual_retry_uses_the_newly_submitted_category_response(tmp_path):
    database, product_draft_id = setup_database(tmp_path)
    category_file, fields_file = write_mock_files(tmp_path)
    invalid = json.loads(fields_file.read_text(encoding="utf-8"))
    invalid["title"] = "x" * 81
    fields_file.write_text(json.dumps(invalid), encoding="utf-8")
    taxonomy = Taxonomy()
    provider = MockListingLlmProvider(category_file, fields_file)

    with pytest.raises(ListingValidationError, match="title_too_long"):
        prepare_persisted_listing_draft(
            product_draft_id, 1, "EBAY_GB", provider, taxonomy, database=database
        )

    invalid["title"] = "ACME blue USB fan"
    fields_file.write_text(json.dumps(invalid), encoding="utf-8")
    category_file.write_text(
        json.dumps({"selected_category_id": "3", "reason": "It is a fan", "evidence": "fan"}),
        encoding="utf-8",
    )

    stored = prepare_persisted_listing_draft(
        product_draft_id,
        1,
        "EBAY_GB",
        provider,
        taxonomy,
        reuse_validated_category=False,
        database=database,
    )

    assert stored.current_snapshot["category"]["selected_category_id"] == "3"
    assert [call.step for call in provider.call_history] == ["CATEGORY", "FIELDS", "CATEGORY", "FIELDS"]
    assert taxonomy.aspect_categories == [("EBAY_GB", "2"), ("EBAY_GB", "3")]


def test_review_draft_fills_required_aspect_from_source_facts(tmp_path):
    database, product_draft_id = setup_database(tmp_path)
    category_file, fields_file = write_mock_files(tmp_path)
    response = json.loads(fields_file.read_text(encoding="utf-8"))
    response["aspects"][0] = {"name": "Brand", "value": None, "evidence": None}
    fields_file.write_text(json.dumps(response), encoding="utf-8")

    stored = prepare_persisted_listing_draft(
        product_draft_id,
        1,
        "EBAY_GB",
        MockListingLlmProvider(category_file, fields_file),
        Taxonomy(),
        database=database,
    )

    assert stored.status == "NEEDS_REVIEW"
    assert stored.current_snapshot["proposal"]["aspects"][0] == {
        "name": "Brand",
        "value": "ACME",
        "evidence": "ACME",
    }


def test_review_draft_completes_unknown_required_free_text_as_not_applicable(tmp_path):
    database, product_draft_id = setup_database(tmp_path)
    with sqlite3.connect(database) as conn:
        payload = json.loads(
            conn.execute(
                "SELECT canonicalPayloadJson FROM ebayProductDrafts WHERE id = ?",
                (product_draft_id,),
            ).fetchone()[0]
        )
        payload["facts"] = {"asin": "B0FXG8GV2B"}
        conn.execute(
            "UPDATE ebayProductDrafts SET canonicalPayloadJson = ? WHERE id = ?",
            (json.dumps(payload), product_draft_id),
        )
    category_file, fields_file = write_mock_files(tmp_path)
    response = json.loads(fields_file.read_text(encoding="utf-8"))
    response["aspects"][0] = {"name": "Brand", "value": None, "evidence": None}
    fields_file.write_text(json.dumps(response), encoding="utf-8")

    stored = prepare_persisted_listing_draft(
        product_draft_id,
        1,
        "EBAY_GB",
        MockListingLlmProvider(category_file, fields_file),
        Taxonomy(),
        database=database,
    )

    assert stored.status == "NEEDS_REVIEW"
    assert stored.current_snapshot["proposal"]["aspects"][0] == {
        "name": "Brand",
        "value": "Does not apply",
        "evidence": "AUTO_NOT_APPLICABLE",
    }


class RetryingFieldsProvider(MockListingLlmProvider):
    def retry_prepare_listing(self, request, previous, issues):
        del request, issues
        from dataclasses import replace

        from projects.seller_workspace.services.ebay.llm.base import ListingLlmCallMetadata

        shortened = replace(previous, title=previous.title[:80])
        self.call_history.append(ListingLlmCallMetadata("FIELDS", "mock", "manual-json", "mock"))
        return shortened


def test_fields_validation_retry_shortens_an_overlong_title(tmp_path):
    database, product_draft_id = setup_database(tmp_path)
    category_file, fields_file = write_mock_files(tmp_path)
    invalid = json.loads(fields_file.read_text(encoding="utf-8"))
    invalid["title"] = "x" * 82
    fields_file.write_text(json.dumps(invalid), encoding="utf-8")
    provider = RetryingFieldsProvider(category_file, fields_file)

    stored = prepare_persisted_listing_draft(
        product_draft_id, 1, "EBAY_GB", provider, Taxonomy(), database=database
    )

    assert stored.status == "NEEDS_REVIEW"
    assert stored.current_snapshot["proposal"]["title"] == "x" * 80
    assert [call.step for call in provider.call_history] == ["CATEGORY", "FIELDS", "FIELDS"]
