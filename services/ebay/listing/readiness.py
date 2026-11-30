from dataclasses import asdict, dataclass, field

from projects.seller_workspace.core.database import DATABASE
from projects.seller_workspace.services.ebay.accounts import get_shop_connection, get_valid_access_token
from projects.seller_workspace.services.ebay.client import EbayConfigurationError
from projects.seller_workspace.services.ebay.rest_client import EbayRestApiError, EbayRestClient
from projects.seller_workspace.services.ebay.service import get_shop_ebay_marketplace

REQUIRED_SELLER_SCOPES = frozenset(
    {
        "https://api.ebay.com/oauth/api_scope/sell.inventory",
        "https://api.ebay.com/oauth/api_scope/sell.account",
    }
)


@dataclass(frozen=True)
class NamedEbayResource:
    resource_id: str
    name: str
    status: str | None = None
    details: dict = field(default_factory=dict)


@dataclass(frozen=True)
class SellerReadinessReport:
    shop_id: int
    marketplace_id: str
    scopes_ok: bool
    payment_policies: tuple[NamedEbayResource, ...]
    fulfillment_policies: tuple[NamedEbayResource, ...]
    return_policies: tuple[NamedEbayResource, ...]
    inventory_locations: tuple[NamedEbayResource, ...]
    missing: tuple[str, ...]
    actions_required: tuple[str, ...] = ()

    @property
    def ready(self) -> bool:
        return not self.missing

    def to_dict(self) -> dict:
        return {
            "shop_id": self.shop_id,
            "marketplace_id": self.marketplace_id,
            "ready": self.ready,
            "scopes_ok": self.scopes_ok,
            "missing": list(self.missing),
            "actions_required": list(self.actions_required),
            "payment_policies": [asdict(value) for value in self.payment_policies],
            "fulfillment_policies": [asdict(value) for value in self.fulfillment_policies],
            "return_policies": [asdict(value) for value in self.return_policies],
            "inventory_locations": [asdict(value) for value in self.inventory_locations],
        }


def build_shop_rest_client(
    shop_id: int,
    session=None,
    *,
    database: str = DATABASE,
    transient_retries: int | None = None,
) -> EbayRestClient:
    def token_provider(force_refresh: bool = False) -> str:
        return get_valid_access_token(shop_id, force_refresh=force_refresh, database=database)

    kwargs = {}
    if transient_retries is not None:
        kwargs["transient_retries"] = transient_retries
    return EbayRestClient(
        token_provider,
        session=session,
        **kwargs,
    )


