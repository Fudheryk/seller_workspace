from pathlib import Path

from projects.seller_workspace.core.database import DATABASE
from projects.seller_workspace.services.ebay.listing.models import ListingContractError
from projects.seller_workspace.services.ebay.listing.readiness import build_shop_rest_client, check_seller_readiness
from projects.seller_workspace.services.ebay.listing.seller_config import (
    SellerMarketplaceConfig,
    get_enabled_seller_marketplace_configs,
    get_seller_marketplace_config,
    inherit_seller_marketplace_config,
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
