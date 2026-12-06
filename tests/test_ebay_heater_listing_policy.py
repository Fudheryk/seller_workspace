from flask import Flask
import pytest
from bs4 import BeautifulSoup

from projects.seller_workspace.services.ebay.listing import assisted_chat_api
from projects.seller_workspace.services.ebay.listing import description_engine
from projects.seller_workspace.services.ebay.listing.description_engine import render_ebay_description
from projects.seller_workspace.services.ebay.listing.heater_listing_policy import (
    HEATER_EBAY_CATEGORY_ID,
    enforce_heater_category_resolution,
    is_heater_product,
    sanitize_heater_supplier_layout,
    vehicle_reference,
)
from projects.seller_workspace.services.ebay.listing.models import (
    AspectDefinition,
    AspectProposal,
    CanonicalProduct,
    CategoryCandidate,
    CategoryResolution,
    CategoryResolutionRequest,
    ListingContractError,
    ListingPreparationRequest,
    ListingProposal,
)
from projects.seller_workspace.services.ebay.listing.validator import (
    ListingValidationError,
    validate_listing_proposal,
)
from projects.seller_workspace.services.ebay.listing.workflow import build_persisted_category_request
from projects.seller_workspace.services.ebay.llm.prompt_contracts import (
    category_prompt_contract,
    listing_fields_prompt_contract,
    render_chat_prompt,
)


IMAGE = "https://vevor-goods.vevor.net/product/heater.jpg"


def _source(title: str, description: str = "") -> CanonicalProduct:
    return CanonicalProduct(
        "vevor",
        "p_010000000001",
        "https://www.vevor.fr/chauffage-p_010000000001",
        title,
        description,
        {"Marque": "VEVOR"},
        (IMAGE,),
    )


@pytest.mark.parametrize(
    "title",
    (
        "VEVOR Chauffage Diesel Autonome 8 kW 12 V",
        "VEVOR Diesel-Luftheizung 8 kW mit Bluetooth",
        "VEVOR Heizgeräte 12 V mit LCD",
        "VEVOR Dieselheizung 5 kW mit Fernbedienung",
        "VEVOR Diesel Air Heater 8 kW",
    ),
)
def test_heater_detection_covers_french_german_and_english(title):
    assert is_heater_product(_source(title)) is True


def test_heater_detection_ignores_incidental_central_heating_use_case():
    source = _source(
        "VEVOR Manueller Rohrbieger 10-25 mm",
        "Geeignet für Bauindustrie, Zentralheizungen und Maschinenbau.",
    )

    assert is_heater_product(source) is False


def test_heater_detection_excludes_hot_water_dispenser():
    source = CanonicalProduct(
        "vevor",
        "p_010000000002",
        "https://www.vevor.de/heisswasserspender-p_010000000002",
        "VEVOR Instant-Heißwasserspender 3 L Touchscreen",
        "Schnellheizung mit sechs Temperaturstufen.",
        {"Besonderheiten": "Schnellheizung", "Produktart": "Heißwasserspender"},
        (IMAGE,),
    )

    assert is_heater_product(source) is False


@pytest.mark.parametrize(
    ("text", "expected"),
    (
        ("Chauffage pour véhicule et camion", "véhicule"),
        ("Dieselheizung für Wohnmobil", "wohnmobil"),
        ("Air heater for cars and trucks", "car"),
        ("Standheizung für Wohnmobilheizung", "wohnmobil"),
        ("Parking heater for RV, caravan and boat", "RV"),
    ),
)
def test_vehicle_reference_covers_french_german_and_english(text, expected):
    assert vehicle_reference(text) == expected


def test_capture_category_request_forces_20613_without_taxonomy_search(monkeypatch):
    source = _source("VEVOR Chauffage Diesel Autonome 8 kW")
    monkeypatch.setattr(
        "projects.seller_workspace.services.ebay.listing.workflow.get_product_source",
        lambda product_draft_id, database: object(),
    )
    monkeypatch.setattr(
        "projects.seller_workspace.services.ebay.listing.workflow.canonical_product_from_stored",
        lambda stored: source,
    )

    class Taxonomy:
        def confirm_category_leaf(self, marketplace_id, category_id):
            assert (marketplace_id, category_id) == ("EBAY_FR", HEATER_EBAY_CATEGORY_ID)
            return CategoryCandidate(category_id, "Chauffages", ("Maison", "Chauffages"), True)

        def get_category_candidates(self, marketplace_id, query):
            raise AssertionError("heater policy must bypass category suggestions")

    request = build_persisted_category_request(1, "EBAY_FR", Taxonomy(), database=":memory:")

    assert [candidate.category_id for candidate in request.candidates] == [HEATER_EBAY_CATEGORY_ID]


