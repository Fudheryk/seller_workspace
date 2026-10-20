import pytest
import requests

from projects.seller_workspace.services.ebay.client import EbayApiError, EbayConfigurationError
from projects.seller_workspace.services.ebay.rest_client import EbayRestApiError, EbayRestClient


class FakeResponse:
    def __init__(self, status_code=200, payload=None, content=b"json"):
        self.status_code = status_code
        self.payload = payload if payload is not None else {}
        self.content = content

    def json(self):
        return self.payload


class FakeSession:
    def __init__(self, responses=None, error=None):
        self.responses = list(responses or [])
        self.error = error
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        if self.error:
            raise self.error
        return self.responses.pop(0)

    def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        if self.error:
            raise self.error
        return self.responses.pop(0)


def test_rest_client_gets_json_with_bearer_and_marketplace_headers():
    session = FakeSession([FakeResponse(payload={"total": 0})])
    client = EbayRestClient(lambda force: "access-token", base_url="https://api.example", session=session, timeout=5)

    result = client.get_json("/resource", params={"limit": 10}, marketplace_id="EBAY_FR")

    assert result == {"total": 0}
    url, kwargs = session.calls[0]
    assert url == "https://api.example/resource"
    assert kwargs["headers"]["Authorization"] == "Bearer access-token"
    assert kwargs["headers"]["X-EBAY-C-MARKETPLACE-ID"] == "EBAY_FR"
    assert kwargs["params"] == {"limit": 10}
    assert kwargs["timeout"] == 5


def test_rest_client_posts_json_without_retrying_a_create():
    session = FakeSession([FakeResponse(201, {"returnPolicyId": "return-1"})])
    client = EbayRestClient(
        lambda force: "access-token", base_url="https://api.example", session=session
    )

    result = client.post_json(
        "/sell/account/v1/return_policy",
        {"marketplaceId": "EBAY_FR", "name": "Buyer pays"},
        marketplace_id="EBAY_FR",
    )

    assert result == {"returnPolicyId": "return-1"}
    url, kwargs = session.calls[0]
    assert url == "https://api.example/sell/account/v1/return_policy"
    assert kwargs["json"]["marketplaceId"] == "EBAY_FR"
    assert kwargs["headers"]["X-EBAY-C-MARKETPLACE-ID"] == "EBAY_FR"
    assert client.http_attempts[0]["method"] == "POST"


def test_rest_client_does_not_retry_uncertain_post_network_failure():
    client = EbayRestClient(
        lambda force: "token",
        base_url="https://api.example",
        session=FakeSession(error=requests.ConnectionError("down")),
    )

    with pytest.raises(EbayApiError, match="outcome is unknown"):
        client.post_json("/resource", {"name": "policy"})


def test_rest_client_refreshes_once_after_unauthorized():
    forced = []
    session = FakeSession([FakeResponse(401), FakeResponse(payload={"ok": True})])
    client = EbayRestClient(
        lambda force: forced.append(force) or ("fresh" if force else "cached"),
        base_url="https://api.example",
        session=session,
    )

    assert client.get_json("/resource") == {"ok": True}
    assert forced == [False, True]
    assert session.calls[1][1]["headers"]["Authorization"] == "Bearer fresh"
    assert [item["status"] for item in client.http_attempts] == [401, 200]
    assert client.http_attempts[0]["repeat"] is False
    assert client.http_attempts[1]["repeat"] is True
    assert "fresh" not in str(client.http_attempts)
    assert "cached" not in str(client.http_attempts)


def test_rest_client_returns_sanitized_ebay_error_details():
    session = FakeSession([FakeResponse(400, {"errors": [{"errorId": 20401, "longMessage": "Missing marketplace"}]})])
    client = EbayRestClient(lambda force: "token", base_url="https://api.example", session=session)

    with pytest.raises(EbayRestApiError) as exc_info:
        client.get_json("/resource")

    assert exc_info.value.status_code == 400
    assert exc_info.value.details[0].error_id == "20401"
    assert "token" not in str(exc_info.value)


def test_rest_client_retries_transient_system_errors_then_succeeds():
    sleeps = []
    session = FakeSession(
        [
            FakeResponse(500, {"errors": [{"errorId": 20500, "message": "System error."}]}),
            FakeResponse(payload={"fulfillmentPolicies": []}),
        ]
    )
    client = EbayRestClient(
        lambda force: "token",
        base_url="https://api.example",
        session=session,
        sleeper=sleeps.append,
    )

    assert client.get_json("/sell/account/v1/fulfillment_policy") == {"fulfillmentPolicies": []}
    assert len(session.calls) == 2
    assert sleeps == [1.0]


def test_rest_client_does_not_retry_client_errors():
    session = FakeSession([FakeResponse(400, {"errors": [{"errorId": 20401, "longMessage": "Missing marketplace"}]})])
    client = EbayRestClient(
        lambda force: "token",
        base_url="https://api.example",
        session=session,
        sleeper=lambda _: None,
    )

    with pytest.raises(EbayRestApiError) as exc_info:
        client.get_json("/resource")

    assert exc_info.value.status_code == 400
    assert len(session.calls) == 1


def test_rest_client_gives_up_after_transient_retries():
    session = FakeSession(
        [
            FakeResponse(500, {"errors": [{"errorId": 20500, "message": "System error."}]}),
            FakeResponse(500, {"errors": [{"errorId": 20500, "message": "System error."}]}),
            FakeResponse(500, {"errors": [{"errorId": 20500, "message": "System error."}]}),
        ]
    )
    client = EbayRestClient(
        lambda force: "token",
        base_url="https://api.example",
        session=session,
        sleeper=lambda _: None,
    )

    with pytest.raises(EbayRestApiError, match="20500"):
        client.get_json("/sell/account/v1/fulfillment_policy")
    assert len(session.calls) == 3
    client = EbayRestClient(lambda force: "token", base_url="https://api.example", session=FakeSession([]))
    with pytest.raises(EbayConfigurationError, match="must start"):
        client.get_json("resource")

    failing = EbayRestClient(
        lambda force: "token",
        base_url="https://api.example",
        session=FakeSession(error=requests.ConnectionError("down")),
    )
    with pytest.raises(EbayApiError, match="Unable to call"):
        failing.get_json("/resource")
