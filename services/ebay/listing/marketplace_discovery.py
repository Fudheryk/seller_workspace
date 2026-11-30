from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from time import monotonic

from projects.seller_workspace.core.database import DATABASE
from projects.seller_workspace.services.ebay.accounts import get_shop_connection
from projects.seller_workspace.services.ebay.client import EbayApiError, EbayConfigurationError
from projects.seller_workspace.services.ebay.listing.item_draft import MARKETPLACE_CURRENCIES
from projects.seller_workspace.services.ebay.listing.readiness import REQUIRED_SELLER_SCOPES, build_shop_rest_client
from projects.seller_workspace.services.ebay.listing.seller_config import (
    get_enabled_seller_marketplace_configs,
    get_seller_marketplace_config,
)
from projects.seller_workspace.services.ebay.rest_client import TRANSIENT_REST_ERROR_IDS, TRANSIENT_REST_STATUSES, EbayRestApiError

MARKETPLACE_LABELS = {
    "EBAY_FR": "eBay France",
    "EBAY_DE": "eBay Allemagne",
    "EBAY_GB": "eBay Royaume-Uni",
    "EBAY_US": "eBay États-Unis (.com)",
}
POLICY_ENDPOINTS = {
    "payment": ("/sell/account/v1/payment_policy", "paymentPolicies", "paymentPolicyId"),
    "fulfillment": (
        "/sell/account/v1/fulfillment_policy",
        "fulfillmentPolicies",
        "fulfillmentPolicyId",
    ),
    "return": ("/sell/account/v1/return_policy", "returnPolicies", "returnPolicyId"),
}
DISCOVERY_CACHE_SECONDS = 15 * 60
_DISCOVERY_CACHE: dict[tuple[str, int, int], tuple[float, tuple]] = {}
_DISCOVERY_CACHE_LOCK = Lock()


@dataclass(frozen=True)
class SellerMarketplaceAvailability:
    marketplace_id: str
    label: str
    currency: str
    ready: bool
    configured: bool
    missing: tuple[str, ...]

    def to_dict(self) -> dict:
        return {
            "marketplaceId": self.marketplace_id,
            "label": self.label,
            "currency": self.currency,
            "ready": self.ready,
            "configured": self.configured,
            "missing": list(self.missing),
        }


def discover_shop_seller_marketplaces(
    shop_id: int,
    *,
    database: str | Path = DATABASE,
    client=None,
    refresh: bool = False,
) -> tuple[SellerMarketplaceAvailability, ...]:
    """Probe only app-supported marketplaces and report those ready to publish.

    eBay exposes a registration marketplace but no seller-marketplace list. Business
    Policies are therefore the authoritative readiness signal for this workflow.
    Inventory locations are global to the seller and are fetched only once.
    """

    connection = get_shop_connection(shop_id, database=str(database))
    if connection is None:
        raise EbayConfigurationError(f"No connected eBay account for shop {shop_id}")
    scopes = set(connection.scopes.split())
    if not REQUIRED_SELLER_SCOPES <= scopes:
        missing_scopes = ", ".join(sorted(REQUIRED_SELLER_SCOPES - scopes))
        raise EbayConfigurationError(f"Shop {shop_id} OAuth grant is missing scopes: {missing_scopes}")
    cache_key = (str(database), shop_id, connection.account_id)
    if client is None and not refresh:
        with _DISCOVERY_CACHE_LOCK:
            cached = _DISCOVERY_CACHE.get(cache_key)
        if cached and monotonic() - cached[0] < DISCOVERY_CACHE_SECONDS:
            return cached[1]
    rest = client or build_shop_rest_client(
        shop_id,
        database=str(database),
        transient_retries=0,
    )
    locations_live = True
    try:
        location_payload = rest.get_json(
            "/sell/inventory/v1/location",
            params={"limit": 100, "offset": 0},
        )
    except EbayApiError as exc:
        if not _is_transient_ebay_outage(exc):
            raise
        location_payload = {"locations": []}
        locations_live = False
    enabled_location_keys = {
        str(value["merchantLocationKey"])
        for value in location_payload.get("locations", [])
        if isinstance(value, dict)
        and value.get("merchantLocationKey")
        and value.get("merchantLocationStatus") in {None, "ENABLED"}
    }
    policies = {}
    policies_live = {}
    for marketplace_id in MARKETPLACE_LABELS:
        marketplace_policies, live_ok = _marketplace_policies(rest, marketplace_id)
        policies[marketplace_id] = marketplace_policies
        policies_live[marketplace_id] = live_ok
    references = get_enabled_seller_marketplace_configs(
        connection.account_id, database=database
    )
    reference = references[0] if references else None
    values = []
    for marketplace_id, label in MARKETPLACE_LABELS.items():
        marketplace_policies = policies[marketplace_id]
        exact = get_seller_marketplace_config(
            connection.account_id, marketplace_id, database=database
        )
        configured = bool(exact and exact.enabled)
        if exact and exact.enabled and not policies_live[marketplace_id]:
            missing = []
            if locations_live and exact.inventory_location_key not in enabled_location_keys:
                missing.append("enabled_inventory_location")
            elif not locations_live and not exact.inventory_location_key:
                missing.append("enabled_inventory_location")
        else:
            missing = [
                f"{kind}_policy"
                for kind in POLICY_ENDPOINTS
                if not marketplace_policies[kind]
            ]
            location_key = exact.inventory_location_key if exact else (
                reference.inventory_location_key if reference else ""
            )
            if locations_live and location_key not in enabled_location_keys:
                missing.append("enabled_inventory_location")
            if not missing and exact and exact.enabled:
                if not _configured_ids_exist(exact, marketplace_policies):
                    missing.append("configured_policies")
            elif not missing and reference is not None:
                if not _has_resolvable_policies(reference, policies, marketplace_id):
                    missing.append("unambiguous_policies")
            elif not missing:
                missing.append("seller_configuration")
        values.append(
            SellerMarketplaceAvailability(
                marketplace_id=marketplace_id,
                label=label,
                currency=MARKETPLACE_CURRENCIES[marketplace_id],
                ready=not missing,
                configured=configured,
                missing=tuple(missing),
            )
        )
    result = tuple(values)
    if client is None:
        with _DISCOVERY_CACHE_LOCK:
            _DISCOVERY_CACHE[cache_key] = (monotonic(), result)
    return result