def test_regeneration_does_not_repin_old_live_category(monkeypatch):
    source = _source("VEVOR Diesel-Lufterhitzer 8 kW")
    forced = CategoryCandidate(HEATER_EBAY_CATEGORY_ID, "Heizgeräte", ("Haus", "Heizgeräte"), True)
    forced_request = CategoryResolutionRequest("EBAY_DE", source, (forced,))
    monkeypatch.setattr(
        assisted_chat_api,
        "build_persisted_category_request",
        lambda *args, **kwargs: forced_request,
    )
    old_live = CategoryCandidate("179419", "Auto-Heizungen", ("Auto", "Heizungen"), True)

    with Flask(__name__).app_context():
        request = assisted_chat_api._category_request(1, "EBAY_DE", None, pinned_category=old_live)

    assert request.candidates == (forced,)


def test_heater_category_prompt_makes_20613_final_without_refinement():
    source = _source("VEVOR Diesel Air Heater 8 kW")
    forced = CategoryCandidate(HEATER_EBAY_CATEGORY_ID, "Heaters", ("Home", "Heaters"), True)
    prompt = render_chat_prompt(category_prompt_contract(CategoryResolutionRequest("EBAY_GB", source, (forced,))))

    assert "MANDATORY SERVER CATEGORY POLICY" in prompt
    assert "refined_query must be null" in prompt
    assert '"required_category_id": "20613"' in prompt


def test_server_discards_heater_refinement_and_keeps_forced_category():
    source = _source("VEVOR Chauffage Diesel Autonome 8 kW")
    result = enforce_heater_category_resolution(
        source,
        CategoryResolution(
            HEATER_EBAY_CATEGORY_ID,
            "La catégorie est trop générale.",
            "Chauffage Diesel Autonome 8 kW",
            "chauffage diesel véhicule",
        ),
    )

    assert result.selected_category_id == HEATER_EBAY_CATEGORY_ID
    assert result.refined_query is None
    assert result.reason == "Server heater policy requires eBay category 20613."


def _listing_request(*, category_id: str = HEATER_EBAY_CATEGORY_ID) -> ListingPreparationRequest:
    return ListingPreparationRequest(
        "EBAY_GB",
        _source("VEVOR Diesel Air Heater 8 kW", "Fast warm air with remote control."),
        CategoryCandidate(category_id, "Heaters", ("Home", "Heaters"), True),
        (AspectDefinition("Brand", True, "FREE_TEXT", "SINGLE", ()),),
    )


def _proposal(*, title: str = "VEVOR Diesel Air Heater 8 kW", description: str = "Fast warm air."):
    return ListingProposal(
        title,
        description,
        (AspectProposal("Brand", "VEVOR", "VEVOR"),),
        (IMAGE,),
        IMAGE,
    )


def test_heater_prompt_exposes_mandatory_non_vehicle_policy():
    contract = listing_fields_prompt_contract(_listing_request())
    prompt = render_chat_prompt(contract)

    assert contract.input_payload["content_policy"]["required_category_id"] == HEATER_EBAY_CATEGORY_ID
    assert "MANDATORY PRODUCT CONTENT POLICY" in prompt
    assert "Never mention, target, recommend, or imply any vehicle" in prompt


def test_server_rejects_vehicle_reference_in_heater_listing():
    with pytest.raises(ListingValidationError) as caught:
        validate_listing_proposal(
            _listing_request(),
            _proposal(description="Compact heater for cars and trucks."),
        )

    assert {issue.code for issue in caught.value.issues} == {"heater_vehicle_reference_forbidden"}


def test_server_rejects_wrong_category_even_with_clean_heater_copy():
    with pytest.raises(ListingValidationError) as caught:
        validate_listing_proposal(_listing_request(category_id="179419"), _proposal())

    assert {issue.code for issue in caught.value.issues} == {"heater_category_required"}


def test_clean_heater_listing_is_accepted():
    validate_listing_proposal(_listing_request(), _proposal())


