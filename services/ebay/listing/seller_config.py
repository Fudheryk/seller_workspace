from projects.seller_workspace.core.database import connect_database
from dataclasses import dataclass
from pathlib import Path

from projects.seller_workspace.core.database import DATABASE, sqlite3
from projects.seller_workspace.services.ebay.listing.models import ListingContractError


@dataclass(frozen=True)
class SellerMarketplaceConfig:
    ebay_account_id: int
    marketplace_id: str
    payment_policy_id: str
    fulfillment_policy_id: str
    return_policy_id: str
    inventory_location_key: str
    enabled: bool = False
    fallback_return_policy_id: str = ""


def _ensure_fallback_return_policy_column(database: str | Path) -> None:
    """Add the optional fallback without rebuilding or replacing the live table."""

    with connect_database(database) as conn:
        columns = {
            str(row[1])
            for row in conn.execute("PRAGMA table_info(ebaySellerMarketplaceConfigs)")
        }
        if columns and "fallbackReturnPolicyId" not in columns:
            try:
                conn.execute(
                    "ALTER TABLE ebaySellerMarketplaceConfigs "
                    "ADD COLUMN fallbackReturnPolicyId TEXT NOT NULL DEFAULT ''"
                )
            except sqlite3.OperationalError as exc:
                # Two web/worker processes may discover the old schema together.
                if "duplicate column name" not in str(exc).lower():
                    raise


def get_seller_marketplace_config(
    ebay_account_id: int,
    marketplace_id: str,
    *,
    database: str | Path = DATABASE,
) -> SellerMarketplaceConfig | None:
    """Return the exact account/marketplace configuration, or None when absent."""

    _ensure_fallback_return_policy_column(database)
    with connect_database(database) as conn:
        row = conn.execute(
            """
            SELECT ebayAccountId, marketplaceId, paymentPolicyId,
                   fulfillmentPolicyId, returnPolicyId, inventoryLocationKey, enabled,
                   fallbackReturnPolicyId
            FROM ebaySellerMarketplaceConfigs
            WHERE ebayAccountId = ? AND marketplaceId = ?
            """,
            (ebay_account_id, marketplace_id),
        ).fetchone()
    if not row:
        return None
    return SellerMarketplaceConfig(
        ebay_account_id=int(row[0]),
        marketplace_id=str(row[1]),
        payment_policy_id=str(row[2]),
        fulfillment_policy_id=str(row[3]),
        return_policy_id=str(row[4]),
        inventory_location_key=str(row[5]),
        enabled=bool(row[6]),
        fallback_return_policy_id=str(row[7] or ""),
    )


def get_enabled_seller_marketplace_configs(
    ebay_account_id: int,
    *,
    database: str | Path = DATABASE,
) -> tuple[SellerMarketplaceConfig, ...]:
    """Return enabled marketplace configurations for one connected seller account."""

    _ensure_fallback_return_policy_column(database)
    with connect_database(database) as conn:
        rows = conn.execute(
            """
            SELECT ebayAccountId, marketplaceId, paymentPolicyId,
                   fulfillmentPolicyId, returnPolicyId, inventoryLocationKey, enabled,
                   fallbackReturnPolicyId
            FROM ebaySellerMarketplaceConfigs
            WHERE ebayAccountId = ? AND enabled = 1
            ORDER BY updated DESC, marketplaceId
            """,
            (ebay_account_id,),
        ).fetchall()
    return tuple(
        SellerMarketplaceConfig(
            ebay_account_id=int(row[0]),
            marketplace_id=str(row[1]),
            payment_policy_id=str(row[2]),
            fulfillment_policy_id=str(row[3]),
            return_policy_id=str(row[4]),
            inventory_location_key=str(row[5]),
            enabled=bool(row[6]),
            fallback_return_policy_id=str(row[7] or ""),
        )
        for row in rows
    )


