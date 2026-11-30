import json
import sqlite3
from types import SimpleNamespace

from flask import Flask
import pytest

from projects.seller_workspace.services.ebay.listing.assisted_chat_api import init_app as init_assisted_chat
from projects.seller_workspace.services.ebay.listing.capture_api import init_app as init_capture
from projects.seller_workspace.services.ebay.listing.models import (
    AspectDefinition,
    CategoryCandidate,
    ListingContractError,
)
from projects.seller_workspace.services.ebay.listing.assisted_publication_repository import (
    AssistedPublicationRepository,
)
from projects.seller_workspace.services.ebay.listing.schema import (
    ASSISTED_PUBLICATION_SCHEMA,
    DRAFT_REVIEW_SCHEMA,
    LISTING_PIPELINE_AUDIT_SCHEMA,
    SOURCE_CAPTURE_OWNERSHIP_SCHEMA,
    SOURCE_CAPTURE_SCHEMA,
)
from projects.seller_workspace.services.ebay.listing_economics import get_product_draft_advertising_rate
from projects.seller_workspace.services.ebay.taxonomy.rejection_memory import TaxonomyQueryRejectionMemory
from projects.seller_workspace.services.ebay.taxonomy.browse_category_discovery import (
    BrowseCategory,
    BrowseCategoryDiscovery,
)
from projects.seller_workspace.tests.sqlite_test_support import ensure_core_parent_tables


class Taxonomy:
    def get_category_candidates(self, marketplace_id, query):
        assert marketplace_id == "EBAY_FR"
        assert query == "Test floor mat"
        return (
            CategoryCandidate("1", "Yoga mats", ("Sports", "Yoga mats"), True),
            CategoryCandidate("2", "Floor mats", ("Home", "Floor mats"), True),
        )

    def get_or_refresh_category_aspects(self, marketplace_id, category_id):
        assert (marketplace_id, category_id) == ("EBAY_FR", "2")
        return (AspectDefinition("Marque", True, "FREE_TEXT", "SINGLE", ()),)

    def confirm_category_leaf(self, marketplace_id, category_id):
        assert (marketplace_id, category_id) == ("EBAY_FR", "2")
        return CategoryCandidate("2", "Floor mats", ("Home", "Floor mats"), True)


def test_non_compliant_uk_return_policy_is_actionable_and_not_retried():
    from projects.seller_workspace.services.ebay.inventory_client import EbayInventoryRequestError
    from projects.seller_workspace.services.ebay.listing.assisted_chat_api import (
        _inventory_publication_error,
    )

    error = EbayInventoryRequestError(
        "21920443: non-compliant domestic return policy",
        status_code=400,
        request_id="request-1",
        error_ids=("21920443",),
    )

    message, status, extra = _inventory_publication_error(error)

    assert status == 409
    assert "Aucun champ produit" in message
    assert extra["code"] == "seller_return_policy_non_compliant"
    assert extra["retryable"] is False
    assert extra["ebayErrorIds"] == ["21920443"]
    assert extra["ebayRequestId"] == "request-1"


def _app(tmp_path, taxonomy=None):
    database = tmp_path / "assisted-chat.db"
    ensure_core_parent_tables(database, shop_ids=(1, 11))
    with sqlite3.connect(database) as conn:
        conn.executescript(
            "CREATE TABLE shopParameters (shopId INTEGER PRIMARY KEY, token TEXT NOT NULL);"
            "CREATE TABLE quantities (id INTEGER PRIMARY KEY, label TEXT UNIQUE, featureId INTEGER NOT NULL);"
            + SOURCE_CAPTURE_SCHEMA
            + SOURCE_CAPTURE_OWNERSHIP_SCHEMA
            + DRAFT_REVIEW_SCHEMA
            + LISTING_PIPELINE_AUDIT_SCHEMA
            + ASSISTED_PUBLICATION_SCHEMA
        )
        conn.execute("INSERT INTO shopParameters VALUES (1, 'shop-one-secret')")
        conn.execute("INSERT INTO shopParameters VALUES (11, 'shop-eleven-secret')")
    app = Flask(__name__)
    app.config.update(
        TESTING=True,
        EBAY_LISTING_DATABASE=str(database),
        EBAY_LISTING_TAXONOMY=taxonomy or Taxonomy(),
    )
    init_capture(app)
    init_assisted_chat(app)
    return app, database


def _capture(client):
    html = """
    <span id="productTitle">Test floor mat</span>
    <a id="bylineInfo">Visit the ACME Store</a>
    <div id="productDescription">A durable floor mat.</div>
    <img id="landingImage" src="https://m.media-amazon.com/images/I/mat.jpg">
    """
    response = client.post(
        "/api/ebay/listing-sources",
        json={
            "shopId": 1,
            "url": "https://www.amazon.co.uk/dp/B0FXG8GV2B",
            "html": html,
        },
        headers={"Authorization": "Bearer shop-one-secret"},
    )
    assert response.status_code == 201
    return response.get_json()["productDraftId"]


def test_capture_merges_https_video_reported_by_extension(tmp_path):
    app, database = _app(tmp_path)
    response = app.test_client().post(
        "/api/ebay/listing-sources",
        json={
            "shopId": 1,
            "url": "https://www.amazon.co.uk/dp/B0FXG8GV2B",
            "html": """
                <span id="productTitle">Test floor mat</span>
                <a id="bylineInfo">Visit the ACME Store</a>
                <img id="landingImage" src="https://m.media-amazon.com/images/I/mat.jpg">
            """,
            "videoUrls": ["https://m.media-amazon.com/video/demo.mp4"],
        },
        headers={"Authorization": "Bearer shop-one-secret"},
    )
    assert response.status_code == 201
    assert response.get_json()["source"]["videoCount"] == 1
    with sqlite3.connect(database) as conn:
        payload = json.loads(
            conn.execute("SELECT canonicalPayloadJson FROM ebayProductDrafts").fetchone()[0]
        )
    assert payload["videos"] == ["https://m.media-amazon.com/video/demo.mp4"]


def _post(client, step, product_draft_id, **extra):
    return client.post(
        f"/api/ebay/listing-assistant/{step}",
        json={
            "shopId": 1,
            "productDraftId": product_draft_id,
            "marketplaceId": "EBAY_FR",
            **extra,
        },
        headers={"Authorization": "Bearer shop-one-secret"},
    )


def _provide_mpn(client, product_draft_id, draft_id, value="Non applicable"):
    response = _post(
        client,
        "correct-aspects",
        product_draft_id,
        draftId=draft_id,
        aspects=[{"name": "Numéro de pièce fabricant", "value": value}],
    )
    assert response.status_code == 200, response.get_json()
    return response


def category_response():
    return {
        "selected_category_id": "2",
        "reason": "The product is a floor mat",
        "evidence": "floor mat",
    }


def test_incompatible_category_can_request_new_ebay_candidates(tmp_path):
    class RefiningTaxonomy(Taxonomy):
        def __init__(self):
            self.queries = []

        def get_category_candidates(self, marketplace_id, query):
            self.queries.append((marketplace_id, query))
            if query == "cric hydraulique":
                return (
                    CategoryCandidate(
                        "179511",
                        "Crics, chandelles",
                        ("Auto, moto - pièces, accessoires", "Crics, chandelles"),
                        True,
                    ),
                )
            return super().get_category_candidates(marketplace_id, query)

    taxonomy = RefiningTaxonomy()
    app, _ = _app(tmp_path, taxonomy=taxonomy)
    client = app.test_client()
    product_draft_id = _capture(client)

    response = _post(
        client,
        "listing-prompt",
        product_draft_id,
        categoryResponse={
            "selected_category_id": "2",
            "reason": "No supplied category describes a hydraulic jack.",
            "evidence": "floor mat",
            "refined_query": "cric hydraulique",
        },
    )

    assert response.status_code == 422
    body = response.get_json()
    assert body["code"] == "category_refinement_required"
    assert body["correctionKind"] == "category"
    assert body["replaceOriginalPrompt"] is True
    assert body["refinedQuery"] == "cric hydraulique"
    assert '"category_id": "179511"' in body["correctionPrompt"]
    assert taxonomy.queries[-1] == ("EBAY_FR", "cric hydraulique")


def test_historical_refined_query_is_bypassed_for_another_cycle(tmp_path):
    class TrackingTaxonomy(Taxonomy):
        def __init__(self):
            self.queries = []

        def get_category_candidates(self, marketplace_id, query):
            self.queries.append((marketplace_id, query))
            return super().get_category_candidates(marketplace_id, query)

    taxonomy = TrackingTaxonomy()
    app, database = _app(tmp_path, taxonomy=taxonomy)
    client = app.test_client()
    product_draft_id = _capture(client)
    TaxonomyQueryRejectionMemory(database, clock=lambda: 100).record_rejection(
        "EBAY_FR",
        "magnetic drill",
        ("100", "200"),
        source_type="amazon",
        source_id="B0FXG8GV2B",
        product_draft_id=product_draft_id,
    )

    response = _post(
        client,
        "listing-prompt",
        product_draft_id,
        taxonomyQuery="Test floor mat",
        categoryResponse={
            "selected_category_id": "2",
            "reason": "No candidate describes the product.",
            "evidence": "floor mat",
            "refined_query": "Magnetic Drill",
        },
    )

    assert response.status_code == 422
    body = response.get_json()
    assert body["code"] == "category_refinement_required"
    assert body["historicallyRejectedQuery"] is True
    assert body["candidateCount"] == 0
    assert "TAXONOMY QUERY ALREADY REJECTED" in body["correctionPrompt"]
    assert taxonomy.queries == [("EBAY_FR", "Test floor mat")]


