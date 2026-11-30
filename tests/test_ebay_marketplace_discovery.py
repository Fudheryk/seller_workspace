from types import SimpleNamespace

import pytest

import projects.seller_workspace.services.ebay.listing.marketplace_discovery as discovery
from projects.seller_workspace.services.ebay.listing.readiness import REQUIRED_SELLER_SCOPES
from projects.seller_workspace.services.ebay.listing.seller_config import SellerMarketplaceConfig
from projects.seller_workspace.services.ebay.rest_client import EbayRestApiError, EbayRestErrorDetail


class FakeRestClient:
    def __init__(self):
        self.calls = []

    def get_json(self, path, **kwargs):
        self.calls.append((path, kwargs))
        if path == "/sell/inventory/v1/location":
            return {
                "locations": [
                    {
                        "merchantLocationKey": "warehouse-fr",
                        "merchantLocationStatus": "ENABLED",
                    }
                ]
            }
        marketplace = kwargs["params"]["marketplace_id"]
        if marketplace not in {"EBAY_FR", "EBAY_DE"}:
            container = {
                "payment_policy": "paymentPolicies",
                "fulfillment_policy": "fulfillmentPolicies",
                "return_policy": "returnPolicies",
            }[path.rsplit("/", 1)[-1]]
            return {container: []}
        suffix = "fr" if marketplace == "EBAY_FR" else "de"
        if path.endswith("payment_policy"):
            return {
                "paymentPolicies": [
                    {"paymentPolicyId": f"pay-{suffix}", "name": "Shop payment"}
                ]
            }
        if path.endswith("fulfillment_policy"):
            return {
                "fulfillmentPolicies": [
                    {"fulfillmentPolicyId": f"ship-{suffix}", "name": "Shop shipping"}
                ]
            }
        return {
            "returnPolicies": [
                {"returnPolicyId": f"return-{suffix}", "name": "Shop returns"}
            ]
        }


def test_discovers_ready_marketplaces_from_policies_without_declared_platforms(monkeypatch):
    connection = SimpleNamespace(account_id=7, scopes=" ".join(REQUIRED_SELLER_SCOPES))
    reference = SellerMarketplaceConfig(
        7, "EBAY_FR", "pay-fr", "ship-fr", "return-fr", "warehouse-fr", True
    )
    client = FakeRestClient()
    monkeypatch.setattr(discovery, "get_shop_connection", lambda *args, **kwargs: connection)
    monkeypatch.setattr(
        discovery,
        "get_enabled_seller_marketplace_configs",
        lambda *args, **kwargs: (reference,),
    )
    monkeypatch.setattr(
        discovery,
        "get_seller_marketplace_config",
        lambda account_id, marketplace_id, **kwargs: (
            reference if marketplace_id == "EBAY_FR" else None
        ),
    )

    values = discovery.discover_shop_seller_marketplaces(1, client=client)

    assert [value.marketplace_id for value in values if value.ready] == ["EBAY_FR", "EBAY_DE"]
    assert values[1].configured is False
    assert values[2].missing == (
        "payment_policy",
        "fulfillment_policy",
        "return_policy",
    )
    assert len(client.calls) == 9
    assert sum(path == "/sell/inventory/v1/location" for path, _ in client.calls) == 1


def _patch_connected_shop(monkeypatch, reference):
    connection = SimpleNamespace(account_id=7, scopes=" ".join(REQUIRED_SELLER_SCOPES))
    monkeypatch.setattr(discovery, "get_shop_connection", lambda *args, **kwargs: connection)
    monkeypatch.setattr(
        discovery,
        "get_enabled_seller_marketplace_configs",
        lambda *args, **kwargs: (reference,),
    )
    monkeypatch.setattr(
        discovery,
        "get_seller_marketplace_config",
        lambda account_id, marketplace_id, **kwargs: (
            reference if marketplace_id == "EBAY_FR" else None
        ),
    )


class FailingFulfillmentClient(FakeRestClient):
    def get_json(self, path, **kwargs):
        if path.endswith("fulfillment_policy"):
            self.calls.append((path, kwargs))
            raise EbayRestApiError(
                500,
                path,
                (EbayRestErrorDetail("20500", "System error."),),
            )
        return super().get_json(path, **kwargs)


class FailingLocationClient(FakeRestClient):
    def get_json(self, path, **kwargs):
        if path == "/sell/inventory/v1/location":
            self.calls.append((path, kwargs))
            raise EbayRestApiError(
                500,
                path,
                (EbayRestErrorDetail("20500", "System error."),),
            )
        return super().get_json(path, **kwargs)


class UnauthorizedPolicyClient(FakeRestClient):
    def get_json(self, path, **kwargs):
        if path.endswith("payment_policy"):
            self.calls.append((path, kwargs))
            raise EbayRestApiError(
                401,
                path,
                (EbayRestErrorDetail("1001", "Invalid access token."),),
            )
        return super().get_json(path, **kwargs)


class BusinessPolicyIneligibleClient(FakeRestClient):
    def get_json(self, path, **kwargs):
        if path.endswith("payment_policy"):
            self.calls.append((path, kwargs))
            raise EbayRestApiError(
                400,
                path,
                (EbayRestErrorDetail("20403", "User is not eligible for Business Policy."),),
            )
        return super().get_json(path, **kwargs)


def test_uses_local_seller_config_when_ebay_fulfillment_policy_returns_500(monkeypatch):
    reference = SellerMarketplaceConfig(
        7, "EBAY_FR", "pay-fr", "ship-fr", "return-fr", "warehouse-fr", True
    )
    client = FailingFulfillmentClient()
    _patch_connected_shop(monkeypatch, reference)

    values = discovery.discover_shop_seller_marketplaces(1, client=client)

    assert [value.marketplace_id for value in values if value.ready] == ["EBAY_FR"]
    assert values[0].configured is True
    assert values[0].missing == ()
    assert "fulfillment_policy" in values[1].missing


def test_uses_local_seller_config_when_ebay_locations_return_500(monkeypatch):
    reference = SellerMarketplaceConfig(
        7, "EBAY_FR", "pay-fr", "ship-fr", "return-fr", "warehouse-fr", True
    )
    client = FailingLocationClient()
    _patch_connected_shop(monkeypatch, reference)

    values = discovery.discover_shop_seller_marketplaces(1, client=client)

    assert values[0].marketplace_id == "EBAY_FR"
    assert values[0].ready is True
    assert values[0].missing == ()


def test_auth_errors_still_fail_marketplace_discovery(monkeypatch):
    reference = SellerMarketplaceConfig(
        7, "EBAY_FR", "pay-fr", "ship-fr", "return-fr", "warehouse-fr", True
    )
    _patch_connected_shop(monkeypatch, reference)

    with pytest.raises(EbayRestApiError) as caught:
        discovery.discover_shop_seller_marketplaces(1, client=UnauthorizedPolicyClient())

    assert caught.value.status_code == 401


def test_business_policy_ineligibility_is_reported_as_missing_resources(monkeypatch):
    _patch_connected_shop(monkeypatch, None)
    client = BusinessPolicyIneligibleClient()

    values = discovery.discover_shop_seller_marketplaces(1, client=client)

    assert len(values) == 4
    assert all(value.ready is False for value in values)
    assert all(
        value.missing == (
            "payment_policy",
            "fulfillment_policy",
            "return_policy",
            "enabled_inventory_location",
        )
        for value in values
    )
    assert sum(path.endswith("payment_policy") for path, _ in client.calls) == 4
