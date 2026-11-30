import json
from dataclasses import replace
from pathlib import Path

import pytest

from projects.seller_workspace.services.ebay.listing.models import (
    AspectProposal,
    CategoryResolution,
    CategoryResolutionRequest,
    ListingContractError,
    ListingPreparationRequest,
    parse_development_input,
    parse_listing_proposal,
)
from projects.seller_workspace.services.ebay.listing.validator import (
    ListingValidationError,
    validate_category_resolution,
    validate_listing_proposal,
)
from projects.seller_workspace.services.ebay.listing.workflow import load_development_input, prepare_development_draft
from projects.seller_workspace.services.ebay.llm import MockListingLlmProvider, create_listing_llm_provider

PROJECT_ROOT = Path(__file__).resolve().parents[3]
EXAMPLES = PROJECT_ROOT / "projects" / "seller_workspace" / "examples" / "ebay_listing_dev"


def load_json(name):
    return json.loads((EXAMPLES / name).read_text(encoding="utf-8"))


def example_source():
    return parse_development_input(load_json("input.json"))


def listing_request(source=None):
    source = source or example_source()
    candidate = next(candidate for candidate in source.category_candidates if candidate.category_id == "15709")
    return ListingPreparationRequest(
        marketplace_id=source.marketplace_id,
        source=source.source,
        category=candidate,
        aspects=source.aspects_by_category[candidate.category_id],
    )


def issue_codes(exc_info):
    return {issue.code for issue in exc_info.value.issues}


def test_example_mock_payloads_prepare_a_review_draft():
    source = load_development_input(EXAMPLES / "input.json")
    provider = MockListingLlmProvider(
        EXAMPLES / "category_response.json",
        EXAMPLES / "listing_response.json",
    )

    draft = prepare_development_draft(source, provider)

    assert draft.status == "NEEDS_REVIEW"
    assert draft.category.selected_category_id == "15709"
    assert draft.proposal.primary_image == draft.proposal.images[0]
    assert draft.proposal.aspects[-1] == AspectProposal("Upper Material", None, None)


def test_development_input_rejects_unknown_fields():
    payload = load_json("input.json")
    payload["unexpected"] = True

    with pytest.raises(ListingContractError, match="unsupported fields"):
        parse_development_input(payload)


def test_category_must_be_a_supplied_leaf_with_source_evidence():
    source = example_source()
    request = CategoryResolutionRequest(source.marketplace_id, source.source, source.category_candidates)
    result = CategoryResolution("not-a-candidate", "Looks suitable", "invented evidence")

    with pytest.raises(ListingValidationError) as exc_info:
        validate_category_resolution(request, result)

    assert issue_codes(exc_info) == {"category_not_candidate", "category_evidence_not_found"}


def test_category_cannot_finalize_when_reason_admits_candidates_are_wrong():
    source = example_source()
    request = CategoryResolutionRequest(source.marketplace_id, source.source, source.category_candidates)
    result = CategoryResolution(
        source.category_candidates[0].category_id,
        "La seule candidate fournie ne correspond pas au produit.",
        source.source.title,
    )

    with pytest.raises(ListingValidationError) as exc_info:
        validate_category_resolution(request, result)

    assert "category_refinement_missing" in issue_codes(exc_info)


def test_german_placeholder_category_requires_a_refined_query():
    source = example_source()
    request = CategoryResolutionRequest(source.marketplace_id, source.source, source.category_candidates)
    result = CategoryResolution(
        source.category_candidates[0].category_id,
        "Keine angebotene Kategorie beschreibt das Produkt; nur als Platzhalter verwendet.",
        source.source.title,
    )

    with pytest.raises(ListingValidationError) as exc_info:
        validate_category_resolution(request, result)

    assert "category_refinement_missing" in issue_codes(exc_info)


def test_listing_rejects_invented_images_and_wrong_primary_order():
    request = listing_request()
    proposal = parse_listing_proposal(load_json("listing_response.json"))
    proposal = replace(
        proposal,
        images=("https://invented.invalid/image.jpg",) + proposal.images,
        primary_image=proposal.images[0],
    )

    with pytest.raises(ListingValidationError) as exc_info:
        validate_listing_proposal(request, proposal)

    assert {"image_not_from_source", "primary_image_not_first"} <= issue_codes(exc_info)


def test_listing_rejects_selection_only_value_outside_ebay_metadata():
    request = listing_request()
    proposal = parse_listing_proposal(load_json("listing_response.json"))
    aspects = tuple(
        replace(aspect, value="Ivory", evidence="in white") if aspect.name == "Colour" else aspect
        for aspect in proposal.aspects
    )

    with pytest.raises(ListingValidationError) as exc_info:
        validate_listing_proposal(request, replace(proposal, aspects=aspects))

    assert "aspect_value_not_allowed" in issue_codes(exc_info)


def test_listing_rejects_aspect_value_above_taxonomy_max_length():
    request = listing_request()
    proposal = parse_listing_proposal(load_json("listing_response.json"))
    constrained_aspects = tuple(
        replace(definition, max_length=3) if definition.name == "Brand" else definition
        for definition in request.aspects
    )
    request = replace(request, aspects=constrained_aspects)

    with pytest.raises(ListingValidationError) as exc_info:
        validate_listing_proposal(request, proposal)

    issue = next(issue for issue in exc_info.value.issues if issue.code == "aspect_value_too_long")
    assert issue.field == "aspects[0].value"
    assert "at most 3 characters" in issue.message