def test_new_regeneration_prompt_warns_about_source_query_history(tmp_path):
    app, database = _app(tmp_path)
    client = app.test_client()
    product_draft_id = _capture(client)
    TaxonomyQueryRejectionMemory(database, clock=lambda: 100).record_rejection(
        "EBAY_FR",
        "Test floor mat",
        ("1", "2"),
        source_type="amazon",
        source_id="B0FXG8GV2B",
        product_draft_id=product_draft_id,
    )

    response = _post(client, "category-prompt", product_draft_id)

    assert response.status_code == 200
    prompt = response.get_json()["prompt"]
    assert "PERSISTED TAXONOMY MEMORY" in prompt
    assert '"test floor mat"' in prompt
    assert "immediately return a different refined_query" in prompt


def test_null_category_id_automatically_uses_evidence_as_refined_query(tmp_path):
    class RefusingModelTaxonomy(Taxonomy):
        def __init__(self):
            self.queries = []

        def get_category_candidates(self, marketplace_id, query):
            self.queries.append((marketplace_id, query))
            if query == "Pulvérisateur Électrique à Dos à Batterie":
                return (
                    CategoryCandidate(
                        "178984",
                        "Pulvérisateurs de jardin",
                        ("Jardin, terrasse", "Pulvérisateurs de jardin"),
                        True,
                    ),
                )
            return super().get_category_candidates(marketplace_id, query)

    taxonomy = RefusingModelTaxonomy()
    app, _ = _app(tmp_path, taxonomy=taxonomy)
    client = app.test_client()
    product_draft_id = _capture(client)

    response = _post(
        client,
        "listing-prompt",
        product_draft_id,
        categoryResponse={
            "selected_category_id": None,
            "reason": "Candidate IDs are unavailable.",
            "evidence": "Pulvérisateur Électrique à Dos à Batterie",
            "refined_query": None,
        },
    )

    assert response.status_code == 422
    body = response.get_json()
    assert body["code"] == "category_refinement_required"
    assert body["replaceOriginalPrompt"] is True
    assert body["refinedQuery"] == "Pulvérisateur Électrique à Dos à Batterie"
    assert '"category_id": "178984"' in body["correctionPrompt"]
    assert taxonomy.queries[-1] == (
        "EBAY_FR",
        "Pulvérisateur Électrique à Dos à Batterie",
    )


def test_repeated_category_refinement_reuses_candidates_without_another_query(tmp_path):
    class TrackingTaxonomy(Taxonomy):
        def __init__(self):
            self.queries = []

        def get_category_candidates(self, marketplace_id, query):
            self.queries.append((marketplace_id, query))
            return super().get_category_candidates(marketplace_id, query)

    taxonomy = TrackingTaxonomy()
    app, _ = _app(tmp_path, taxonomy=taxonomy)
    client = app.test_client()
    product_draft_id = _capture(client)

    response = _post(
        client,
        "listing-prompt",
        product_draft_id,
        taxonomyQuery="Test floor mat",
        categoryResponse={
            "selected_category_id": "2",
            "reason": "No candidate is suitable.",
            "evidence": "Test floor mat",
            "refined_query": "test FLOOR mat",
        },
    )

    assert response.status_code == 422
    body = response.get_json()
    assert body["code"] == "category_refinement_required"
    assert body["repeatedQuery"] is True
    assert body["refinedQuery"] == "Test floor mat"
    assert "CATEGORY QUERY ALREADY TRIED" in body["correctionPrompt"]
    assert taxonomy.queries == [("EBAY_FR", "Test floor mat")]


def test_category_refinement_is_bounded_after_six_distinct_queries(tmp_path):
    taxonomy = Taxonomy()
    app, _ = _app(tmp_path, taxonomy=taxonomy)
    client = app.test_client()
    product_draft_id = _capture(client)

    response = _post(
        client,
        "listing-prompt",
        product_draft_id,
        taxonomyQuery="seventh query",
        taxonomyQueryHistory=[
            "first query", "second query", "third query",
            "fourth query", "fifth query", "sixth query",
        ],
        categoryResponse={
            "selected_category_id": "2",
            "reason": "No candidate is suitable.",
            "evidence": "Test floor mat",
            "refined_query": "eighth query",
        },
    )

    assert response.status_code == 422
    body = response.get_json()
    assert body["code"] == "category_refinement_exhausted"
    assert body["retryable"] is False
    assert body["attemptedQueries"] == [
        "first query", "second query", "third query", "fourth query",
        "fifth query", "sixth query", "seventh query",
    ]


def test_fifth_non_conclusive_category_response_requests_final_closest_choice(tmp_path):
    app, _ = _app(tmp_path)
    client = app.test_client()
    product_draft_id = _capture(client)

    response = _post(
        client,
        "listing-prompt",
        product_draft_id,
        categoryResponseCount=5,
        categoryCandidateHistory=[
            {"category_id": "2", "name": "Floor mats", "path": ["Home", "Floor mats"]},
        ],
        categoryResponse={
            "selected_category_id": "2",
            "reason": "No candidate is suitable.",
            "evidence": "Test floor mat",
            "refined_query": "another mat query",
        },
    )

    assert response.status_code == 422
    body = response.get_json()
    assert body["code"] == "category_final_selection_required"
    assert body["categoryDecisionMode"] == "closest_fallback"
    assert "FINAL CATEGORY DECISION" in body["correctionPrompt"]
    assert "Set refined_query to null" in body["correctionPrompt"]
    assert body["categoryCandidates"][0]["category_id"] == "2"


def test_sixth_category_response_accepts_closest_candidate_without_more_refinement(tmp_path):
    app, _ = _app(tmp_path)
    client = app.test_client()
    product_draft_id = _capture(client)

    response = _post(
        client,
        "listing-prompt",
        product_draft_id,
        categoryResponseCount=6,
        categoryDecisionMode="closest_fallback",
        categoryCandidateHistory=[
            {"category_id": "2", "name": "Floor mats", "path": ["Home", "Floor mats"]},
        ],
        categoryResponse={
            "selected_category_id": "2",
            "reason": "Least-wrong candidate after the full search.",
            "evidence": "Test floor mat",
            "refined_query": "ignored seventh query",
        },
    )

    assert response.status_code == 200, response.get_json()
    body = response.get_json()
    assert body["stage"] == "FIELDS"
    assert body["selectedCategoryId"] == "2"


def test_category_prompt_exposes_up_to_twenty_ranked_ebay_candidates(tmp_path):
    class ManyCategoriesTaxonomy(Taxonomy):
        def get_category_candidates(self, marketplace_id, query):
            assert marketplace_id == "EBAY_FR"
            assert query == "Test floor mat"
            return tuple(
                CategoryCandidate(str(index), f"Category {index}", (f"Category {index}",), True)
                for index in range(1, 26)
            )

    app, _ = _app(tmp_path, taxonomy=ManyCategoriesTaxonomy())
    client = app.test_client()
    product_draft_id = _capture(client)

    response = _post(client, "category-prompt", product_draft_id)

    assert response.status_code == 200
    body = response.get_json()
    assert body["candidateCount"] == 20
    assert '"category_id": "20"' in body["prompt"]
    assert '"category_id": "21"' not in body["prompt"]


def test_regeneration_category_prompt_pins_the_live_ebay_category(tmp_path, monkeypatch):
    app, _ = _app(tmp_path)
    client = app.test_client()
    product_draft_id = _capture(client)
    monkeypatch.setattr(
        "projects.seller_workspace.services.ebay.listing.assisted_chat_api.resolve_listing_for_regeneration",
        lambda *args, **kwargs: SimpleNamespace(
            marketplace_id="EBAY_FR",
            category_id="71273",
            category_name="Perceuses magnétiques",
        ),
    )

    response = _post(
        client,
        "category-prompt",
        product_draft_id,
        regenerateEbayId="398371707119",
    )

    assert response.status_code == 200
    body = response.get_json()
    assert body["pinnedCurrentCategoryId"] == "71273"
    assert '"category_id": "71273"' in body["prompt"]
    assert "CURRENT LIVE CATEGORY: 71273 - Perceuses magnétiques" in body["prompt"]


