import pytest

from projects.seller_workspace.services.ebay.client import EbayApiError
from projects.seller_workspace.services.ebay.listing.item_draft_client import EbayItemDraftClient


class Response:
    def __init__(self, status_code, payload):
        self.status_code = status_code
        self.payload = payload

    def json(self):
        return self.payload


class Session:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return self.responses.pop(0)


def test_create_item_draft_calls_only_listing_draft_endpoint():
    session = Session(
        [Response(201, {"itemDraftId": "123", "sellFlowUrl": "https://www.ebay.fr/sl/sell/123"})]
    )
    client = EbayItemDraftClient(lambda force: "token", base_url="https://api.example", session=session)

    created = client.create_item_draft({"categoryId": "15280"}, "EBAY_FR")

    assert created.item_draft_id == "123"
    assert created.sell_flow_url == "https://www.ebay.fr/sl/sell/123"
    assert session.calls[0][0] == "https://api.example/sell/listing/v1_beta/item_draft"
    assert session.calls[0][1]["headers"]["X-EBAY-C-MARKETPLACE-ID"] == "EBAY_FR"
    assert not hasattr(client, "publish")
    assert not hasattr(client, "publish_offer")


def test_create_item_draft_refreshes_once_and_reports_api_error():
    forced = []
    session = Session([Response(401, {}), Response(201, {"itemDraftId": "123"})])
    client = EbayItemDraftClient(
        lambda force: forced.append(force) or "token",
        base_url="https://api.example",
        session=session,
    )
    client.create_item_draft({}, "EBAY_GB")
    assert forced == [False, True]

    failing = EbayItemDraftClient(
        lambda force: "secret",
        base_url="https://api.example",
        session=Session([Response(403, {"errors": [{"message": "Not authorized for Limited Release"}]})]),
    )
    with pytest.raises(EbayApiError, match="Limited Release") as exc:
        failing.create_item_draft({}, "EBAY_FR")
    assert "secret" not in str(exc.value)
