import pytest

from projects.seller_workspace.services.ebay.client import EbayApiError
from projects.seller_workspace.services.ebay.inventory_client import EbayInventoryClient
from projects.seller_workspace.services.ebay.listing.pending_offer_client import EbayPendingOfferClient


class Response:
    def __init__(self, status_code, payload=None, content=b"json", headers=None):
        self.status_code = status_code
        self.payload = payload or {}
        self.content = b"" if status_code == 204 else content
        self.headers = headers or {}

    def json(self):
        return self.payload


class Session:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def _call(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        return self.responses.pop(0)

    def get(self, url, **kwargs):
        return self._call("GET", url, **kwargs)

    def put(self, url, **kwargs):
        return self._call("PUT", url, **kwargs)

    def post(self, url, **kwargs):
        return self._call("POST", url, **kwargs)

    def delete(self, url, **kwargs):
        return self._call("DELETE", url, **kwargs)


def test_inventory_client_creates_item_reads_offer_and_creates_unpublished_offer():
    session = Session(
        [
            Response(204),
            Response(200, {"offers": []}),
            Response(201, {"offerId": "offer-1"}),
        ]
    )
    client = EbayInventoryClient(lambda force: "token", base_url="https://api.example", session=session)

    client.create_or_replace_inventory_item("sku/one", {"condition": "NEW"}, "EBAY_FR")
    assert client.get_offers("sku/one", "EBAY_FR") == ()
    assert client.create_offer({"sku": "sku/one"}, "EBAY_FR") == "offer-1"

    assert session.calls[0][1].endswith("/inventory_item/sku%2Fone")
    assert session.calls[0][2]["headers"]["Content-Language"] == "fr-FR"
    assert session.calls[1][2]["params"] == {"sku": "sku/one", "limit": 100}
    assert [call[0] for call in session.calls] == ["PUT", "GET", "POST"]
    assert not hasattr(client, "publish_offer")


def test_inventory_item_put_accepts_http_200_as_success():
    session = Session([Response(200, {"warnings": [{"message": "optional field ignored"}]})])
    client = EbayInventoryClient(lambda force: "token", base_url="https://api.example", session=session)

    result = client.create_or_replace_inventory_item("sku", {"condition": "NEW"}, "EBAY_FR")

    assert result.retry_performed is False
    assert session.calls[0][0] == "PUT"


def test_inventory_client_reads_inventory_items_in_pages():
    session = Session([
        Response(200, {"total": 2, "inventoryItems": [{"sku": "one", "product": {"aspects": {}}}]}),
        Response(200, {"total": 2, "inventoryItems": [{"sku": "two", "product": {"aspects": {}}}]}),
    ])
    client = EbayInventoryClient(
        lambda force: "token", base_url="https://api.example", session=session
    )

    items = client.get_inventory_items("EBAY_FR", limit=1)

    assert [item["sku"] for item in items] == ["one", "two"]
    assert session.calls[0][2]["params"] == {"limit": 1, "offset": 0}
    assert session.calls[1][2]["params"] == {"limit": 1, "offset": 1}



def test_inventory_client_can_definitively_delete_an_offer_without_retry():
    session = Session([Response(204)])
    client = EbayInventoryClient(lambda force: "token", base_url="https://api.example", session=session)

    client.delete_offer("offer/one", "EBAY_DE")

    assert session.calls[0][0] == "DELETE"
    assert session.calls[0][1].endswith("/offer/offer%2Fone")
    assert session.calls[0][2]["headers"]["X-EBAY-C-MARKETPLACE-ID"] == "EBAY_DE"


def test_inventory_client_creates_and_updates_marketplace_location():
    session = Session([Response(404, {}), Response(204), Response(204)])
    client = EbayInventoryClient(
        lambda force: "token", base_url="https://api.example", session=session
    )

    assert client.get_inventory_location("warehouse/fr", "EBAY_FR") is None
    client.create_inventory_location("warehouse/fr", {"name": "France"}, "EBAY_FR")
    client.update_inventory_location("warehouse/fr", {"name": "France 2"}, "EBAY_FR")

    assert session.calls[0][1].endswith("/location/warehouse%2Ffr")
    assert session.calls[1][0] == "POST"
    assert session.calls[2][1].endswith(
        "/location/warehouse%2Ffr/update_location_details"
    )


def test_inventory_client_refreshes_once_and_sanitizes_errors():
    forced = []
    session = Session([Response(401), Response(204)])
    client = EbayInventoryClient(
        lambda force: forced.append(force) or "secret-token",
        base_url="https://api.example",
        session=session,
    )

    client.create_or_replace_inventory_item("sku", {}, "EBAY_GB")
    assert forced == [False, True]

    failing = EbayInventoryClient(
        lambda force: "secret-token",
        base_url="https://api.example",
        session=Session([Response(400, {"errors": [{"message": "Bad offer"}]})]),
    )
    with pytest.raises(EbayApiError, match="Bad offer") as exc_info:
        failing.create_offer({}, "EBAY_GB")
    assert "secret-token" not in str(exc_info.value)


def test_inventory_client_preserves_ebay_error_ids_for_audit():
    failing = EbayInventoryClient(
        lambda force: "token",
        base_url="https://api.sandbox.ebay.com",
        session=Session([Response(400, {"errors": [{"errorId": 25017, "message": "Missing policy"}]})]),
    )
    with pytest.raises(EbayApiError, match="25017: Missing policy"):
        failing.create_offer({}, "EBAY_FR")


def test_update_offer_retries_once_when_ebay_availability_is_temporarily_missing():
    delays = []
    session = Session(
        [
            Response(400, {"errors": [{
                "errorId": 25604,
                "message": "Seller Inventory Service cannot publish the data. Availability not found.",
            }]}),
            Response(204),
        ]
    )
    client = EbayPendingOfferClient(
        lambda force: "token",
        base_url="https://api.example",
        session=session,
        sleeper=delays.append,
    )

    client.update_offer(
        "offer-1",
        {"sku": "sku-1", "availableQuantity": 1},
        "EBAY_DE",
    )

    assert [call[0] for call in session.calls] == ["PUT", "PUT"]
    assert session.calls[0][2]["json"] == session.calls[1][2]["json"]
    assert delays == [1.0]


def test_inventory_client_preserves_error_parameters_for_diagnostics():
    failing = EbayInventoryClient(
        lambda force: "token",
        base_url="https://api.sandbox.ebay.com",
        session=Session([Response(400, {"errors": [{
            "errorId": 2004,
            "message": "Invalid request",
            "parameters": [{"name": "field", "value": "address"}],
        }]})]),
    )
    with pytest.raises(EbayApiError, match="field=address"):
        failing.create_offer({}, "EBAY_FR")


def test_inventory_client_retries_one_idempotent_put_after_server_error():
    forced = []
    delays = []
    session = Session(
        [
            Response(500, {"errors": [{"errorId": 25001, "message": "Inventory failure"}]}),
            Response(200, {"sku": "stable-sku"}),
            Response(204),
        ]
    )
    client = EbayInventoryClient(
        lambda force: forced.append(force) or "token",
        base_url="https://api.example",
        session=session,
        sleeper=delays.append,
    )

    result = client.create_or_replace_inventory_item(
        "stable-sku", {"condition": "NEW"}, "EBAY_FR"
    )

    assert [call[0] for call in session.calls] == ["PUT", "GET", "PUT"]
    assert session.calls[0][2]["json"] == session.calls[2][2]["json"]
    assert forced == [False, False, False]
    assert delays == [1.0]
    assert result.reconciliation_state == "partial"
    assert result.retry_performed is True


def test_inventory_client_does_not_rewrite_complete_item_after_ambiguous_put():
    payload = {"condition": "NEW", "product": {"title": "Complete"}}
    session = Session(
        [
            Response(500, {"errors": [{"errorId": 25001, "message": "Inventory failure"}]}),
            Response(200, {"sku": "stable-sku", **payload}),
        ]
    )
    client = EbayInventoryClient(
        lambda force: "token", base_url="https://api.example", session=session,
        sleeper=lambda delay: None,
    )

    result = client.create_or_replace_inventory_item("stable-sku", payload, "EBAY_FR")

    assert [call[0] for call in session.calls] == ["PUT", "GET"]
    assert result.reconciliation_state == "complete"
    assert result.retry_performed is False


def test_inventory_client_replays_put_if_reconciliation_get_fails():
    session = Session(
        [
            Response(503, {"errors": [{"message": "PUT unavailable"}]}),
            Response(503, {"errors": [{"message": "GET unavailable"}]}),
            Response(204),
        ]
    )
    client = EbayInventoryClient(
        lambda force: "token", base_url="https://api.example", session=session,
        sleeper=lambda delay: None,
    )

    result = client.create_or_replace_inventory_item("stable-sku", {}, "EBAY_FR")

    assert [call[0] for call in session.calls] == ["PUT", "GET", "PUT"]
    assert result.reconciliation_state == "get_failed"
    assert result.retry_performed is True


def test_inventory_client_never_retries_ambiguous_offer_post():
    session = Session(
        [
            Response(
                500,
                {"errors": [{"errorId": 25001, "message": "Offer failure"}]},
                headers={"X-EBAY-C-REQUEST-ID": "request-123"},
            )
        ]
    )
    client = EbayInventoryClient(lambda force: "token", base_url="https://api.example", session=session)

    with pytest.raises(EbayApiError, match="eBay request ID: request-123"):
        client.create_offer({"sku": "stable-sku"}, "EBAY_FR")

    assert len(session.calls) == 1


def test_get_offers_treats_404_25713_as_no_offer_for_filtered_sku():
    session = Session(
        [
            Response(
                404,
                {"errors": [{"errorId": 25713, "message": "This offer is not available"}]},
            )
        ]
    )
    client = EbayInventoryClient(
        lambda force: "token", base_url="https://api.example", session=session
    )

    assert client.get_offers("new-sku", "EBAY_FR") == ()
    assert len(session.calls) == 1


def test_get_offers_does_not_hide_other_404_errors():
    session = Session(
        [Response(404, {"errors": [{"errorId": 25710, "message": "Invalid resource"}]})]
    )
    client = EbayInventoryClient(
        lambda force: "token", base_url="https://api.example", session=session
    )

    with pytest.raises(EbayApiError, match="25710: Invalid resource"):
        client.get_offers("new-sku", "EBAY_FR")


def test_get_offer_reads_exact_inventory_price_and_quantity():
    session = Session([Response(200, {
        "offerId": "offer/1",
        "availableQuantity": 3,
        "pricingSummary": {"price": {"value": "44.90", "currency": "EUR"}},
    })])
    client = EbayInventoryClient(
        lambda force: "token", base_url="https://api.example", session=session
    )

    snapshot = client.get_offer("offer/1", "EBAY_FR")

    assert snapshot.available_quantity == 3
    assert snapshot.price == "44.90"
    assert snapshot.currency == "EUR"
    assert session.calls[0][1].endswith("/offer/offer%2F1")
    assert len(session.calls) == 1


def test_bulk_price_quantity_returns_only_successful_offers():
    session = Session([Response(200, {"responses": [
        {"sku": "sku-1", "statusCode": 200},
        {"offerId": "ok", "sku": "sku-1", "statusCode": 200},
        {"offerId": "bad", "sku": "sku-2", "statusCode": 400,
         "errors": [{"message": "invalid"}]},
    ]})])
    client = EbayInventoryClient(
        lambda force: "token", base_url="https://api.example", session=session
    )
    result = client.bulk_update_price_quantity(
        [{"sku": "sku-1"}, {"sku": "sku-2"}], "EBAY_DE"
    )
    assert result.successful_offer_ids == ("ok",)
    assert len(result.warnings) == 1
    assert session.calls[0][1].endswith("/bulk_update_price_quantity")


def test_bulk_price_quantity_parses_documented_207_multi_status():
    session = Session([Response(207, {"responses": [
        {"offerId": "ok", "sku": "sku-1", "statusCode": 200},
        {"offerId": "bad", "sku": "sku-2", "statusCode": 400,
         "errors": [{"errorId": 25002, "message": "Missing aspect"}]},
    ]})])
    client = EbayInventoryClient(
        lambda force: "token", base_url="https://api.example", session=session
    )

    result = client.bulk_update_price_quantity(
        [{"sku": "sku-1"}, {"sku": "sku-2"}], "EBAY_DE"
    )

    assert result.successful_offer_ids == ("ok",)
    assert result.warnings == (
        "bad: HTTP 400: 25002: Missing aspect",
    )


def test_bulk_price_quantity_retries_transient_ebay_failures_with_backoff():
    sleeps = []
    session = Session([
        Response(503, {"errors": [{"errorId": 10001, "message": "Unavailable"}]}),
        Response(500, {"errors": [{"errorId": 10002, "message": "Temporary"}]}),
        Response(200, {"responses": [
            {"offerId": "ok", "sku": "sku-1", "statusCode": 200},
        ]}),
    ])
    client = EbayInventoryClient(
        lambda force: "token", base_url="https://api.example", session=session,
        sleeper=sleeps.append,
    )

    result = client.bulk_update_price_quantity([{"sku": "sku-1"}], "EBAY_DE")

    assert result.successful_offer_ids == ("ok",)
    assert result.attempts == 3
    assert sleeps == [15.0, 30.0]
    assert result.warnings[0] == "eBay bulk request succeeded after 3 attempts"


def test_bulk_price_quantity_does_not_retry_invalid_request_data():
    sleeps = []
    session = Session([Response(400, {
        "errors": [{"errorId": 25002, "message": "Missing required aspect"}],
    })])
    client = EbayInventoryClient(
        lambda force: "token", base_url="https://api.example", session=session,
        sleeper=sleeps.append,
    )

    with pytest.raises(EbayApiError, match="25002: Missing required aspect"):
        client.bulk_update_price_quantity([{"sku": "bad"}], "EBAY_DE")

    assert len(session.calls) == 1
    assert sleeps == []


def test_bulk_migration_is_limited_to_five_same_call_entries():
    session = Session([Response(200, {"responses": []})])
    client = EbayInventoryClient(
        lambda force: "token", base_url="https://api.example", session=session
    )
    client.bulk_migrate_listings(["1", "2"], "EBAY_GB")
    assert session.calls[0][2]["json"] == {
        "requests": [{"listingId": "1"}, {"listingId": "2"}]
    }
