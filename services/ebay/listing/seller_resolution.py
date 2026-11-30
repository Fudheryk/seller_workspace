from dataclasses import dataclass
from copy import deepcopy
from pathlib import Path

from projects.seller_workspace.core.database import DATABASE, connect_database, sqlite3
from projects.seller_workspace.services.ebay.accounts import get_shop_connection, get_valid_access_token
from projects.seller_workspace.services.ebay.inventory_client import EbayInventoryClient
from projects.seller_workspace.services.ebay.listing.item_location import get_marketplace_item_location
from projects.seller_workspace.services.ebay.listing.models import ListingContractError
from projects.seller_workspace.services.ebay.listing.readiness import build_shop_rest_client, check_seller_readiness
from projects.seller_workspace.services.ebay.listing.seller_config import (
    SellerMarketplaceConfig,
    get_enabled_seller_marketplace_configs,
    get_seller_marketplace_config,
    inherit_seller_marketplace_config,
    save_seller_marketplace_config,
)
from projects.seller_workspace.services.ebay.listing.seller_onboarding import (
    BUSINESS_POLICIES_PROGRAM,
    SellerOnboardingClient,
    validate_policy_payload,
)


@dataclass(frozen=True)
class SharedSellerPolicyTemplate:
    shop_id: int
    config: SellerMarketplaceConfig


def find_shared_seller_policy_template(
    shop_id: int,
    marketplace_id: str,
    *,
    database: str | Path = DATABASE,
) -> SharedSellerPolicyTemplate | None:
    """Return a configured policy source belonging to the same web user."""

    try:
        with connect_database(database) as conn:
            row = conn.execute(
                """
                SELECT sourceOwner.shopId, config.ebayAccountId,
                       config.marketplaceId, config.paymentPolicyId,
                       config.fulfillmentPolicyId, config.returnPolicyId,
                       config.inventoryLocationKey, config.enabled,
                       config.fallbackReturnPolicyId
                FROM webUserShops targetOwner
                JOIN webUserShops sourceOwner
                  ON sourceOwner.userId = targetOwner.userId
                 AND sourceOwner.shopId <> targetOwner.shopId
                JOIN shopEbayAccounts targetAccount
                  ON targetAccount.shopId = targetOwner.shopId
                JOIN shopEbayAccounts sourceAccount
                  ON sourceAccount.shopId = sourceOwner.shopId
                 AND sourceAccount.ebayAccountId <> targetAccount.ebayAccountId
                JOIN ebaySellerMarketplaceConfigs config
                  ON config.ebayAccountId = sourceAccount.ebayAccountId
                WHERE targetOwner.shopId = ?
                  AND config.marketplaceId = ?
                  AND config.enabled = 1
                  AND config.paymentPolicyId <> ''
                  AND config.fulfillmentPolicyId <> ''
                  AND config.returnPolicyId <> ''
                  AND config.fallbackReturnPolicyId <> ''
                ORDER BY config.updated DESC, sourceOwner.shopId ASC
                LIMIT 1
                """,
                (int(shop_id), str(marketplace_id).strip().upper()),
            ).fetchone()
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc).lower() or "no such column" in str(exc).lower():
            return None
        raise
    if row is None:
        return None
    return SharedSellerPolicyTemplate(
        shop_id=int(row[0]),
        config=SellerMarketplaceConfig(
            ebay_account_id=int(row[1]),
            marketplace_id=str(row[2]),
            payment_policy_id=str(row[3]),
            fulfillment_policy_id=str(row[4]),
            return_policy_id=str(row[5]),
            inventory_location_key=str(row[6]),
            enabled=bool(row[7]),
            fallback_return_policy_id=str(row[8]),
        ),
    )