def test_regeneration_complete_keeps_pinned_live_category_outside_taxonomy_search(
    tmp_path, monkeypatch
):
    from projects.seller_workspace.services.ebay.listing.listing_regeneration import RegenerableListing

    class LiveCategoryTaxonomy(Taxonomy):
        def confirm_category_leaf(self, marketplace_id, category_id):
            assert (marketplace_id, category_id) == ("EBAY_FR", "71273")
            return CategoryCandidate(
                "71273",
                "Perceuses magnétiques",
                ("Bricolage", "Perceuses magnétiques"),
                True,
            )

        def get_or_refresh_category_aspects(self, marketplace_id, category_id):
            assert (marketplace_id, category_id) == ("EBAY_FR", "71273")
            return (AspectDefinition("Marque", True, "FREE_TEXT", "SINGLE", ()),)

    app, database = _app(tmp_path, taxonomy=LiveCategoryTaxonomy())
    client = app.test_client()
    product_draft_id = _capture(client)
    regenerable = RegenerableListing(
        shop_id=1,
        ebay_id="398371707119",
        marketplace_id="EBAY_FR",
        listing_title="ACME floor mat",
        listing_url="https://www.ebay.fr/itm/398371707119",
        category_id="71273",
        category_name="Perceuses magnétiques",
        product_id=product_draft_id,
        source_url="https://www.amazon.co.uk/dp/B0FXG8GV2B",
        source_title="Test floor mat",
        source_reference="B0FXG8GV2B",
        api_model="trading",
        sku=None,
        offer_id=None,
        current={
            "title": "ACME floor mat",
            "description": "Old description",
            "images": [],
            "aspects": [],
            "category_id": "71273",
            "category_name": "Perceuses magnétiques",
        },
    )
    monkeypatch.setattr(
        "projects.seller_workspace.services.ebay.listing.assisted_chat_api.resolve_listing_for_regeneration",
        lambda *args, **kwargs: regenerable,
    )
    pinned_response = {
        "selected_category_id": "71273",
        "reason": "Keep the category currently used by the live listing.",
        "evidence": "floor mat",
        "refined_query": None,
    }

    completed = _post(
        client,
        "complete",
        product_draft_id,
        regenerateEbayId=regenerable.ebay_id,
        categoryResponse=pinned_response,
        listingResponse=listing_response(),
    )

    assert completed.status_code == 201, completed.get_json()
    assert completed.get_json()["purpose"] == "regenerate"
    assert completed.get_json()["regenerateEbayId"] == regenerable.ebay_id
    with sqlite3.connect(database) as conn:
        stored = conn.execute(
            "SELECT targetEbayId, status FROM ebayListingDrafts"
        ).fetchone()
        runs = conn.execute(
            "SELECT step, status FROM ebayLlmRuns ORDER BY id"
        ).fetchall()
    assert stored == (regenerable.ebay_id, "NEEDS_REVIEW")
    assert runs == [("CATEGORY", "VALIDATED"), ("FIELDS", "VALIDATED")]


def test_invented_category_id_automatically_refines_instead_of_requesting_json_fix(tmp_path):
    class InventedIdTaxonomy(Taxonomy):
        def get_category_candidates(self, marketplace_id, query):
            if query == "Pulvérisateur Électrique à Dos à Batterie":
                return (
                    CategoryCandidate(
                        "178984",
                        "Pulvérisateurs de jardin",
                        ("Jardin, terrasse", "Pulvérisateurs de jardin"),
                        True,
                    ),
                )
            return super().get_category_candidates(marketplace_id, query)

    app, _ = _app(tmp_path, taxonomy=InventedIdTaxonomy())
    client = app.test_client()
    product_draft_id = _capture(client)

    response = _post(
        client,
        "listing-prompt",
        product_draft_id,
        categoryResponse={
            "selected_category_id": "20547",
            "reason": "Catégorie de pulvérisation de jardin.",
            "evidence": "Pulvérisateur Électrique à Dos à Batterie",
            "refined_query": None,
        },
    )

    assert response.status_code == 422
    body = response.get_json()
    assert body["code"] == "category_refinement_required"
    assert body["replaceOriginalPrompt"] is True
    assert body["refinedQuery"] == "Pulvérisateur Électrique à Dos à Batterie"
    assert '"category_id": "178984"' in body["correctionPrompt"]
    assert "category_not_candidate" not in body.get("error", "")


def listing_response():
    return {
        "title": "ACME durable floor mat",
        "description": "A durable floor mat.",
        "aspects": [{"name": "Marque", "value": "ACME", "evidence": "ACME"}],
        "images": ["https://m.media-amazon.com/images/I/mat.jpg"],
        "primary_image": "https://m.media-amazon.com/images/I/mat.jpg",
    }


def test_assisted_chat_runs_two_validated_prompts_then_creates_internal_draft(tmp_path):
    app, database = _app(tmp_path)
    client = app.test_client()
    product_draft_id = _capture(client)

    category_prompt = _post(client, "category-prompt", product_draft_id)
    assert category_prompt.status_code == 200
    assert category_prompt.get_json()["stage"] == "CATEGORY"
    assert "EXPECTED RESPONSE JSON SCHEMA" in category_prompt.get_json()["prompt"]
    assert category_prompt.get_json()["chatUrl"].endswith("temporary-chat=true")
    assert "MAIN PRODUCT IMAGE" not in category_prompt.get_json()["prompt"]

    listing_prompt = _post(
        client,
        "listing-prompt",
        product_draft_id,
        categoryResponse=category_response(),
    )
    assert listing_prompt.status_code == 200
    assert listing_prompt.get_json()["stage"] == "FIELDS"
    assert "Marque" in listing_prompt.get_json()["prompt"]
    assert listing_prompt.get_json()["primaryImageUrl"] == "https://m.media-amazon.com/images/I/mat.jpg"
    assert "MAIN PRODUCT IMAGE" in listing_prompt.get_json()["prompt"]
    assert "![](https://m.media-amazon.com/images/I/mat.jpg)" in listing_prompt.get_json()["prompt"]
    assert "DESCRIPTION TEMPLATE OVERRIDE" not in listing_prompt.get_json()["prompt"]
    assert "server owns the supplier description" in listing_prompt.get_json()["prompt"].casefold()

    completed = _post(
        client,
        "complete",
        product_draft_id,
        categoryResponse=category_response(),
        listingResponse=listing_response(),
    )
    assert completed.status_code == 201
    assert completed.get_json()["status"] == "NEEDS_REVIEW"
    assert completed.get_json()["nextStep"] == "HUMAN_REVIEW"

    with sqlite3.connect(database) as conn:
        assert conn.execute("SELECT status FROM ebayListingDrafts").fetchone() == ("NEEDS_REVIEW",)
        runs = conn.execute("SELECT step, provider, model, mode FROM ebayLlmRuns ORDER BY id").fetchall()
    assert runs == [
        ("CATEGORY", "manual-chat", "developer-selected", "mock"),
        ("FIELDS", "manual-chat", "developer-selected", "mock"),
    ]


def test_complete_accepts_light_fields_response_and_restores_supplier_content(tmp_path):
    app, database = _app(tmp_path)
    client = app.test_client()
    product_draft_id = _capture(client)
    response = listing_response()
    light_response = {
        "title": response["title"],
        "aspects": response["aspects"],
    }

    completed = _post(
        client,
        "complete",
        product_draft_id,
        categoryResponse=category_response(),
        listingResponse=light_response,
    )

    assert completed.status_code == 201
    with sqlite3.connect(database) as conn:
        snapshot = json.loads(
            conn.execute("SELECT currentSnapshotJson FROM ebayListingDrafts").fetchone()[0]
        )
    assert snapshot["proposal"]["description"] == "A durable floor mat."
    assert snapshot["proposal"]["images"] == [
        "https://m.media-amazon.com/images/I/mat.jpg"
    ]
    assert snapshot["proposal"]["primary_image"] == (
        "https://m.media-amazon.com/images/I/mat.jpg"
    )


def test_accepted_category_is_pinned_from_positive_memory_on_next_prompt(tmp_path):
    class CountingTaxonomy(Taxonomy):
        def __init__(self):
            self.suggestion_calls = 0

        def get_category_candidates(self, marketplace_id, query):
            self.suggestion_calls += 1
            return super().get_category_candidates(marketplace_id, query)

    taxonomy = CountingTaxonomy()
    app, _ = _app(tmp_path, taxonomy=taxonomy)
    client = app.test_client()
    product_draft_id = _capture(client)

    accepted = _post(
        client,
        "listing-prompt",
        product_draft_id,
        categoryResponse=category_response(),
    )
    assert accepted.status_code == 200

    next_prompt = _post(client, "category-prompt", product_draft_id)
    assert next_prompt.status_code == 200
    body = next_prompt.get_json()
    assert body["rememberedCategoryId"] == "2"
    assert body["pinnedCurrentCategoryId"] is None
    assert "ACCEPTED CATEGORY MEMORY" in body["prompt"]
    assert "REMEMBERED CATEGORY: 2" in body["prompt"]
    assert taxonomy.suggestion_calls == 1


