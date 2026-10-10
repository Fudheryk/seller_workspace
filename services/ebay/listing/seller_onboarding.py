from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from projects.seller_workspace.services.ebay.listing.models import ListingContractError

BUSINESS_POLICIES_PROGRAM = "SELLING_POLICY_MANAGEMENT"
ONBOARDING_SCOPES = frozenset(
    {
        "https://api.ebay.com/oauth/api_scope/sell.inventory",
        "https://api.ebay.com/oauth/api_scope/sell.account",
        "https://api.ebay.com/oauth/api_scope/sell.listing",
    }
)
POLICY_TYPES = frozenset({"payment", "return", "fulfillment"})
_LOCATION_KEY = re.compile(r"^[A-Za-z0-9_-]{1,50}$")
_COUNTRY = re.compile(r"^[A-Z]{2}$")


@dataclass(frozen=True)
class SellerOnboardingStatus:
    oauth_scopes_ok: bool
    missing_scopes: tuple[str, ...]
    business_policies_opted_in: bool
    programs: tuple[str, ...]

    @property
    def may_read_or_create_policies(self) -> bool:
        return self.oauth_scopes_ok and self.business_policies_opted_in

    def to_dict(self) -> dict[str, Any]:
        return {
            "oauth_scopes_ok": self.oauth_scopes_ok,
            "missing_scopes": list(self.missing_scopes),
            "business_policies_opted_in": self.business_policies_opted_in,
            "programs": list(self.programs),
            "may_read_or_create_policies": self.may_read_or_create_policies,
        }


class SellerOnboardingClient:
    """Explicit Account/Inventory write boundary used only during seller enrollment."""

    def __init__(self, rest_client):
        self.rest_client = rest_client

    def get_programs(self, marketplace_id: str) -> tuple[str, ...]:
        payload = self.rest_client._request(
            "get", "/sell/account/v1/program/get_opted_in_programs",
            marketplace_id=marketplace_id, expected=(200,),
        )
        programs = payload.get("programs", [])
        if not isinstance(programs, list):
            raise ListingContractError("eBay opted-in programs response must contain a programs array")
        values = []
        for program in programs:
            if isinstance(program, dict) and program.get("programType"):
                values.append(str(program["programType"]))
        return tuple(values)

    def opt_in_business_policies(self, marketplace_id: str) -> None:
        self.rest_client._request(
            "post", "/sell/account/v1/program/opt_in", marketplace_id=marketplace_id,
            payload={"programType": BUSINESS_POLICIES_PROGRAM}, expected=(200, 204),
        )

    def get_shipping_services(self, marketplace_id: str, carrier: str | None = None) -> tuple[dict, ...]:
        payload = self.rest_client._request(
            "get", f"/sell/metadata/v1/shipping/marketplace/{marketplace_id}/get_shipping_services",
            marketplace_id=marketplace_id, expected=(200,),
        )
        services = payload.get("shippingServices", [])
        if not isinstance(services, list):
            raise ListingContractError("eBay shipping metadata response must contain shippingServices")
        if not carrier:
            return tuple(value for value in services if isinstance(value, dict))
        needle = carrier.casefold()
        return tuple(
            value for value in services
            if isinstance(value, dict) and (
                needle in str(value.get("shippingCarrier") or "").casefold()
                or needle in str(value.get("description") or "").casefold()
            )
        )

    def create_policy(self, policy_type: str, payload: dict, marketplace_id: str) -> str:
        normalized = _policy_type(policy_type)
        response = self.rest_client._request(
            "post", f"/sell/account/v1/{normalized}_policy", marketplace_id=marketplace_id,
            payload=payload, expected=(201,),
        )
        id_field = f"{normalized}PolicyId"
        policy_id = str(response.get(id_field) or "").strip()
        if not policy_id:
            raise ListingContractError(f"eBay create {normalized} policy response has no {id_field}")
        return policy_id

    def create_inventory_location(self, merchant_location_key: str, payload: dict,
                                  marketplace_id: str) -> None:
        self.rest_client._request(
            "post", f"/sell/inventory/v1/location/{merchant_location_key}",
            marketplace_id=marketplace_id, payload=payload, expected=(204,),
        )


def inspect_onboarding(scopes: str, client: SellerOnboardingClient,
                       marketplace_id: str) -> SellerOnboardingStatus:
    granted = set(scopes.split())
    missing = tuple(sorted(ONBOARDING_SCOPES - granted))
    if missing:
        return SellerOnboardingStatus(False, missing, False, ())
    programs = client.get_programs(marketplace_id)
    return SellerOnboardingStatus(True, (), BUSINESS_POLICIES_PROGRAM in programs, programs)


