from dataclasses import replace

import pytest

import projects.seller_workspace.services.ebay.listing.readiness as ER
from projects.seller_workspace.services.ebay.accounts import EbayAccountConnection
from projects.seller_workspace.services.ebay.client import EbayConfigurationError
from projects.seller_workspace.services.ebay.rest_client import EbayRestApiError, EbayRestErrorDetail


class FakeRestClient:
    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    def get_json(self, path, **kwargs):
        self.calls.append((path, kwargs))
        return self.responses[path]


def connection(scopes=None):
    scopes = scopes or " ".join(sorted(ER.REQUIRED_SELLER_SCOPES))
    return EbayAccountConnection(
        account_id=1,
        shop_id=1,
        environment="production",
        access_token_encrypted="access",
        access_token_expires_at=9999999999,
        refresh_token_encrypted="refresh",
        refresh_token_expires_at=9999999999,
        scopes=scopes,
        enabled=False,
        update_mode="csv",
        max_updates_per_run=1,
        max_price_change_percent=20,
        allow_zero_quantity=False,
    )


def complete_responses():
    return {
        "/sell/account/v1/payment_policy": {"paymentPolicies": [{"paymentPolicyId": "pay-1", "name": "Payment"}]},
        "/sell/account/v1/fulfillment_policy": {
            "fulfillmentPolicies": [{"fulfillmentPolicyId": "ship-1", "name": "Shipping"}]
        },
        "/sell/account/v1/return_policy": {"returnPolicies": [{
            "returnPolicyId": "return-1", "name": "Returns",
            "returnsAccepted": True,
            "returnPeriod": {"value": 30, "unit": "DAY"},
            "returnShippingCostPayer": "BUYER",
        }]},
        "/sell/inventory/v1/location": {
            "locations": [
                {
                    "merchantLocationKey": "warehouse-1",
                    "merchantLocationStatus": "ENABLED",
                    "location": {"name": "Main warehouse"},
                }
            ]
        },
    }


def configure(monkeypatch, account=None):
    monkeypatch.setattr(ER, "get_shop_connection", lambda shop_id: account or connection())
    monkeypatch.setattr(ER, "get_shop_ebay_marketplace", lambda shop_id: "EBAY_FR")


def test_readiness_reads_all_policies_and_locations(monkeypatch):
    configure(monkeypatch)
    client = FakeRestClient(complete_responses())

    report = ER.check_seller_readiness(1, client=client)

    assert report.ready is True
    assert report.payment_policies[0].resource_id == "pay-1"
    assert report.return_policies[0].details["returnShippingCostPayer"] == "BUYER"
    assert report.inventory_locations[0].resource_id == "warehouse-1"
    assert [path for path, _ in client.calls] == [
        "/sell/account/v1/payment_policy",
        "/sell/account/v1/fulfillment_policy",
        "/sell/account/v1/return_policy",
        "/sell/inventory/v1/location",
    ]


def test_readiness_uses_explicit_selected_marketplace(monkeypatch):
    configure(monkeypatch)
    client = FakeRestClient(complete_responses())

    report = ER.check_seller_readiness(1, client=client, marketplace_id="EBAY_DE")

    assert report.marketplace_id == "EBAY_DE"
    policy_calls = client.calls[:3]
    assert all(call[1]["params"] == {"marketplace_id": "EBAY_DE"} for call in policy_calls)
    assert client.calls[3][1]["marketplace_id"] == "EBAY_DE"


def test_readiness_reports_missing_resources(monkeypatch):
    configure(monkeypatch)
    responses = complete_responses()
    responses["/sell/account/v1/return_policy"] = {"returnPolicies": []}
    responses["/sell/inventory/v1/location"]["locations"][0]["merchantLocationStatus"] = "DISABLED"

    report = ER.check_seller_readiness(1, client=FakeRestClient(responses))

    assert report.ready is False
    assert report.missing == ("return_policy", "enabled_inventory_location")


def test_readiness_rejects_old_oauth_grant_before_rest_calls(monkeypatch):
    configure(monkeypatch, replace(connection(), scopes="https://api.ebay.com/oauth/api_scope"))
    client = FakeRestClient(complete_responses())

    with pytest.raises(EbayConfigurationError, match="missing scopes"):
        ER.check_seller_readiness(1, client=client)

    assert client.calls == []


def test_readiness_reports_business_policy_opt_in_requirement(monkeypatch):
    configure(monkeypatch)

    class PolicyIneligibleClient(FakeRestClient):
        def get_json(self, path, **kwargs):
            self.calls.append((path, kwargs))
            if path == "/sell/account/v1/payment_policy":
                raise EbayRestApiError(
                    400,
                    path,
                    (EbayRestErrorDetail("20403", "User is not eligible for Business Policy."),),
                )
            return self.responses[path]

    client = PolicyIneligibleClient(complete_responses())

    report = ER.check_seller_readiness(1, client=client)

    assert report.ready is False
    assert report.missing == ("payment_policy", "fulfillment_policy", "return_policy")
    assert "Activate eBay Business Policies" in report.actions_required[0]
    assert [path for path, _ in client.calls] == [
        "/sell/account/v1/payment_policy",
        "/sell/inventory/v1/location",
    ]
