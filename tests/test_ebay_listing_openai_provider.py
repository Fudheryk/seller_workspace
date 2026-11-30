import json

import pytest
import requests

from projects.seller_workspace.services.ebay.listing.models import (
    AspectDefinition,
    CanonicalProduct,
    CategoryCandidate,
    CategoryResolutionRequest,
    ListingContractError,
    ListingPreparationRequest,
)
from projects.seller_workspace.services.ebay.llm.openai_provider import OpenAiListingLlmProvider


class Response:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self.payload = payload or {}

    def json(self):
        return self.payload


class Session:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        result = self.responses.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


def source():
    return CanonicalProduct(
        "amazon",
        "B0FXG8GV2B",
        "https://www.amazon.co.uk/dp/B0FXG8GV2B",
        "ACME blue fan",
        "USB fan",
        {"brand": "ACME"},
        ("https://m.media-amazon.com/images/I/main.jpg",),
    )


def provider(session, fallback_model=None):
    return OpenAiListingLlmProvider(
        "secret-key",
        "gpt-5.4-nano",
        "gpt-5.4-nano",
        fallback_model=fallback_model,
        session=session,
    )


def listing_request():
    return ListingPreparationRequest(
        "EBAY_GB",
        source(),
        CategoryCandidate("123", "Fans", ("Home", "Fans"), True),
        (AspectDefinition("Brand", True, "FREE_TEXT", "SINGLE", ()),),
    )


def test_openai_provider_sends_strict_stateless_category_request():
    session = Session(
        [
            Response(
                payload={
                    "id": "resp_1",
                    "model": "gpt-5.4-nano-2026-03-17",
                    "output": [
                        {
                            "type": "message",
                            "content": [
                                {
                                    "type": "output_text",
                                    "text": json.dumps(
                                        {
                                            "selected_category_id": "123",
                                            "reason": "It is a fan",
                                            "evidence": "fan",
                                        }
                                    ),
                                }
                            ],
                        }
                    ],
                    "usage": {"input_tokens": 40, "output_tokens": 12},
                }
            )
        ]
    )
    result = provider(session).resolve_category(
        CategoryResolutionRequest(
            "EBAY_GB",
            source(),
            (CategoryCandidate("123", "Fans", ("Home", "Fans"), True),),
        )
    )

    assert result.selected_category_id == "123"
    _, call = session.calls[0]
    assert call["json"]["store"] is False
    assert call["json"]["text"]["format"]["type"] == "json_schema"
    assert call["json"]["text"]["format"]["strict"] is True
    assert call["headers"]["Authorization"] == "Bearer secret-key"


def test_openai_provider_parses_direct_listing_output_and_records_usage():
    payload = {
        "title": "ACME blue fan",
        "aspects": [{"name": "Brand", "value": "ACME", "evidence": "ACME"}],
    }
    session = Session([Response(payload={"output_text": json.dumps(payload), "usage": {"input_tokens": 4}})])
    api = provider(session)
    result = api.prepare_listing(
        listing_request()
    )

    assert result.title == "ACME blue fan"
    assert result.description == "USB fan"
    assert result.images == ("https://m.media-amazon.com/images/I/main.jpg",)
    assert api.call_history[0].step == "FIELDS"
    assert api.call_history[0].input_tokens == 4
    _, call = session.calls[0]
    request_input = json.loads(call["json"]["input"])
    assert request_input["required_aspect_names"] == ["Brand"]
    assert request_input["description_policy"] == {
        "llm_output": "none",
        "owner": "server_supplier_template",
    }
    assert call["json"]["text"]["format"]["name"] == "ebay_listing_core"


@pytest.mark.parametrize(
    "response,error",
    [
        (Response(401), "HTTP 401"),
        (Response(payload={"output": []}), "no output text"),
        (Response(payload={"output_text": "not-json"}), "not valid JSON"),
    ],
)
def test_openai_provider_fails_explicitly(response, error):
    api = provider(Session([response]))
    with pytest.raises(ListingContractError, match=error):
        api.resolve_category(
            CategoryResolutionRequest(
                "EBAY_GB",
                source(),
                (CategoryCandidate("123", "Fans", ("Home", "Fans"), True),),
            )
        )