def _is_transient_ebay_outage(exc: BaseException) -> bool:
    if isinstance(exc, EbayRestApiError):
        if exc.status_code in TRANSIENT_REST_STATUSES:
            return True
        return any(detail.error_id in TRANSIENT_REST_ERROR_IDS for detail in exc.details)
    if isinstance(exc, EbayApiError):
        return "Unable to call eBay REST GET" in str(exc)
    return False


def _contains_error_id(exc: BaseException, error_id: str) -> bool:
    return isinstance(exc, EbayRestApiError) and any(
        detail.error_id == error_id for detail in exc.details
    )


def _marketplace_policies(rest, marketplace_id: str) -> tuple[dict[str, tuple[dict, ...]], bool]:
    values = {}
    live_ok = True
    for kind, (path, container, _) in POLICY_ENDPOINTS.items():
        # Payment is required everywhere. Avoid two unnecessary reads when it is absent.
        if kind != "payment" and not values.get("payment"):
            values[kind] = ()
            continue
        try:
            payload = rest.get_json(path, params={"marketplace_id": marketplace_id})
        except EbayApiError as exc:
            # Error 20403 is an authoritative answer, not a failed discovery:
            # this seller has not been made eligible for Business Policies yet.
            # Keep the marketplace in the discovery result with its policies
            # marked missing so onboarding can show the required eBay action.
            if kind == "payment" and _contains_error_id(exc, "20403"):
                values[kind] = ()
                continue
            if not _is_transient_ebay_outage(exc):
                raise
            live_ok = False
            values[kind] = ()
            continue
        raw = payload.get(container, [])
        values[kind] = tuple(value for value in raw if isinstance(value, dict)) if isinstance(raw, list) else ()
    return values, live_ok


def _configured_ids_exist(config, policies) -> bool:
    configured_ids = {
        "payment": config.payment_policy_id,
        "fulfillment": config.fulfillment_policy_id,
        "return": config.return_policy_id,
    }
    for kind, (_, _, id_field) in POLICY_ENDPOINTS.items():
        if configured_ids[kind] not in {
            str(value.get(id_field) or "") for value in policies[kind]
        }:
            return False
    return True


def _has_resolvable_policies(reference, all_policies, marketplace_id: str) -> bool:
    source_policies = all_policies.get(reference.marketplace_id)
    target_policies = all_policies.get(marketplace_id)
    if not source_policies or not target_policies:
        return False
    configured_ids = {
        "payment": reference.payment_policy_id,
        "fulfillment": reference.fulfillment_policy_id,
        "return": reference.return_policy_id,
    }
    for kind, (_, _, id_field) in POLICY_ENDPOINTS.items():
        source = next(
            (
                value for value in source_policies[kind]
                if str(value.get(id_field) or "") == configured_ids[kind]
            ),
            None,
        )
        if source is None:
            return False
        source_name = str(source.get("name") or "").strip().casefold()
        matches = [
            value for value in target_policies[kind]
            if str(value.get("name") or "").strip().casefold() == source_name
        ]
        if not source_name or (len(matches) != 1 and len(target_policies[kind]) != 1):
            return False
    return True