def test_previously_rejected_query_does_not_become_positive_category_memory(tmp_path):
    app, database = _app(tmp_path)
    client = app.test_client()
    product_draft_id = _capture(client)
    TaxonomyQueryRejectionMemory(database, clock=lambda: 100).record_rejection(
        "EBAY_FR",
        "Test floor mat",
        ("1", "2"),
        source_type="amazon",
        source_id="B0FXG8GV2B",
        product_draft_id=product_draft_id,
    )

    response = _post(
        client,
        "listing-prompt",
        product_draft_id,
        categoryResponse=category_response(),
    )

    assert response.status_code == 200
    with sqlite3.connect(database) as conn:
        assert conn.execute(
            "SELECT count(*) FROM ebayTaxonomyCategoryMemory"
        ).fetchone()[0] == 0
    assert TaxonomyQueryRejectionMemory(database).get_rejection(
        "EBAY_FR", "Test floor mat"
    ) is not None


def test_category_prompt_uses_active_ebay_listing_categories_before_suggestions(tmp_path):
    class CountingTaxonomy(Taxonomy):
        def __init__(self):
            self.suggestion_calls = 0

        def get_category_candidates(self, marketplace_id, query):
            self.suggestion_calls += 1
            return super().get_category_candidates(marketplace_id, query)

    class Discovery:
        def discover(self, marketplace_id, source):
            return BrowseCategoryDiscovery(
                marketplace_id,
                "mpn",
                "ACME B0FXG8GV2B",
                7,
                (BrowseCategory("2", "Floor mats", 7),),
                False,
            )

    taxonomy = CountingTaxonomy()
    app, database = _app(tmp_path, taxonomy=taxonomy)
    app.config["EBAY_LISTING_CATEGORY_DISCOVERY"] = Discovery()
    client = app.test_client()
    product_draft_id = _capture(client)

    response = _post(client, "category-prompt", product_draft_id)

    assert response.status_code == 200
    body = response.get_json()
    assert body["browseCategoryQuery"] == "ACME B0FXG8GV2B"
    assert body["browseCategoryIds"] == ["2"]
    assert body["categoryCandidateSource"] == "ebay_browse"
    assert "EBAY MARKET EVIDENCE" in body["prompt"]
    assert taxonomy.suggestion_calls == 0

    accepted = _post(
        client,
        "listing-prompt",
        product_draft_id,
        categoryResponse=category_response(),
    )
    assert accepted.status_code == 200
    with sqlite3.connect(database) as conn:
        winning_queries = {
            row[0]
            for row in conn.execute(
                "SELECT winningQuery FROM ebayTaxonomyCategoryMemory"
            ).fetchall()
        }
    assert "acme b0fxg8gv2b" in winning_queries


def test_category_prompt_can_recover_with_browse_evidence_after_refinement(tmp_path):
    class CountingTaxonomy(Taxonomy):
        def __init__(self):
            self.suggestion_calls = 0

        def get_category_candidates(self, marketplace_id, query):
            self.suggestion_calls += 1
            return super().get_category_candidates(marketplace_id, query)

    class Discovery:
        def discover(self, marketplace_id, source):
            return BrowseCategoryDiscovery(
                marketplace_id,
                "product_type",
                "floor mat",
                12,
                (BrowseCategory("2", "Floor mats", 12),),
                False,
            )

    taxonomy = CountingTaxonomy()
    app, _ = _app(tmp_path, taxonomy=taxonomy)
    app.config["EBAY_LISTING_CATEGORY_DISCOVERY"] = Discovery()
    client = app.test_client()
    product_draft_id = _capture(client)

    response = _post(
        client,
        "category-prompt",
        product_draft_id,
        taxonomyQuery="bad first query",
        taxonomyQueryHistory=["bad first query"],
    )

    assert response.status_code == 200
    assert response.get_json()["categoryCandidateSource"] == "ebay_browse"
    assert response.get_json()["browseCategoryIds"] == ["2"]
    assert taxonomy.suggestion_calls == 0


def test_fields_and_complete_keep_refined_taxonomy_candidates_instead_of_browse(tmp_path):
    class RefinementTaxonomy(Taxonomy):
        def get_category_candidates(self, marketplace_id, query):
            assert (marketplace_id, query) == ("EBAY_FR", "spring compressor")
            return (
                CategoryCandidate(
                    "3",
                    "Spring compressors",
                    ("Vehicle tools", "Spring compressors"),
                    True,
                ),
            )

        def confirm_category_leaf(self, marketplace_id, category_id):
            if category_id == "3":
                return CategoryCandidate(
                    "3",
                    "Spring compressors",
                    ("Vehicle tools", "Spring compressors"),
                    True,
                )
            return super().confirm_category_leaf(marketplace_id, category_id)

        def get_or_refresh_category_aspects(self, marketplace_id, category_id):
            if category_id == "3":
                return (AspectDefinition("Marque", True, "FREE_TEXT", "SINGLE", ()),)
            return super().get_or_refresh_category_aspects(marketplace_id, category_id)

    class InitialBrowseDiscovery:
        def discover(self, marketplace_id, source):
            return BrowseCategoryDiscovery(
                marketplace_id,
                "product_type",
                "floor mat",
                12,
                (BrowseCategory("2", "Floor mats", 12),),
                False,
            )

    app, _ = _app(tmp_path, taxonomy=RefinementTaxonomy())
    app.config["EBAY_LISTING_CATEGORY_DISCOVERY"] = InitialBrowseDiscovery()
    client = app.test_client()
    product_draft_id = _capture(client)
    category = {
        "selected_category_id": "3",
        "reason": "The refined category matches the product.",
        "evidence": "durable floor mat",
        "refined_query": None,
    }
    continuation = {
        "taxonomyQuery": "spring compressor",
        "taxonomyQueryHistory": ["bad initial query"],
        "categoryResponse": category,
    }

    fields = _post(client, "listing-prompt", product_draft_id, **continuation)
    assert fields.status_code == 200, fields.get_json()
    assert fields.get_json()["selectedCategoryId"] == "3"

    completed = _post(
        client,
        "complete",
        product_draft_id,
        **continuation,
        listingResponse=listing_response(),
    )
    assert completed.status_code == 201, completed.get_json()
    assert completed.get_json()["stage"] == "DRAFT"


def test_complete_reuses_the_category_request_that_generated_fields(tmp_path):
    class BrowseOnlyCategoryTaxonomy(Taxonomy):
        def confirm_category_leaf(self, marketplace_id, category_id):
            if category_id == "3":
                return CategoryCandidate(
                    "3", "Electric fences", ("Garden", "Electric fences"), True
                )
            return super().confirm_category_leaf(marketplace_id, category_id)

        def get_or_refresh_category_aspects(self, marketplace_id, category_id):
            if category_id == "3":
                return (AspectDefinition("Marque", True, "FREE_TEXT", "SINGLE", ()),)
            return super().get_or_refresh_category_aspects(marketplace_id, category_id)

    class Discovery:
        def discover(self, marketplace_id, source):
            return BrowseCategoryDiscovery(
                marketplace_id,
                "product_type",
                "electric fence",
                8,
                (BrowseCategory("3", "Electric fences", 8),),
                False,
            )

    app, _ = _app(tmp_path, taxonomy=BrowseOnlyCategoryTaxonomy())
    app.config["EBAY_LISTING_CATEGORY_DISCOVERY"] = Discovery()
    client = app.test_client()
    product_draft_id = _capture(client)
    category = {
        "selected_category_id": "3",
        "reason": "The product is an electric fence.",
        "evidence": "durable floor mat",
        "refined_query": None,
    }

    fields = _post(
        client,
        "listing-prompt",
        product_draft_id,
        categoryResponse=category,
    )
    completed = _post(
        client,
        "complete",
        product_draft_id,
        categoryResponse=category,
        listingResponse=listing_response(),
    )

    assert fields.status_code == 200
    assert completed.status_code == 201, completed.get_json()
    assert completed.get_json()["stage"] == "DRAFT"


def test_regeneration_uses_fresh_category_response_instead_of_live_category(tmp_path, monkeypatch):
    from projects.seller_workspace.services.ebay.listing.listing_regeneration import RegenerableListing

    app, _ = _app(tmp_path)
    client = app.test_client()
    product_draft_id = _capture(client)
    regenerable = RegenerableListing(
        shop_id=1,
        ebay_id="398371707119",
        marketplace_id="EBAY_FR",
        listing_title="Old listing in wrong category",
        listing_url="https://www.ebay.fr/itm/398371707119",
        category_id="71273",
        category_name="Aspirateurs et souffleurs de feuilles",
        product_id=product_draft_id,
        source_url="https://www.amazon.co.uk/dp/B0FXG8GV2B",
        source_title="Test floor mat",
        source_reference="B0FXG8GV2B",
        api_model="trading",
        sku=None,
        offer_id=None,
        current={
            "title": "Old listing in wrong category",
            "description": "Old description",
            "images": [],
            "aspects": [],
            "category_id": "71273",
            "category_name": "Aspirateurs et souffleurs de feuilles",
        },
    )
    monkeypatch.setattr(
        "projects.seller_workspace.services.ebay.listing.assisted_chat_api.resolve_listing_for_regeneration",
        lambda *args, **kwargs: regenerable,
    )

    response = _post(
        client,
        "listing-prompt",
        product_draft_id,
        regenerateEbayId=regenerable.ebay_id,
        categoryResponse=category_response(),
    )

    assert response.status_code == 200, response.get_json()
    body = response.get_json()
    assert body["purpose"] == "regenerate"
    assert body["selectedCategoryId"] == "2"
    assert body["categoryResponse"] == category_response()
    assert '"category_id": "71273"' in body["prompt"]


