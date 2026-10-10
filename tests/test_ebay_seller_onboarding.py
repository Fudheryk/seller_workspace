import pytest

from projects.seller_workspace.services.ebay.listing.models import ListingContractError
from projects.seller_workspace.services.ebay.listing.seller_onboarding import (
    BUSINESS_POLICIES_PROGRAM,
    ONBOARDING_SCOPES,
    SellerOnboardingClient,
    build_inventory_location,
    inspect_onboarding,
    policy_input_templates,
    validate_policy_payload,
)


class Rest:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def _request(self, method, path, **kwargs):
        self.calls.append((method, path, kwargs))
        return self.responses.pop(0) if self.responses else {}


def scopes():
    return " ".join(sorted(ONBOARDING_SCOPES))


def test_onboarding_requires_all_oauth_scopes_before_any_api_call():
    rest = Rest([])
    report = inspect_onboarding("https://api.ebay.com/oauth/api_scope/sell.account",
                                SellerOnboardingClient(rest), "EBAY_FR")
    assert report.oauth_scopes_ok is False
    assert len(report.missing_scopes) == 2
    assert rest.calls == []


def test_onboarding_detects_and_opts_in_to_business_policies():
    rest = Rest([{"programs": []}, {}])
    client = SellerOnboardingClient(rest)
    report = inspect_onboarding(scopes(), client, "EBAY_FR")
    assert report.business_policies_opted_in is False

    client.opt_in_business_policies("EBAY_FR")
    assert rest.calls[1][0:2] == ("post", "/sell/account/v1/program/opt_in")
    assert rest.calls[1][2]["payload"] == {"programType": BUSINESS_POLICIES_PROGRAM}
    assert rest.calls[1][2]["expected"] == (200, 204)


def test_onboarding_recognizes_existing_opt_in():
    rest = Rest([{"programs": [{"programType": BUSINESS_POLICIES_PROGRAM}] }])
    report = inspect_onboarding(scopes(), SellerOnboardingClient(rest), "EBAY_FR")
    assert report.may_read_or_create_policies is True


def test_location_is_built_only_from_complete_seller_address():
    key, payload = build_inventory_location({
        "merchant_location_key": "main_fr",
        "name": "Entrepot principal",
        "address": {"address_line1": "1 rue Test", "city": "Paris",
                    "postal_code": "75001", "country": "fr"},
    })
    assert key == "main_fr"
    assert payload["name"] == "Entrepot principal"
    assert payload["location"]["address"]["country"] == "FR"
    assert payload["locationTypes"] == ["WAREHOUSE"]

    with pytest.raises(ListingContractError, match="postal_code"):
        build_inventory_location({"merchant_location_key": "x", "name": "X",
                                  "address": {"address_line1": "1", "city": "Paris", "country": "FR"}})


def test_policy_validation_never_fills_seller_choices():
    templates = policy_input_templates("EBAY_FR")
    with pytest.raises(ListingContractError, match="seller policy choices"):
        validate_policy_payload("return", templates["return"], "EBAY_FR")

    valid = {
        "name": "Returns 30 days", "marketplaceId": "EBAY_FR",
        "categoryTypes": [{"name": "ALL_EXCLUDING_MOTORS_VEHICLES"}],
        "returnsAccepted": True,
        "returnPeriod": {"value": 30, "unit": "DAY"},
        "returnShippingCostPayer": "BUYER",
    }
    assert validate_policy_payload("return", valid, "EBAY_FR") == valid


def test_client_creates_exact_policy_and_location_payloads():
    rest = Rest([{"fulfillmentPolicyId": "policy-1"}, {}])
    client = SellerOnboardingClient(rest)
    payload = {"name": "Seller supplied"}
    assert client.create_policy("fulfillment", payload, "EBAY_FR") == "policy-1"
    client.create_inventory_location("main", {"locationTypes": ["WAREHOUSE"]}, "EBAY_FR")
    assert rest.calls[0][1] == "/sell/account/v1/fulfillment_policy"
    assert rest.calls[0][2]["payload"] is payload
    assert rest.calls[1][1] == "/sell/inventory/v1/location/main"


def test_client_filters_current_shipping_metadata_by_carrier():
    rest = Rest([{"shippingServices": [
        {"shippingCarrier": "DHL", "shippingService": "DHL_STANDARD"},
        {"shippingCarrier": "UPS", "shippingService": "UPS_STANDARD"},
    ]}])
    services = SellerOnboardingClient(rest).get_shipping_services("EBAY_FR", "dhl")
    assert services == ({"shippingCarrier": "DHL", "shippingService": "DHL_STANDARD"},)