def provision_shop_marketplace_from_shared_template(
    shop_id: int,
    marketplace_id: str,
    *,
    database: str | Path = DATABASE,
    target_client: SellerOnboardingClient | None = None,
) -> SellerMarketplaceConfig | None:
    """Create and bind missing target-account policies from a same-owner model.

    Stable target names make retries idempotent after a partial eBay response.
    The source IDs are used only to select model content and are never persisted
    against the target seller account.
    """

    marketplace = str(marketplace_id or "").strip().upper()
    connection = get_shop_connection(shop_id, database=str(database))
    if connection is None:
        return None
    existing = get_seller_marketplace_config(
        connection.account_id, marketplace, database=database
    )
    if existing is not None:
        return None
    location = get_marketplace_item_location(
        connection.account_id, marketplace, database=database
    )
    if location is None:
        return None
    source = find_shared_seller_policy_template(
        shop_id, marketplace, database=database
    )
    if source is None:
        return None

    client = target_client or SellerOnboardingClient(
        EbayInventoryClient(
            lambda force_refresh=False: get_valid_access_token(
                shop_id, force_refresh=force_refresh, database=str(database)
            )
        )
    )
    programs = client.get_programs(marketplace)
    if BUSINESS_POLICIES_PROGRAM not in programs:
        client.opt_in_business_policies(marketplace)

    source_report = check_seller_readiness(
        source.shop_id,
        marketplace_id=marketplace,
        database=str(database),
    )
    source_resources = {
        "payment": _resource_by_id(
            source_report.payment_policies, source.config.payment_policy_id, "payment"
        ),
        "fulfillment": _resource_by_id(
            source_report.fulfillment_policies,
            source.config.fulfillment_policy_id,
            "fulfillment",
        ),
        "return": _resource_by_id(
            source_report.return_policies, source.config.return_policy_id, "return"
        ),
        "fallback_return": _resource_by_id(
            source_report.return_policies,
            source.config.fallback_return_policy_id,
            "fallback return",
        ),
    }
    target_report = check_seller_readiness(
        shop_id,
        marketplace_id=marketplace,
        database=str(database),
    )
    target_values = {
        "payment": target_report.payment_policies,
        "fulfillment": target_report.fulfillment_policies,
        "return": target_report.return_policies,
        "fallback_return": target_report.return_policies,
    }
    role_names = {
        "payment": f"W3Line {marketplace} payment",
        "fulfillment": f"W3Line {marketplace} shipping",
        "return": f"W3Line {marketplace} return buyer",
        "fallback_return": f"W3Line {marketplace} return seller",
    }
    resolved_ids = {}
    for role in ("payment", "fulfillment", "return", "fallback_return"):
        desired_name = role_names[role]
        matches = [
            value for value in target_values[role]
            if value.name.strip().casefold() == desired_name.casefold()
        ]
        if len(matches) > 1:
            raise ListingContractError(
                f"multiple target policies are named {desired_name}"
            )
        if matches:
            resolved_ids[role] = matches[0].resource_id
            continue
        policy_type = "return" if role == "fallback_return" else role
        payload = _clone_policy_payload(
            policy_type, source_resources[role], desired_name, marketplace
        )
        resolved_ids[role] = client.create_policy(policy_type, payload, marketplace)
        # Keep the newly created resource visible to a later role in this run.
        target_values[role] = tuple(target_values[role])

    return save_seller_marketplace_config(
        SellerMarketplaceConfig(
            ebay_account_id=connection.account_id,
            marketplace_id=marketplace,
            payment_policy_id=resolved_ids["payment"],
            fulfillment_policy_id=resolved_ids["fulfillment"],
            return_policy_id=resolved_ids["return"],
            inventory_location_key=location.merchant_location_key,
            enabled=True,
            fallback_return_policy_id=resolved_ids["fallback_return"],
        ),
        database=database,
    )


def _resource_by_id(values, resource_id: str, label: str):
    value = next((item for item in values if item.resource_id == resource_id), None)
    if value is None:
        raise ListingContractError(
            f"shared {label} policy {resource_id} is no longer available"
        )
    return value


def _clone_policy_payload(policy_type: str, resource, name: str, marketplace_id: str) -> dict:
    allowed = {
        "payment": ("description", "categoryTypes", "immediatePay", "paymentMethods"),
        "fulfillment": (
            "description", "categoryTypes", "handlingTime", "shippingOptions",
            "globalShipping", "pickupDropOff", "freightShipping", "localPickup",
        ),
        "return": (
            "description", "categoryTypes", "returnsAccepted", "returnPeriod",
            "returnShippingCostPayer", "refundMethod", "returnMethod",
            "holidayReturns",
        ),
    }[policy_type]
    details = deepcopy(resource.details)
    if policy_type == "fulfillment":
        # These identifiers belong to the source seller account and eBay rejects
        # them when a shipping policy is cloned to another seller.
        for option in details.get("shippingOptions", []):
            if isinstance(option, dict):
                option.pop("rateTableId", None)
                option.pop("shippingDiscountProfileId", None)
    payload = {
        "name": name,
        "marketplaceId": marketplace_id,
        **{key: details[key] for key in allowed if key in details},
    }
    payload.setdefault(
        "categoryTypes", [{"name": "ALL_EXCLUDING_MOTORS_VEHICLES"}]
    )
    return validate_policy_payload(policy_type, payload, marketplace_id)