def check_seller_readiness(
    shop_id: int,
    client: EbayRestClient | None = None,
    *,
    marketplace_id: str | None = None,
    database: str = DATABASE,
) -> SellerReadinessReport:
    """Read seller policies and locations without making any eBay write call."""

    connection = (
        get_shop_connection(shop_id)
        if database == DATABASE
        else get_shop_connection(shop_id, database=database)
    )
    if not connection:
        raise EbayConfigurationError(f"No connected eBay account for shop {shop_id}")
    marketplace_id = marketplace_id or get_shop_ebay_marketplace(shop_id)
    scopes = set(connection.scopes.split())
    scopes_ok = REQUIRED_SELLER_SCOPES <= scopes
    if not scopes_ok:
        missing_scopes = ", ".join(sorted(REQUIRED_SELLER_SCOPES - scopes))
        raise EbayConfigurationError(f"Shop {shop_id} OAuth grant is missing scopes: {missing_scopes}")
    rest = client or build_shop_rest_client(shop_id, database=database)
    params: dict[str, object] = {"marketplace_id": marketplace_id}
    actions_required = []
    payment: tuple[NamedEbayResource, ...]
    fulfillment: tuple[NamedEbayResource, ...]
    returns: tuple[NamedEbayResource, ...]
    try:
        payment = _policy_resources(
            rest.get_json("/sell/account/v1/payment_policy", params=params),
            "paymentPolicies",
            "paymentPolicyId",
        )
    except EbayRestApiError as exc:
        if not _contains_error_id(exc, "20403"):
            raise
        payment = ()
        fulfillment = ()
        returns = ()
        actions_required.append(
            "Activate eBay Business Policies for this seller and create "
            f"payment, fulfillment and return policies for {marketplace_id}."
        )
    else:
        fulfillment = _policy_resources(
            rest.get_json("/sell/account/v1/fulfillment_policy", params=params),
            "fulfillmentPolicies",
            "fulfillmentPolicyId",
        )
        returns = _policy_resources(
            rest.get_json("/sell/account/v1/return_policy", params=params),
            "returnPolicies",
            "returnPolicyId",
        )
    locations = _location_resources(
        rest.get_json(
            "/sell/inventory/v1/location",
            params={"limit": 100, "offset": 0},
            marketplace_id=marketplace_id,
        )
    )
    enabled_locations = tuple(location for location in locations if location.status in {None, "ENABLED"})
    missing = []
    if not payment:
        missing.append("payment_policy")
    if not fulfillment:
        missing.append("fulfillment_policy")
    if not returns:
        missing.append("return_policy")
    if not enabled_locations:
        missing.append("enabled_inventory_location")
    return SellerReadinessReport(
        shop_id=shop_id,
        marketplace_id=marketplace_id,
        scopes_ok=scopes_ok,
        payment_policies=payment,
        fulfillment_policies=fulfillment,
        return_policies=returns,
        inventory_locations=locations,
        missing=tuple(missing),
        actions_required=tuple(actions_required),
    )


def _contains_error_id(exc: EbayRestApiError, error_id: str) -> bool:
    return any(detail.error_id == error_id for detail in exc.details)


def _policy_resources(payload: dict, container: str, id_field: str) -> tuple[NamedEbayResource, ...]:
    raw_values = payload.get(container, [])
    if not isinstance(raw_values, list):
        raise EbayConfigurationError(f"eBay REST response field {container} must be an array")
    values = []
    for raw_value in raw_values:
        if not isinstance(raw_value, dict) or not raw_value.get(id_field):
            continue
        values.append(
            NamedEbayResource(
                resource_id=str(raw_value[id_field]),
                name=str(raw_value.get("name") or raw_value[id_field]),
                details=_policy_details(raw_value, container),
            )
        )
    return tuple(values)


def _policy_details(policy: dict, container: str) -> dict:
    """Expose useful, non-secret Business Policy content to read-only UIs."""

    common = ("marketplaceId", "description", "categoryTypes")
    fields = {
        "paymentPolicies": common + ("immediatePay", "paymentMethods"),
        "returnPolicies": common + (
            "returnsAccepted", "returnPeriod", "returnShippingCostPayer",
            "refundMethod", "returnMethod", "holidayReturns",
        ),
        "fulfillmentPolicies": common + (
            "handlingTime", "shippingOptions", "globalShipping",
            "pickupDropOff", "freightShipping", "localPickup",
        ),
    }.get(container, common)
    return {
        key: policy[key]
        for key in fields
        if key in policy and isinstance(policy[key], (str, int, float, bool, list, dict, type(None)))
    }


def _location_resources(payload: dict) -> tuple[NamedEbayResource, ...]:
    raw_values = payload.get("locations", [])
    if not isinstance(raw_values, list):
        raise EbayConfigurationError("eBay REST response field locations must be an array")
    values = []
    for raw_value in raw_values:
        if not isinstance(raw_value, dict) or not raw_value.get("merchantLocationKey"):
            continue
        location = raw_value.get("location")
        location_name = location.get("name") if isinstance(location, dict) else None
        values.append(
            NamedEbayResource(
                resource_id=str(raw_value["merchantLocationKey"]),
                name=str(location_name or raw_value["merchantLocationKey"]),
                status=(
                    str(raw_value.get("merchantLocationStatus")) if raw_value.get("merchantLocationStatus") else None
                ),
            )
        )
    return tuple(values)