def test_regeneration_listing_prompt_requires_a_fresh_category_response(tmp_path, monkeypatch):
    app, _ = _app(tmp_path)
    client = app.test_client()
    product_draft_id = _capture(client)
    monkeypatch.setattr(
        "projects.seller_workspace.services.ebay.listing.assisted_chat_api.resolve_listing_for_regeneration",
        lambda *args, **kwargs: SimpleNamespace(marketplace_id="EBAY_FR"),
    )

    response = _post(
        client,
        "listing-prompt",
        product_draft_id,
        regenerateEbayId="398371707119",
    )

    assert response.status_code == 422
    assert response.get_json()["error"] == "categoryResponse must be a JSON object"


def test_title_only_regeneration_skips_taxonomy_and_persists_only_new_title(
    tmp_path, monkeypatch
):
    from projects.seller_workspace.services.ebay.listing.listing_regeneration import RegenerableListing

    app, database = _app(tmp_path)
    client = app.test_client()
    product_draft_id = _capture(client)
    regenerable = RegenerableListing(
        shop_id=1,
        ebay_id="398371707119",
        marketplace_id="EBAY_FR",
        listing_title="Ancien titre eBay",
        listing_url="https://www.ebay.fr/itm/398371707119",
        category_id="71273",
        category_name="Perceuses magnétiques",
        product_id=9,
        source_url="https://www.amazon.co.uk/dp/B0FXG8GV2B",
        source_title="Test floor mat",
        source_reference="B0FXG8GV2B",
        api_model="trading",
        sku=None,
        offer_id=None,
        current={
            "title": "Ancien titre eBay",
            "description": "Description eBay existante",
            "images": ["https://i.ebayimg.com/images/g/live/s-l1600.jpg"],
            "aspects": [{"name": "Marque", "value": "ACME"}],
            "category_id": "71273",
            "category_name": "Perceuses magnétiques",
        },
        product_draft_id=product_draft_id,
    )
    monkeypatch.setattr(
        "projects.seller_workspace.services.ebay.listing.assisted_chat_api.resolve_listing_for_regeneration",
        lambda *args, **kwargs: regenerable,
    )
    options = {
        "optimizeTitle": True,
        "reevaluateCategory": False,
        "refreshSupplier": False,
        "humanReview": True,
    }

    prompt = _post(
        client,
        "title-prompt",
        product_draft_id,
        regenerateEbayId=regenerable.ebay_id,
        regenerationOptions=options,
    )
    completed = _post(
        client,
        "complete",
        product_draft_id,
        regenerateEbayId=regenerable.ebay_id,
        regenerationOptions=options,
        categoryResponse={
            "selected_category_id": "71273",
            "reason": "Keep current category",
            "evidence": "Existing listing",
            "refined_query": None,
        },
        listingResponse={"title": "ACME Tapis de sol robuste antidérapant 80 x 120 cm noir"},
    )

    assert prompt.status_code == 200, prompt.get_json()
    assert prompt.get_json()["stage"] == "TITLE"
    assert "Return no category, aspects, description, images" in prompt.get_json()["prompt"]
    assert completed.status_code == 201, completed.get_json()
    with sqlite3.connect(database) as conn:
        snapshot = json.loads(
            conn.execute(
                "SELECT currentSnapshotJson FROM ebayListingDrafts WHERE id=?",
                (completed.get_json()["draftId"],),
            ).fetchone()[0]
        )
    assert snapshot["proposal"] == {
        "title": "ACME Tapis de sol robuste antidérapant 80 x 120 cm noir",
        "description": "",
        "aspects": [],
        "images": ["https://i.ebayimg.com/images/g/live/s-l1600.jpg"],
        "primary_image": "https://i.ebayimg.com/images/g/live/s-l1600.jpg",
    }
    assert snapshot["category"]["selected_category_id"] == "71273"
    # Title-only acceptance must not require or recover media. It validates
    # only the minimal title contract and leaves live media untouched.
    snapshot["proposal"]["images"] = []
    snapshot["proposal"]["primary_image"] = ""
    with sqlite3.connect(database) as conn:
        conn.execute(
            "UPDATE ebayListingDrafts SET currentSnapshotJson=? WHERE id=?",
            (json.dumps(snapshot), completed.get_json()["draftId"]),
        )
    repeated = _post(
        client,
        "complete",
        product_draft_id,
        regenerateEbayId=regenerable.ebay_id,
        regenerationOptions=options,
        categoryResponse={
            "selected_category_id": "71273",
            "reason": "Keep current category",
            "evidence": "Existing listing",
            "refined_query": None,
        },
        listingResponse={"title": "ACME Tapis de sol robuste antidérapant 80 x 120 cm noir"},
    )
    assert repeated.status_code == 201, repeated.get_json()
    from projects.seller_workspace.services.ebay.listing import assisted_chat_api as chat_api

    with app.app_context():
        accepted = chat_api._accept_title_only_extension_draft(
            completed.get_json()["draftId"],
            1,
        )
    assert accepted.status == "VALIDATED_DRAFT"
    assert accepted.current_snapshot["proposal"]["images"] == []


def test_regeneration_human_review_requires_a_server_verified_confirmation(tmp_path):
    app, database = _app(tmp_path)
    draft_id = 991
    with sqlite3.connect(database) as conn:
        conn.execute(
            """
            INSERT INTO ebayListingDrafts (
                id, shopId, marketplaceId, sourceId,
                proposedSnapshotJson, currentSnapshotJson, status, targetEbayId
            ) VALUES (?, 1, 'EBAY_FR', 'guard-test', '{}', '{}', 'VALIDATED_DRAFT', '123456789012')
            """,
            (draft_id,),
        )
    AssistedPublicationRepository(database).set_status(
        draft_id,
        "AWAITING_CONFIRMATION",
        fee_estimate={
            "source": "listing_regeneration",
            "regenerationOptions": {"humanReview": True},
        },
    )
    from projects.seller_workspace.services.ebay.listing import assisted_chat_api as chat_api

    with app.app_context():
        with pytest.raises(ListingContractError, match="explicit human confirmation"):
            chat_api._require_regeneration_human_confirmation({}, draft_id)
        chat_api._require_regeneration_human_confirmation(
            {"humanReviewConfirmation": f"CONFIRM-HUMAN-REGENERATION-{draft_id}"},
            draft_id,
        )


def test_complete_returns_correction_prompt_when_title_is_too_long(tmp_path):
    app, _ = _app(tmp_path)
    client = app.test_client()
    product_draft_id = _capture(client)
    too_long = dict(listing_response())
    too_long["title"] = "x" * 81

    rejected = _post(
        client,
        "complete",
        product_draft_id,
        categoryResponse=category_response(),
        listingResponse=too_long,
    )

    assert rejected.status_code == 422
    payload = rejected.get_json()
    assert "title_too_long" in payload["error"]
    assert payload["issues"][0]["code"] == "title_too_long"
    assert payload["issues"][0]["field"] == "title"
    assert f"{len(too_long['title'])} characters" in payload["issues"][0]["message"]
    assert "VALIDATION FAILED" in payload["correctionPrompt"]
    assert payload["correctionKind"] == "listing"
    assert too_long["title"] in payload["correctionPrompt"]
    assert "shorten the title to at most 80" in payload["correctionPrompt"]


def test_complete_returns_schema_correction_when_listing_json_repeats_category(tmp_path):
    app, _ = _app(tmp_path)
    client = app.test_client()
    product_draft_id = _capture(client)

    rejected = _post(
        client,
        "complete",
        product_draft_id,
        categoryResponse=category_response(),
        listingResponse=category_response(),
    )

    assert rejected.status_code == 422
    payload = rejected.get_json()
    assert payload["correctionKind"] == "listing"
    assert "WRONG JSON SCHEMA" in payload["correctionPrompt"]
    assert "selected_category_id" in payload["correctionPrompt"]
    assert "FIELDS JSON object" in payload["correctionPrompt"]


def test_complete_returns_correction_prompt_on_fields_contract_error(tmp_path):
    app, _ = _app(tmp_path)
    client = app.test_client()
    product_draft_id = _capture(client)
    listing = dict(listing_response())
    listing["title"] = "x" * 81

    rejected = _post(
        client,
        "complete",
        product_draft_id,
        categoryResponse=category_response(),
        listingResponse=listing,
    )

    assert rejected.status_code == 422
    payload = rejected.get_json()
    assert "80" in payload["error"]
    assert payload["correctionKind"] == "listing"
    assert "VALIDATION FAILED" in payload["correctionPrompt"]
    assert "title_too_long" in payload["correctionPrompt"]
    assert "never an empty string" in payload["correctionPrompt"]