def test_listing_requires_all_aspects_and_a_value_for_required_aspects():
    request = listing_request()
    proposal = parse_listing_proposal(load_json("listing_response.json"))
    aspects = tuple(
        replace(aspect, value=None, evidence=None) if aspect.name == "Brand" else aspect
        for aspect in proposal.aspects
        if aspect.name != "Upper Material"
    )

    with pytest.raises(ListingValidationError) as exc_info:
        validate_listing_proposal(request, replace(proposal, aspects=aspects))

    assert {"required_aspect_missing", "aspect_missing"} <= issue_codes(exc_info)


def test_non_null_aspect_evidence_must_exist_in_source():
    request = listing_request()
    proposal = parse_listing_proposal(load_json("listing_response.json"))
    aspects = tuple(
        replace(aspect, evidence="not present anywhere") if aspect.name == "Brand" else aspect
        for aspect in proposal.aspects
    )

    with pytest.raises(ListingValidationError) as exc_info:
        validate_listing_proposal(request, replace(proposal, aspects=aspects))

    assert "aspect_evidence_not_found" in issue_codes(exc_info)
    issue = next(issue for issue in exc_info.value.issues if issue.code == "aspect_evidence_not_found")
    assert "source fact value only" in issue.message
    assert "without its fact key or surrounding JSON syntax" in issue.message


def test_regeneration_accepts_evidence_from_the_live_listing():
    request = replace(
        listing_request(),
        existing_listing={
            "title": "Live catalogue title",
            "description": "",
            "aspects": [{"name": "Brand", "value": "LiveBrandOnly"}],
        },
    )
    proposal = parse_listing_proposal(load_json("listing_response.json"))
    aspects = tuple(
        replace(aspect, value="LiveBrandOnly", evidence="LiveBrandOnly")
        if aspect.name == "Brand"
        else aspect
        for aspect in proposal.aspects
    )

    validate_listing_proposal(request, replace(proposal, aspects=aspects))


def test_provider_factory_never_falls_back_from_api_to_mock():
    with pytest.raises(ListingContractError, match="OPENAI_API_KEY"):
        create_listing_llm_provider("api", api_key="")


def test_provider_factory_requires_both_mock_responses():
    with pytest.raises(ListingContractError, match="requires category and listing"):
        create_listing_llm_provider("mock", category_response_path=EXAMPLES / "category_response.json")


def test_mock_provider_uses_server_owned_source_images_for_legacy_response(tmp_path):
    request = listing_request()
    response = load_json("listing_response.json")
    first_image = "https://m.media-amazon.com/images/I/main._AC_SY355_.jpg"
    image_stem = "https://m.media-amazon.com/images/I/main"
    request = replace(
        request,
        source=replace(request.source, images=(first_image, response["images"][1])),
    )
    response["images"][0] = f"[{image_stem}]({image_stem}).*AC_SY355*.jpg"
    response["primary_image"] = f"[{first_image}]({first_image})"
    fields = tmp_path / "fields.json"
    fields.write_text(json.dumps(response), encoding="utf-8")
    provider = MockListingLlmProvider(EXAMPLES / "category_response.json", fields)

    proposal = provider.prepare_listing(request)

    assert proposal.images[0] == first_image
    assert proposal.primary_image == first_image


def test_mock_provider_ignores_unknown_legacy_markdown_image(tmp_path):
    request = listing_request()
    response = load_json("listing_response.json")
    response["images"][0] = "[https://invented.invalid/a.jpg](https://invented.invalid/a.jpg)"
    fields = tmp_path / "fields.json"
    fields.write_text(json.dumps(response), encoding="utf-8")
    provider = MockListingLlmProvider(EXAMPLES / "category_response.json", fields)

    proposal = provider.prepare_listing(request)

    assert proposal.images == request.source.images
    assert proposal.primary_image == request.source.images[0]


def test_hyphen_and_space_are_the_same_evidence_excerpt():
    request = listing_request()
    request = replace(
        request,
        source=replace(
            request.source,
            description=(
                request.source.description
                + " Umschalten zwischen kabellosen und Bluetooth-Verbindungen."
            ),
        ),
    )
    proposal = parse_listing_proposal(load_json("listing_response.json"))
    aspects = tuple(
        replace(aspect, evidence="Bluetooth Verbindungen") if aspect.name == "Brand" else aspect
        for aspect in proposal.aspects
    )

    validate_listing_proposal(request, replace(proposal, aspects=aspects))


def test_blank_optional_aspect_values_parse_as_null():
    payload = load_json("listing_response.json")
    payload["aspects"][4]["value"] = ""
    payload["aspects"][4]["evidence"] = "   "

    proposal = parse_listing_proposal(payload)

    assert proposal.aspects[4].name == "Upper Material"
    assert proposal.aspects[4].value is None
    assert proposal.aspects[4].evidence is None
    request = listing_request()
    proposal = parse_listing_proposal(load_json("listing_response.json"))
    first_aspect = replace(proposal.aspects[0], evidence="brand: Nike")

    validate_listing_proposal(request, replace(proposal, aspects=(first_aspect,) + proposal.aspects[1:]))