def inherit_seller_marketplace_config(
    ebay_account_id: int,
    marketplace_id: str,
    source_config: SellerMarketplaceConfig,
    source_readiness,
    target_readiness,
    *,
    database: str | Path = DATABASE,
) -> SellerMarketplaceConfig:
    """Cache equivalent target policies while sharing the seller's inventory location.

    Policy identifiers are marketplace-specific.  We therefore match the policy names
    selected on the already configured marketplace instead of copying their IDs.
    """

    if source_config.ebay_account_id != ebay_account_id:
        raise ListingContractError("seller marketplace source configuration belongs to another account")
    if target_readiness.marketplace_id != marketplace_id:
        raise ListingContractError("seller readiness marketplace does not match the target marketplace")
    if not target_readiness.ready:
        missing = ", ".join(target_readiness.missing)
        raise ListingContractError(
            f"seller configuration for {marketplace_id} cannot inherit the existing settings; "
            f"create the missing eBay resources first: {missing}"
        )

    payment = _equivalent_policy(
        "payment", source_config.payment_policy_id,
        source_readiness.payment_policies, target_readiness.payment_policies,
    )
    fulfillment = _equivalent_policy(
        "fulfillment", source_config.fulfillment_policy_id,
        source_readiness.fulfillment_policies, target_readiness.fulfillment_policies,
    )
    returns = _equivalent_policy(
        "return", source_config.return_policy_id,
        source_readiness.return_policies, target_readiness.return_policies,
    )
    fallback_returns = ""
    if source_config.fallback_return_policy_id:
        fallback_returns = _equivalent_policy(
            "fallback return", source_config.fallback_return_policy_id,
            source_readiness.return_policies, target_readiness.return_policies,
        )
    enabled_locations = {
        location.resource_id
        for location in target_readiness.inventory_locations
        if location.status in {None, "ENABLED"}
    }
    inventory_location_key = source_config.inventory_location_key
    # A seller may define a distinct item-origin warehouse per marketplace.
    # Import lazily to keep the configuration module free of a circular import.
    from projects.seller_workspace.services.ebay.listing.item_location import get_marketplace_item_location
    configured_location = get_marketplace_item_location(
        ebay_account_id, marketplace_id, database=database
    )
    if configured_location is not None:
        inventory_location_key = configured_location.merchant_location_key
    if inventory_location_key not in enabled_locations:
        raise ListingContractError(
            f"inventory location {inventory_location_key} is not enabled for the seller"
        )
    inherited = SellerMarketplaceConfig(
        ebay_account_id=ebay_account_id,
        marketplace_id=marketplace_id,
        payment_policy_id=payment,
        fulfillment_policy_id=fulfillment,
        return_policy_id=returns,
        inventory_location_key=inventory_location_key,
        enabled=True,
        fallback_return_policy_id=fallback_returns,
    )
    return save_seller_marketplace_config(inherited, database=database)


def _equivalent_policy(kind: str, source_id: str, source_values, target_values) -> str:
    source = next((value for value in source_values if value.resource_id == source_id), None)
    if source is None:
        raise ListingContractError(
            f"configured {kind} policy {source_id} is no longer available on its marketplace"
        )
    matches = [
        value for value in target_values
        if value.name.strip().casefold() == source.name.strip().casefold()
    ]
    if not matches and len(target_values) == 1:
        # A single target policy is deterministic even when the seller localized
        # its internal name for that marketplace.
        return target_values[0].resource_id
    if len(matches) != 1:
        raise ListingContractError(
            f"no unique {kind} policy equivalent to '{source.name}' exists for the selected marketplace"
        )
    return matches[0].resource_id


def save_seller_marketplace_config(
    config: SellerMarketplaceConfig,
    *,
    database: str | Path = DATABASE,
) -> SellerMarketplaceConfig:
    """Insert or replace one complete seller configuration and return it."""

    _validate_config(config)
    _ensure_fallback_return_policy_column(database)
    with connect_database(database) as conn:
        conn.execute(
            """
            INSERT INTO ebaySellerMarketplaceConfigs (
                ebayAccountId, marketplaceId, paymentPolicyId, fulfillmentPolicyId,
                returnPolicyId, inventoryLocationKey, enabled, fallbackReturnPolicyId
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(ebayAccountId, marketplaceId) DO UPDATE SET
                paymentPolicyId = excluded.paymentPolicyId,
                fulfillmentPolicyId = excluded.fulfillmentPolicyId,
                returnPolicyId = excluded.returnPolicyId,
                inventoryLocationKey = excluded.inventoryLocationKey,
                enabled = excluded.enabled,
                fallbackReturnPolicyId = excluded.fallbackReturnPolicyId,
                updated = strftime('%s', 'now')
            """,
            (
                config.ebay_account_id,
                config.marketplace_id,
                config.payment_policy_id,
                config.fulfillment_policy_id,
                config.return_policy_id,
                config.inventory_location_key,
                int(config.enabled),
                config.fallback_return_policy_id,
            ),
        )
    return config


def _validate_config(config: SellerMarketplaceConfig) -> None:
    if config.ebay_account_id <= 0:
        raise ListingContractError("ebay_account_id must be greater than zero")
    required_values = {
        "marketplace_id": config.marketplace_id,
        "payment_policy_id": config.payment_policy_id,
        "fulfillment_policy_id": config.fulfillment_policy_id,
        "return_policy_id": config.return_policy_id,
        "inventory_location_key": config.inventory_location_key,
    }
    missing = [name for name, value in required_values.items() if not value.strip()]
    if missing:
        raise ListingContractError(f"Seller marketplace configuration is missing: {', '.join(missing)}")