def test_complete_persists_extension_advertising_rate_on_the_product_draft(tmp_path):
    app, database = _app(tmp_path)
    client = app.test_client()
    product_draft_id = _capture(client)

    completed = _post(
        client,
        "complete",
        product_draft_id,
        categoryResponse=category_response(),
        listingResponse=listing_response(),
        advertisingRate=4.5,
    )

    assert completed.status_code == 201
    assert completed.get_json()["advertisingRate"] is None
    assert get_product_draft_advertising_rate(
        1, product_draft_id, database=database
    ) is None


def test_listing_prompt_keeps_visual_template_description_server_owned(tmp_path):
    app, _ = _app(tmp_path)
    client = app.test_client()
    product_draft_id = _capture(client)

    listing_prompt = _post(
        client,
        "listing-prompt",
        product_draft_id,
        categoryResponse=category_response(),
        descriptionTemplate="story_v1",
    )

    assert listing_prompt.status_code == 200
    prompt = listing_prompt.get_json()["prompt"]
    assert "DESCRIPTION TEMPLATE OVERRIDE" not in prompt
    assert "{{IMAGE:1}}" not in prompt
    assert '"server_owned_fields"' in prompt


def test_complete_persists_selected_description_template(tmp_path):
    app, database = _app(tmp_path)
    client = app.test_client()
    product_draft_id = _capture(client)
    listing = listing_response()
    listing["description"] = "<script>legacy copy must be ignored</script>"
    listing["images"] = ["not-a-valid-url"]
    listing["primary_image"] = "not-a-valid-url"

    completed = _post(
        client,
        "complete",
        product_draft_id,
        categoryResponse=category_response(),
        listingResponse=listing,
        descriptionTemplate="hero_v1",
    )

    assert completed.status_code == 201
    with sqlite3.connect(database) as conn:
        snapshot = json.loads(
            conn.execute("SELECT currentSnapshotJson FROM ebayListingDrafts").fetchone()[0]
        )
    assert snapshot["description_template"] == "hero_v1"
    assert snapshot["proposal"]["description"] == "A durable floor mat."


def test_assisted_chat_rejects_invalid_json_contract_and_cross_shop_access(tmp_path):
    app, _ = _app(tmp_path)
    client = app.test_client()
    product_draft_id = _capture(client)

    invalid = _post(
        client,
        "listing-prompt",
        product_draft_id,
        categoryResponse={"selected_category_id": "999", "reason": "x", "evidence": "Test floor mat"},
    )
    assert invalid.status_code == 422
    invalid_payload = invalid.get_json()
    assert invalid_payload["code"] == "category_refinement_required"
    assert invalid_payload["correctionKind"] == "category"
    assert "AVAILABLE EBAY CATEGORY IDS" in invalid_payload["correctionPrompt"]
    assert "selected_category_id" in invalid_payload["correctionPrompt"]

    cross_shop = client.post(
        "/api/ebay/listing-assistant/category-prompt",
        json={"shopId": 11, "productDraftId": product_draft_id, "marketplaceId": "EBAY_FR"},
        headers={"Authorization": "Bearer shop-eleven-secret"},
    )
    assert cross_shop.status_code == 401
    assert "does not belong" in cross_shop.get_json()["error"]


def test_assisted_chat_preflight_is_available_to_extension(tmp_path):
    app, _ = _app(tmp_path)

    response = app.test_client().options("/api/ebay/listing-assistant/category-prompt")

    assert response.status_code == 204
    assert response.headers["Access-Control-Allow-Origin"] == "*"


def test_rejected_fields_response_is_audited_with_validation_issues(tmp_path):
    app, database = _app(tmp_path)
    client = app.test_client()
    product_draft_id = _capture(client)
    rejected_fields = listing_response()
    rejected_fields.pop("title")

    response = _post(
        client,
        "complete",
        product_draft_id,
        categoryResponse=category_response(),
        listingResponse=rejected_fields,
    )

    assert response.status_code == 422
    with sqlite3.connect(database) as conn:
        status, audited_json = conn.execute(
            "SELECT status, responseJson FROM ebayLlmRuns ORDER BY id DESC LIMIT 1"
        ).fetchone()
    assert status == "REJECTED"
    audited = json.loads(audited_json)
    assert audited["_validation_issues"]
    assert audited["_validation_issues"][0]["code"] == "contract_error"


def test_extension_loads_authenticated_ready_seller_marketplaces(tmp_path, monkeypatch):
    app, _ = _app(tmp_path)
    values = (
        SimpleNamespace(
            ready=True,
            to_dict=lambda: {
                "marketplaceId": "EBAY_FR",
                "label": "eBay France",
                "currency": "EUR",
                "ready": True,
                "configured": True,
                "missing": [],
            },
        ),
        SimpleNamespace(
            ready=False,
            to_dict=lambda: {
                "marketplaceId": "EBAY_GB",
                "label": "eBay Royaume-Uni",
                "currency": "GBP",
                "ready": False,
                "configured": False,
                "missing": ["payment_policy"],
            },
        ),
    )
    monkeypatch.setattr(
        "projects.seller_workspace.services.ebay.listing.assisted_chat_api.discover_shop_seller_marketplaces",
        lambda shop_id, database, refresh: values,
    )

    response = app.test_client().post(
        "/api/ebay/listing-assistant/marketplaces",
        json={"shopId": 1},
        headers={"Authorization": "Bearer shop-one-secret"},
    )

    assert response.status_code == 200
    assert [
        value["marketplaceId"] for value in response.get_json()["availableMarketplaces"]
    ] == ["EBAY_FR"]


def test_extension_marketplaces_rejects_invalid_shop_token(tmp_path):
    app, _ = _app(tmp_path)

    response = app.test_client().post(
        "/api/ebay/listing-assistant/marketplaces",
        json={"shopId": 1},
        headers={"Authorization": "Bearer wrong"},
    )

    assert response.status_code == 401


def test_extension_direct_mode_validates_internal_draft_then_creates_only_ebay_draft(
    tmp_path, monkeypatch
):
    app, database = _app(tmp_path)
    client = app.test_client()
    product_draft_id = _capture(client)
    completed = _post(
        client,
        "complete",
        product_draft_id,
        categoryResponse=category_response(),
        listingResponse=listing_response(),
    )
    draft_id = completed.get_json()["draftId"]
    _provide_mpn(client, product_draft_id, draft_id)
    calls = []

    def fake_submit(stored):
        calls.append((stored.draft_id, stored.status))
        submission = SimpleNamespace(
            status="CREATED",
            item_draft_id="item-draft-1",
            sell_flow_url="https://www.ebay.fr/sl/sell/item-draft-1",
        )
        return SimpleNamespace(submission=submission, created=True, reused=False)

    monkeypatch.setattr("projects.seller_workspace.services.ebay.listing.assisted_chat_api._submit_seller_item_draft", fake_submit)
    response = _post(
        client,
        "item-draft",
        product_draft_id,
        draftId=draft_id,
        confirmImageRights=True,
    )

    assert response.status_code == 201
    assert response.get_json()["itemDraftId"] == "item-draft-1"
    assert response.get_json()["published"] is False
    assert calls == [(draft_id, "VALIDATED_DRAFT")]
    with sqlite3.connect(database) as conn:
        assert conn.execute(
            "SELECT status, reviewCount FROM ebayListingDrafts WHERE id = ?", (draft_id,)
        ).fetchone() == ("VALIDATED_DRAFT", 1)
        assert conn.execute(
            "SELECT reviewer, decision FROM ebayDraftReviewEvents WHERE listingDraftId = ?",
            (draft_id,),
        ).fetchone() == ("extension-shop-1", "CORRECT")


def test_extension_direct_mode_requires_explicit_image_confirmation(tmp_path):
    app, _ = _app(tmp_path)
    client = app.test_client()
    product_draft_id = _capture(client)

    response = _post(client, "item-draft", product_draft_id, draftId=1)

    assert response.status_code == 422
    assert "confirmImageRights" in response.get_json()["error"]


def test_item_draft_returns_missing_required_aspects(tmp_path):
    app, _ = _app(tmp_path)
    client = app.test_client()
    product_draft_id = _capture(client)
    completed = _post(
        client,
        "complete",
        product_draft_id,
        categoryResponse=category_response(),
        listingResponse=listing_response(),
    )
    assert completed.status_code == 201
    draft_id = completed.get_json()["draftId"]

    missing = _post(
        client,
        "item-draft",
        product_draft_id,
        draftId=draft_id,
        confirmImageRights=True,
    )

    assert missing.status_code == 409
    body = missing.get_json()
    assert body["code"] == "required_aspect_missing"
    assert [item["name"] for item in body["missingAspects"]] == ["Numéro de pièce fabricant"]


