from projects.seller_workspace.services.ebay.listing.pending_offer_client import EbayPendingOfferClient


class Response:
    def __init__(self, status_code, payload=None):
        self.status_code = status_code
        self.payload = payload or {}
        self.content = b"" if status_code == 204 else b"json"

    def json(self):
        return self.payload


class Session:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def _call(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        return self.responses.pop(0)

    def post(self, url, **kwargs):
        return self._call("POST", url, **kwargs)

    def put(self, url, **kwargs):
        return self._call("PUT", url, **kwargs)

    def delete(self, url, **kwargs):
        return self._call("DELETE", url, **kwargs)


def test_pending_offer_client_uses_inventory_endpoints_only():
    fees = {
        "fees": [
            {
                "marketplaceId": "EBAY_FR",
                "feeSummaries": [
                    {"feeType": "INSERTION_FEE", "fee": {"value": "0.00", "currency": "EUR"}}
                ],
            }
        ]
    }
    session = Session(
        [
            Response(200, fees),
            Response(200, {"listingId": "123"}),
            Response(204),
            Response(200),
            Response(204),
        ]
    )
    client = EbayPendingOfferClient(lambda force: "token", base_url="https://api.sandbox.ebay.com", session=session)

    assert client.get_listing_fees(["offer/1"], "EBAY_FR") == fees
    assert client.publish_offer("offer/1", "EBAY_FR") == "123"
    client.update_offer("offer/1", {"availableQuantity": 2}, "EBAY_FR")
    client.withdraw_offer("offer/1", "EBAY_FR")
    client.delete_offer("offer/1", "EBAY_FR")

    urls = [call[1] for call in session.calls]
    assert urls[0].endswith("/sell/inventory/v1/offer/get_listing_fees")
    assert session.calls[0][2]["json"] == {"offers": [{"offerId": "offer/1"}]}
    assert urls[1].endswith("/sell/inventory/v1/offer/offer%2F1/publish")
    assert urls[2].endswith("/sell/inventory/v1/offer/offer%2F1")
    assert urls[3].endswith("/sell/inventory/v1/offer/offer%2F1/withdraw")
    assert urls[4].endswith("/sell/inventory/v1/offer/offer%2F1")
    assert all("trading" not in url.casefold() for url in urls)