def validate_policy_payload(policy_type: str, payload: object,
                            marketplace_id: str) -> dict[str, Any]:
    normalized = _policy_type(policy_type)
    if not isinstance(payload, dict):
        raise ListingContractError("policy payload must be a JSON object")
    if str(payload.get("marketplaceId") or "") != marketplace_id:
        raise ListingContractError(f"policy marketplaceId must equal {marketplace_id}")
    if not str(payload.get("name") or "").strip():
        raise ListingContractError("policy name is required")
    if not isinstance(payload.get("categoryTypes"), list) or not payload["categoryTypes"]:
        raise ListingContractError("policy categoryTypes must be a non-empty array")
    if normalized == "fulfillment":
        _required(payload, "handlingTime", "shippingOptions")
    elif normalized == "return":
        _required(payload, "returnsAccepted")
        if payload["returnsAccepted"] is True:
            _required(payload, "returnPeriod", "returnShippingCostPayer")
    return dict(payload)


def build_inventory_location(location_input: object) -> tuple[str, dict[str, Any]]:
    if not isinstance(location_input, dict):
        raise ListingContractError("location input must be a JSON object")
    key = str(location_input.get("merchant_location_key") or "").strip()
    if not _LOCATION_KEY.fullmatch(key):
        raise ListingContractError("merchant_location_key must use 1-50 letters, digits, '_' or '-'")
    name = str(location_input.get("name") or "").strip()
    if not name:
        raise ListingContractError("location name is required")
    raw_address = location_input.get("address")
    if not isinstance(raw_address, dict):
        raise ListingContractError("location address must be an object supplied by the seller")
    address = {
        "addressLine1": _text(raw_address, "address_line1"),
        "city": _text(raw_address, "city"),
        "postalCode": _text(raw_address, "postal_code"),
        "country": _text(raw_address, "country").upper(),
    }
    if not _COUNTRY.fullmatch(address["country"]):
        raise ListingContractError("address country must be a two-letter ISO code")
    if raw_address.get("state_or_province"):
        address["stateOrProvince"] = _text(raw_address, "state_or_province")
    return key, {
        "name": name,
        "location": {"address": address},
        "locationTypes": ["WAREHOUSE"],
        "merchantLocationStatus": "ENABLED",
    }


def policy_input_templates(marketplace_id: str) -> dict[str, Any]:
    return {
        "notice": "Seller decisions are required. Replace every ASK_SELLER value before creation.",
        "payment": {
            "name": "ASK_SELLER", "marketplaceId": marketplace_id,
            "categoryTypes": [{"name": "ALL_EXCLUDING_MOTORS_VEHICLES"}],
        },
        "return": {
            "name": "ASK_SELLER", "marketplaceId": marketplace_id,
            "categoryTypes": [{"name": "ALL_EXCLUDING_MOTORS_VEHICLES"}],
            "returnsAccepted": "ASK_SELLER",
            "returnPeriod": {"value": "ASK_SELLER", "unit": "DAY"},
            "returnShippingCostPayer": "ASK_SELLER",
        },
        "fulfillment": {
            "name": "ASK_SELLER", "marketplaceId": marketplace_id,
            "categoryTypes": [{"name": "ALL_EXCLUDING_MOTORS_VEHICLES"}],
            "handlingTime": {"value": "ASK_SELLER", "unit": "DAY"},
            "shippingOptions": "ASK_SELLER: carrier, service, cost, destinations",
        },
        "location": {
            "merchant_location_key": "ASK_SELLER", "name": "ASK_SELLER",
            "address": {"address_line1": "ASK_SELLER", "city": "ASK_SELLER",
                        "postal_code": "ASK_SELLER", "country": "ASK_SELLER",
                        "state_or_province": "OPTIONAL"},
        },
    }


def _policy_type(value: str) -> str:
    normalized = value.strip().lower()
    if normalized not in POLICY_TYPES:
        raise ListingContractError(f"policy type must be one of: {', '.join(sorted(POLICY_TYPES))}")
    return normalized


def _required(payload: dict, *fields: str) -> None:
    missing = [
        field for field in fields
        if field not in payload or payload[field] is None
        or (isinstance(payload[field], str) and payload[field] in {"", "ASK_SELLER"})
    ]
    if missing:
        raise ListingContractError(f"seller policy choices are missing: {', '.join(missing)}")


def _text(payload: dict, field: str) -> str:
    value = str(payload.get(field) or "").strip()
    if not value or value in {"ASK_SELLER", "OPTIONAL"}:
        raise ListingContractError(f"seller location field is missing: {field}")
    return value