def test_prepare_publication_reopens_already_validated_draft_missing_mpn(tmp_path, monkeypatch):
    app, database = _app(tmp_path)
    client = app.test_client()
    product_draft_id = _capture(client)
    completed = _post(
        client,
        "complete",
        product_draft_id,
        categoryResponse=category_response(),
        listingResponse=listing_response(),
    )
    draft_id = completed.get_json()["draftId"]
    with sqlite3.connect(database) as conn:
        conn.execute(
            "UPDATE ebayListingDrafts SET status = 'VALIDATED_DRAFT' WHERE id = ?",
            (draft_id,),
        )
    def fake_prepare(stored, publication_mode, database, advertising_rate=None):
        assert stored.status == "VALIDATED_DRAFT"
        aspects = stored.current_snapshot["proposal"]["aspects"]
        assert next(
            item["value"]
            for item in aspects
            if item["name"] == "Numéro de pièce fabricant"
        ) == "Non applicable"
        return {
            "stage": "AWAITING_CONFIRMATION",
            "draftId": stored.draft_id,
            "status": "AWAITING_CONFIRMATION",
            "published": False,
        }

    monkeypatch.setattr(
        "projects.seller_workspace.services.ebay.listing.assisted_chat_api.prepare_assisted_publication", fake_prepare
    )
    prepared = _post(
        client,
        "prepare-publication",
        product_draft_id,
        draftId=draft_id,
        confirmImageRights=True,
    )
    assert prepared.status_code == 200
    with sqlite3.connect(database) as conn:
        assert conn.execute(
            "SELECT status FROM ebayListingDrafts WHERE id = ?", (draft_id,)
        ).fetchone()[0] == "VALIDATED_DRAFT"


def test_extension_prepares_fee_confirmation_then_publishes_stock_zero(tmp_path, monkeypatch):
    app, database = _app(tmp_path)
    client = app.test_client()
    product_draft_id = _capture(client)
    completed = _post(
        client,
        "complete",
        product_draft_id,
        categoryResponse=category_response(),
        listingResponse=listing_response(),
    )
    draft_id = completed.get_json()["draftId"]
    _provide_mpn(client, product_draft_id, draft_id)

    def fake_prepare(stored, publication_mode, database):
        assert stored.status == "VALIDATED_DRAFT"
        assert publication_mode == "review"
        return {
            "stage": "AWAITING_CONFIRMATION",
            "draftId": stored.draft_id,
            "status": "AWAITING_CONFIRMATION",
            "feeEstimate": {"total": {"value": "0.35", "currency": "EUR"}},
            "published": False,
        }

    def fake_confirm(stored, publication_mode, database):
        assert stored.status == "VALIDATED_DRAFT"
        assert publication_mode == "review"
        return {
            "stage": "COMPLETED",
            "draftId": stored.draft_id,
            "status": "COMPLETED",
            "listingId": "395678371750",
            "availableQuantity": 0,
            "stockStatus": "Validation req.",
            "published": True,
        }

    monkeypatch.setattr(
        "projects.seller_workspace.services.ebay.listing.assisted_chat_api.prepare_assisted_publication", fake_prepare
    )
    monkeypatch.setattr(
        "projects.seller_workspace.services.ebay.listing.assisted_chat_api.confirm_assisted_publication", fake_confirm
    )
    prepared = _post(
        client,
        "prepare-publication",
        product_draft_id,
        draftId=draft_id,
        confirmImageRights=True,
    )
    assert prepared.status_code == 200
    assert prepared.get_json()["feeEstimate"]["total"] == {"value": "0.35", "currency": "EUR"}
    assert prepared.get_json()["published"] is False

    missing_confirmation = _post(
        client,
        "confirm-publication",
        product_draft_id,
        draftId=draft_id,
        confirmation="yes",
        confirmEstimatedFees=True,
    )
    assert missing_confirmation.status_code == 422

    published = _post(
        client,
        "confirm-publication",
        product_draft_id,
        draftId=draft_id,
        confirmation=f"PUBLISH-OUT-OF-STOCK-{draft_id}",
        confirmEstimatedFees=True,
    )
    assert published.status_code == 201
    assert published.get_json()["stockStatus"] == "Validation req."
    assert published.get_json()["availableQuantity"] == 0


def test_prepare_publication_recovers_equivalent_draft_after_retry_moved_lineage(
    tmp_path, monkeypatch
):
    app, database = _app(tmp_path)
    client = app.test_client()
    product_draft_id = _capture(client)
    completed = _post(
        client,
        "complete",
        product_draft_id,
        categoryResponse=category_response(),
        listingResponse=listing_response(),
    )
    linked_draft_id = completed.get_json()["draftId"]
    _provide_mpn(client, product_draft_id, linked_draft_id)
    with sqlite3.connect(database) as conn:
        row = conn.execute(
            """
            SELECT shopId, marketplaceId, sourceId, proposedSnapshotJson,
                   currentSnapshotJson, targetEbayId
            FROM ebayListingDrafts WHERE id = ?
            """,
            (linked_draft_id,),
        ).fetchone()
        cursor = conn.execute(
            """
            INSERT INTO ebayListingDrafts (
                shopId, marketplaceId, sourceId, proposedSnapshotJson,
                currentSnapshotJson, status, targetEbayId
            ) VALUES (?, ?, ?, ?, ?, 'NEEDS_REVIEW', ?)
            """,
            row,
        )
        stale_draft_id = int(cursor.lastrowid)

    def fake_prepare(stored, publication_mode, database):
        assert stored.draft_id == linked_draft_id
        return {"stage": "AWAITING_CONFIRMATION", "status": "AWAITING_CONFIRMATION"}

    monkeypatch.setattr(
        "projects.seller_workspace.services.ebay.listing.assisted_chat_api.prepare_assisted_publication", fake_prepare
    )
    response = _post(
        client,
        "prepare-publication",
        product_draft_id,
        draftId=stale_draft_id,
        confirmImageRights=True,
    )

    assert response.status_code == 200
    assert response.get_json()["draftId"] == linked_draft_id


def test_extension_can_poll_persisted_publication_progress(tmp_path):
    app, database = _app(tmp_path)
    client = app.test_client()
    product_draft_id = _capture(client)
    completed = _post(
        client,
        "complete",
        product_draft_id,
        categoryResponse=category_response(),
        listingResponse=listing_response(),
    )
    draft_id = completed.get_json()["draftId"]
    with sqlite3.connect(database) as conn:
        conn.execute(
            "INSERT INTO ebayAssistedPublicationWorkflows (listingDraftId, status) VALUES (?, ?)",
            (draft_id, "UPLOADING_MEDIA"),
        )
    response = _post(
        client, "publication-status", product_draft_id, draftId=draft_id
    )
    assert response.status_code == 200
    assert response.get_json()["status"] == "UPLOADING_MEDIA"


def test_extension_immediate_mode_uses_distinct_confirmation_and_live_quantity(
    tmp_path, monkeypatch
):
    app, _ = _app(tmp_path)
    client = app.test_client()
    product_draft_id = _capture(client)
    completed = _post(
        client,
        "complete",
        product_draft_id,
        categoryResponse=category_response(),
        listingResponse=listing_response(),
    )
    draft_id = completed.get_json()["draftId"]
    _provide_mpn(client, product_draft_id, draft_id)

    def fake_prepare(stored, publication_mode, database):
        assert publication_mode == "immediate"
        return {
            "draftId": stored.draft_id,
            "status": "AWAITING_CONFIRMATION",
            "publicationMode": "immediate",
            "publicationQuantity": 3,
            "feeEstimate": {"total": {"value": "0.00", "currency": "EUR"}},
        }

    def fake_confirm(stored, publication_mode, database):
        assert publication_mode == "immediate"
        return {
            "draftId": stored.draft_id,
            "status": "COMPLETED",
            "listingId": "398339327597",
            "availableQuantity": 3,
            "stockStatus": "Suiveur",
            "published": True,
        }

    monkeypatch.setattr(
        "projects.seller_workspace.services.ebay.listing.assisted_chat_api.prepare_assisted_publication",
        fake_prepare,
    )
    monkeypatch.setattr(
        "projects.seller_workspace.services.ebay.listing.assisted_chat_api.confirm_assisted_publication",
        fake_confirm,
    )
    prepared = _post(
        client,
        "prepare-publication",
        product_draft_id,
        draftId=draft_id,
        confirmImageRights=True,
        publicationMode="immediate",
    )
    assert prepared.get_json()["publicationQuantity"] == 3

    wrong = _post(
        client,
        "confirm-publication",
        product_draft_id,
        draftId=draft_id,
        publicationMode="immediate",
        confirmation=f"PUBLISH-OUT-OF-STOCK-{draft_id}",
        confirmEstimatedFees=True,
    )
    assert wrong.status_code == 422

    published = _post(
        client,
        "confirm-publication",
        product_draft_id,
        draftId=draft_id,
        publicationMode="immediate",
        confirmation=f"PUBLISH-LIVE-{draft_id}",
        confirmEstimatedFees=True,
        enableGeneralCampaign=False,
    )
    assert published.status_code == 201
    assert published.get_json()["stockStatus"] == "Suiveur"
    assert published.get_json()["availableQuantity"] == 3


class MpnTaxonomy(Taxonomy):
    def get_or_refresh_category_aspects(self, marketplace_id, category_id):
        assert (marketplace_id, category_id) == ("EBAY_FR", "2")
        return (
            AspectDefinition("Marque", True, "FREE_TEXT", "SINGLE", ()),
            AspectDefinition("Numéro de pièce fabricant", True, "FREE_TEXT", "SINGLE", ()),
        )