def test_supplier_layout_removes_vehicle_sentences_but_keeps_product_facts():
    layout = {
        "kind": "vevor_supplier_v1",
        "specs": [
            {"name": "Heating Power", "value": "8 kW"},
            {"name": "Car Air Conditioning Type", "value": "Heating"},
        ],
        "blocks": [
            {
                "type": "paragraph",
                "text": (
                    "No more enduring the discomfort of driving in freezing temperatures. "
                    "Automatic altitude compensation supports stable fuel delivery."
                ),
            },
            {
                "type": "paragraph",
                "text": "Use it in cars, trucks, ships, and excavators.",
            },
        ],
    }

    cleaned = sanitize_heater_supplier_layout(layout)

    assert cleaned["specs"] == [{"name": "Heating Power", "value": "8 kW"}]
    assert cleaned["blocks"] == [
        {
            "type": "paragraph",
            "text": "Automatic altitude compensation supports stable fuel delivery.",
        }
    ]
    assert layout["blocks"][0]["text"].startswith("No more enduring")


def test_final_vevor_html_cannot_restore_vehicle_copy_from_supplier_layout():
    layout = {
        "kind": "vevor_supplier_v1",
        "specs": [{"name": "Heating Power", "value": "8 kW"}],
        "blocks": [
            {"type": "heading", "text": "Stay warm and cozy no matter where you are"},
            {
                "type": "paragraph",
                "text": (
                    "The heater quickly delivers steady warm airflow. "
                    "It is the perfect solution for your car, RV, truck, and more."
                ),
            },
            {"type": "paragraph", "text": "Use it in cars, trucks, ships, and excavators."},
        ],
    }

    html = render_ebay_description(
        _proposal(description="Quiet heating with Bluetooth control."),
        template_name="vevor_supplier_v1",
        marketplace_id="EBAY_FR",
        supplier_layout=layout,
        category_id=HEATER_EBAY_CATEGORY_ID,
    )
    text = BeautifulSoup(html, "html.parser").get_text(" ", strip=True)

    assert "The heater quickly delivers steady warm airflow." in text
    assert vehicle_reference(text) is None


def test_supplier_layout_guard_covers_every_rendered_text_location():
    layout = {
        "kind": "vevor_supplier_v1",
        "specs": [
            {"name": "Car Air Conditioning Type", "value": "Heating"},
            {"name": "Heating Power", "value": "2 kW"},
        ],
        "blocks": [
            {"type": "heading", "text": "Truck heater"},
            {"type": "paragraph", "text": "For cars and RVs."},
            {"type": "video", "src": "https://example.test/video.mp4", "caption": "SUV heater"},
            {"type": "bullets", "items": ["Vehicle use", "Low fuel consumption"]},
            {
                "type": "features",
                "items": [
                    {"url": "https://example.test/a.jpg", "title": "Camper heating", "text": "Quiet"},
                    {"url": "https://example.test/b.jpg", "title": "Bluetooth", "text": "Remote control"},
                ],
            },
            {
                "type": "slides",
                "items": [
                    {"url": "https://example.test/c.jpg", "label": "RV / Truck"},
                    {"url": "https://example.test/d.jpg", "label": "LCD control"},
                ],
            },
        ],
    }

    cleaned = sanitize_heater_supplier_layout(layout)

    assert list(_vehicle_references_in_value(cleaned)) == []
    assert cleaned["specs"] == [{"name": "Heating Power", "value": "2 kW"}]
    assert any(block.get("type") == "bullets" and block["items"] == ["Low fuel consumption"] for block in cleaned["blocks"])


def test_final_html_gate_rejects_any_vehicle_copy_even_if_layout_filter_misses(monkeypatch):
    monkeypatch.setattr(
        description_engine,
        "render_vevor_supplier_html",
        lambda **kwargs: "<div>Residual text for cars and trucks.</div>",
    )

    with pytest.raises(ListingContractError, match="rendered heater description contains"):
        render_ebay_description(
            _proposal(),
            template_name="vevor_supplier_v1",
            category_id=HEATER_EBAY_CATEGORY_ID,
        )


def _vehicle_references_in_value(value):
    if isinstance(value, dict):
        for item in value.values():
            yield from _vehicle_references_in_value(item)
    elif isinstance(value, list):
        for item in value:
            yield from _vehicle_references_in_value(item)
    elif isinstance(value, str):
        reference = vehicle_reference(value)
        if reference is not None:
            yield reference