def test_openai_provider_masks_transport_errors():
    api = provider(Session([requests.Timeout("secret details")]))
    with pytest.raises(ListingContractError, match="unable to call"):
        api.resolve_category(
            CategoryResolutionRequest(
                "EBAY_GB",
                source(),
                (CategoryCandidate("123", "Fans", ("Home", "Fans"), True),),
            )
        )


def valid_listing_payload():
    return {
        "title": "ACME blue fan",
        "description": "USB fan",
        "aspects": [{"name": "Brand", "value": "ACME", "evidence": "ACME"}],
        "images": ["https://m.media-amazon.com/images/I/main.jpg"],
        "primary_image": "https://m.media-amazon.com/images/I/main.jpg",
    }


@pytest.mark.parametrize(
    "primary_payload",
    [
        {"output_text": "not-json"},
        {"output_text": json.dumps({"title": "missing all other fields"})},
        {"status": "incomplete", "incomplete_details": {"reason": "max_output_tokens"}},
    ],
)
def test_fields_fallback_runs_once_for_measurable_structured_output_failure(primary_payload):
    session = Session(
        [
            Response(payload=primary_payload),
            Response(payload={"model": "gpt-5.4-mini", "output_text": json.dumps(valid_listing_payload())}),
        ]
    )
    api = provider(session, fallback_model="gpt-5.4-mini")

    result = api.prepare_listing(listing_request())

    assert result.title == "ACME blue fan"
    assert [call[1]["json"]["model"] for call in session.calls] == ["gpt-5.4-nano", "gpt-5.4-mini"]
    assert api.call_history[-1].model == "gpt-5.4-mini"


@pytest.mark.parametrize(
    "primary",
    [
        Response(401),
        Response(payload={"status": "failed", "error": {"code": "server_error"}}),
        Response(payload={"output": [{"type": "message", "content": [{"type": "refusal"}]}]}),
        requests.Timeout("network timeout"),
    ],
)
def test_fields_fallback_does_not_mask_operational_or_refusal_errors(primary):
    session = Session([primary, Response(payload={"output_text": json.dumps(valid_listing_payload())})])
    api = provider(session, fallback_model="gpt-5.4-mini")

    with pytest.raises(ListingContractError):
        api.prepare_listing(listing_request())

    assert len(session.calls) == 1


def test_category_never_uses_fields_fallback():
    session = Session(
        [
            Response(payload={"output_text": "not-json"}),
            Response(payload={"output_text": json.dumps({"selected_category_id": "123"})}),
        ]
    )
    api = provider(session, fallback_model="gpt-5.4-mini")

    with pytest.raises(ListingContractError, match="not valid JSON"):
        api.resolve_category(
            CategoryResolutionRequest(
                "EBAY_GB",
                source(),
                (CategoryCandidate("123", "Fans", ("Home", "Fans"), True),),
            )
        )

    assert len(session.calls) == 1


def test_retry_prepare_listing_sends_validator_issues_and_previous_json():
    from projects.seller_workspace.services.ebay.listing.models import AspectProposal, ListingProposal
    from projects.seller_workspace.services.ebay.listing.validator import ValidationIssue

    previous = ListingProposal(
        "x" * 82,
        "USB fan",
        (AspectProposal("Brand", "ACME", "ACME"),),
        ("https://m.media-amazon.com/images/I/main.jpg",),
        "https://m.media-amazon.com/images/I/main.jpg",
    )
    session = Session([Response(payload={"output_text": json.dumps(valid_listing_payload())})])
    api = provider(session)

    result = api.retry_prepare_listing(
        listing_request(),
        previous,
        (ValidationIssue("title_too_long", "title", "the title is 82 characters; eBay allows at most 80"),),
    )

    assert result.title == "ACME blue fan"
    _, call = session.calls[0]
    assert "VALIDATION FAILED" in call["json"]["instructions"]
    assert "title_too_long" in call["json"]["instructions"]
    assert "x" * 82 in call["json"]["instructions"]
    assert api.call_history[0].step == "FIELDS"