def test_prepare_publication_automatically_completes_missing_mpn(tmp_path, monkeypatch):
    app, database = _app(tmp_path)
    app.config["EBAY_LISTING_TAXONOMY"] = MpnTaxonomy()
    client = app.test_client()
    product_draft_id = _capture(client)
    listing = listing_response()
    listing["aspects"] = [
        {"name": "Marque", "value": "ACME", "evidence": "ACME"},
        {"name": "Numéro de pièce fabricant", "value": None, "evidence": None},
    ]
    completed = _post(
        client,
        "complete",
        product_draft_id,
        categoryResponse=category_response(),
        listingResponse=listing,
    )
    assert completed.status_code == 201
    draft_id = completed.get_json()["draftId"]

    aspect = next(
        item for item in completed.get_json()["completedAspects"]
        if item["name"] == "Numéro de pièce fabricant"
    )
    assert aspect == {
        "name": "Numéro de pièce fabricant",
        "value": "Non applicable",
        "evidence": "AUTO_NOT_APPLICABLE",
    }

    def fake_prepare(stored, publication_mode, database, advertising_rate=None):
        assert stored.status == "VALIDATED_DRAFT"
        snapshot = stored.current_snapshot
        mpn = next(
            aspect
            for aspect in snapshot["proposal"]["aspects"]
            if aspect["name"] == "Numéro de pièce fabricant"
        )
        assert mpn["value"] == "Non applicable"
        return {
            "stage": "AWAITING_CONFIRMATION",
            "draftId": stored.draft_id,
            "status": "AWAITING_CONFIRMATION",
            "feeEstimate": {"total": {"value": "0.35", "currency": "EUR"}},
            "published": False,
        }

    monkeypatch.setattr(
        "projects.seller_workspace.services.ebay.listing.assisted_chat_api.prepare_assisted_publication", fake_prepare
    )
    prepared = _post(
        client,
        "prepare-publication",
        product_draft_id,
        draftId=draft_id,
        confirmImageRights=True,
    )
    assert prepared.status_code == 200
    with sqlite3.connect(database) as conn:
        decision = conn.execute(
            "SELECT decision FROM ebayDraftReviewEvents WHERE listingDraftId = ?",
            (draft_id,),
        ).fetchone()[0]
        snapshot = json.loads(
            conn.execute(
                "SELECT currentSnapshotJson FROM ebayListingDrafts WHERE id = ?",
                (draft_id,),
            ).fetchone()[0]
        )
    assert decision == "ACCEPT"
    assert snapshot["proposal"]["aspects"][1]["value"] == "Non applicable"


class ClothingTaxonomy:
    def get_category_candidates(self, marketplace_id, query):
        assert marketplace_id == "EBAY_DE"
        return (CategoryCandidate("9", "Tops", ("Kleidung", "Tops"), True),)

    def get_or_refresh_category_aspects(self, marketplace_id, category_id):
        assert (marketplace_id, category_id) == ("EBAY_DE", "9")
        return (
            AspectDefinition("Marke", True, "FREE_TEXT", "SINGLE", ()),
            AspectDefinition("Farbe", True, "SELECTION_ONLY", "SINGLE", ("Rot", "Blau", "Schwarz")),
            AspectDefinition("Größe", True, "SELECTION_ONLY", "SINGLE", ("S", "M", "L", "XL")),
        )

    def confirm_category_leaf(self, marketplace_id, category_id):
        assert (marketplace_id, category_id) == ("EBAY_DE", "9")
        return CategoryCandidate("9", "Tops", ("Kleidung", "Tops"), True)


def test_prepare_publication_asks_operator_for_missing_ebay_color(tmp_path, monkeypatch):
    database = tmp_path / "clothing.db"
    ensure_core_parent_tables(database, shop_ids=(1,))
    with sqlite3.connect(database) as conn:
        conn.executescript(
            "CREATE TABLE shopParameters (shopId INTEGER PRIMARY KEY, token TEXT NOT NULL);"
            "CREATE TABLE quantities (id INTEGER PRIMARY KEY, label TEXT UNIQUE, featureId INTEGER NOT NULL);"
            + SOURCE_CAPTURE_SCHEMA
            + SOURCE_CAPTURE_OWNERSHIP_SCHEMA
            + DRAFT_REVIEW_SCHEMA
            + LISTING_PIPELINE_AUDIT_SCHEMA
            + ASSISTED_PUBLICATION_SCHEMA
        )
        conn.execute("INSERT INTO shopParameters VALUES (1, 'shop-one-secret')")
    app = Flask(__name__)
    app.config.update(
        TESTING=True,
        EBAY_LISTING_DATABASE=str(database),
        EBAY_LISTING_TAXONOMY=ClothingTaxonomy(),
    )
    init_capture(app)
    init_assisted_chat(app)
    client = app.test_client()

    captured = client.post(
        "/api/ebay/listing-sources",
        json={
            "shopId": 1,
            "url": "https://www.amazon.de/dp/B0F95TFMSY",
            "html": """
            <span id="productTitle">Amazon Essentials Damen Tanktop</span>
            <a id="bylineInfo">Visit the Amazon Essentials Store</a>
            <div id="productDescription">Baumwoll-Tanktop.</div>
            <div class="inline-twister-dim-title-value-truncate-expanded">
              <span class="a-color-secondary"> Größe: </span>
              <span id="inline-twister-expanded-dimension-text-size_name">L</span>
            </div>
            <img id="landingImage" src="https://m.media-amazon.com/images/I/top.jpg">
            """,
        },
        headers={"Authorization": "Bearer shop-one-secret"},
    )
    assert captured.status_code == 201
    product_draft_id = captured.get_json()["productDraftId"]

    def _de(step, **extra):
        return client.post(
            f"/api/ebay/listing-assistant/{step}",
            json={
                "shopId": 1,
                "productDraftId": product_draft_id,
                "marketplaceId": "EBAY_DE",
                **extra,
            },
            headers={"Authorization": "Bearer shop-one-secret"},
        )

    completed = _de(
        "complete",
        categoryResponse={
            "selected_category_id": "9",
            "reason": "The product is a tank top",
            "evidence": "Tanktop",
        },
        listingResponse={
            "title": "Amazon Essentials Damen Tanktop",
            "description": "Baumwoll-Tanktop.",
            "aspects": [
                {"name": "Marke", "value": "Amazon Essentials", "evidence": "Amazon Essentials"},
                {"name": "Farbe", "value": None, "evidence": None},
                {"name": "Größe", "value": None, "evidence": None},
            ],
            "images": ["https://m.media-amazon.com/images/I/top.jpg"],
            "primary_image": "https://m.media-amazon.com/images/I/top.jpg",
        },
    )
    assert completed.status_code == 201, completed.get_json()
    draft_id = completed.get_json()["draftId"]
    with sqlite3.connect(database) as conn:
        snapshot = json.loads(
            conn.execute(
                "SELECT currentSnapshotJson FROM ebayListingDrafts WHERE id = ?",
                (draft_id,),
            ).fetchone()[0]
        )
    aspects = {item["name"]: item["value"] for item in snapshot["proposal"]["aspects"]}
    assert aspects["Größe"] == "L"
    assert aspects["Farbe"] is None

    missing = _de(
        "prepare-publication",
        draftId=draft_id,
        confirmImageRights=True,
    )
    assert missing.status_code == 409
    body = missing.get_json()
    assert body["code"] == "required_aspect_missing"
    assert [item["name"] for item in body["missingAspects"]] == ["Farbe", "Herstellernummer"]
    assert body["missingAspects"][0]["allowedValues"] == ["Rot", "Blau", "Schwarz"]
    assert body["missingAspects"][1]["mode"] == "FREE_TEXT"
    assert "Nicht zutreffend" in (body["missingAspects"][1].get("operatorHint") or "")

    calls = []

    def fake_prepare(stored, publication_mode, database, advertising_rate=None):
        calls.append(stored.status)
        assert stored.status == "VALIDATED_DRAFT"
        return {
            "draftId": stored.draft_id,
            "status": "AWAITING_CONFIRMATION",
            "feeEstimate": {"total": {"value": "0.00", "currency": "EUR"}},
        }

    monkeypatch.setattr(
        "projects.seller_workspace.services.ebay.listing.assisted_chat_api.prepare_assisted_publication",
        fake_prepare,
    )
    corrected = _de(
        "correct-aspects",
        draftId=draft_id,
        aspects=[{"name": "Farbe", "value": "Rot"}, {"name": "Herstellernummer", "value": "Nicht zutreffend"}],
    )
    assert corrected.status_code == 200, corrected.get_json()
    assert corrected.get_json()["status"] == "VALIDATED_DRAFT"

    prepared = _de(
        "prepare-publication",
        draftId=draft_id,
        confirmImageRights=True,
    )
    assert prepared.status_code == 200
    assert calls == ["VALIDATED_DRAFT"]