def auto_bind_existing_shop_marketplace_resources(
    shop_id: int,
    marketplace_id: str,
    *,
    database: str | Path = DATABASE,
    readiness=None,
) -> SellerMarketplaceConfig | None:
    """Bind an unambiguous set of resources already owned by the target account.

    Policy IDs are never copied between eBay accounts. The target account is
    inspected live, while the location must be the marketplace-specific local
    record already created or imported for that same account.
    """

    connection = get_shop_connection(shop_id, database=str(database))
    if connection is None:
        return None
    if get_seller_marketplace_config(
        connection.account_id, marketplace_id, database=database
    ) is not None:
        return None
    location = get_marketplace_item_location(
        connection.account_id, marketplace_id, database=database
    )
    if location is None:
        return None
    report = readiness or check_seller_readiness(
        shop_id, marketplace_id=marketplace_id, database=str(database)
    )
    if not report.ready:
        return None
    enabled_location_ids = {
        value.resource_id
        for value in report.inventory_locations
        if value.status in {None, "ENABLED"}
    }
    if location.merchant_location_key not in enabled_location_ids:
        return None
    if len(report.payment_policies) != 1 or len(report.fulfillment_policies) != 1:
        return None

    return_values = tuple(report.return_policies)
    has_payer_metadata = any(
        str(value.details.get("returnShippingCostPayer") or "").strip()
        for value in return_values
    )
    if has_payer_metadata:
        standard = tuple(
            value for value in return_values
            if str(value.details.get("returnShippingCostPayer") or "").upper() == "BUYER"
        )
        fallback = tuple(
            value for value in return_values
            if str(value.details.get("returnShippingCostPayer") or "").upper() == "SELLER"
        )
        if len(standard) != 1 or len(fallback) != 1:
            return None
        standard_return_id = standard[0].resource_id
        fallback_return_id = fallback[0].resource_id
    else:
        if len(return_values) != 1:
            return None
        standard_return_id = return_values[0].resource_id
        fallback_return_id = return_values[0].resource_id

    return save_seller_marketplace_config(
        SellerMarketplaceConfig(
            ebay_account_id=connection.account_id,
            marketplace_id=marketplace_id,
            payment_policy_id=report.payment_policies[0].resource_id,
            fulfillment_policy_id=report.fulfillment_policies[0].resource_id,
            return_policy_id=standard_return_id,
            inventory_location_key=location.merchant_location_key,
            enabled=True,
            fallback_return_policy_id=fallback_return_id,
        ),
        database=database,
    )


def resolve_shop_seller_marketplace_config(
    shop_id: int,
    ebay_account_id: int,
    marketplace_id: str,
    *,
    database: str | Path = DATABASE,
) -> tuple[SellerMarketplaceConfig, object | None]:
    """Resolve and cache equivalent marketplace policies for a connected seller.

    The second return value is the target readiness report when resolution required
    eBay reads. Existing local configurations do not perform any eBay API call.
    """

    existing = get_seller_marketplace_config(
        ebay_account_id, marketplace_id, database=database
    )
    if existing is not None:
        return existing, None
    references = get_enabled_seller_marketplace_configs(
        ebay_account_id, database=database
    )
    if not references:
        raise ListingContractError("enabled seller configuration is missing for this eBay account")
    reference = references[0]
    rest = build_shop_rest_client(shop_id, database=str(database))
    source_readiness = check_seller_readiness(
        shop_id,
        client=rest,
        marketplace_id=reference.marketplace_id,
        database=str(database),
    )
    target_readiness = check_seller_readiness(
        shop_id,
        client=rest,
        marketplace_id=marketplace_id,
        database=str(database),
    )
    inherited = inherit_seller_marketplace_config(
        ebay_account_id,
        marketplace_id,
        reference,
        source_readiness,
        target_readiness,
        database=database,
    )
    return inherited, target_readiness
