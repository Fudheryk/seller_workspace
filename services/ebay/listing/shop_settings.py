from __future__ import annotations
from projects.seller_workspace.core.database import connect_database

from dataclasses import dataclass
from pathlib import Path

from projects.seller_workspace.core.database import DATABASE, sqlite3
from projects.seller_workspace.services.ebay.listing.models import ListingContractError


@dataclass(frozen=True)
class ShopIntegrationSettings:
    shop_id: int
    integration_validated: bool = False
    integration_validated_at: int | None = None


def get_shop_integration_settings(
    shop_id: int,
    *,
    database: str | Path = DATABASE,
) -> ShopIntegrationSettings:
    if shop_id <= 0:
        raise ListingContractError("shop_id must be greater than zero")
    with connect_database(database) as conn:
        row = conn.execute(
            """SELECT shopId, integrationValidated, integrationValidatedAt
               FROM ebayListingShopSettings WHERE shopId=?""",
            (shop_id,),
        ).fetchone()
    if not row:
        return ShopIntegrationSettings(shop_id=shop_id)
    return ShopIntegrationSettings(
        shop_id=int(row[0]),
        integration_validated=bool(row[1]),
        integration_validated_at=int(row[2]) if row[2] is not None else None,
    )


def save_shop_integration_settings(
    settings: ShopIntegrationSettings,
    *,
    database: str | Path = DATABASE,
) -> ShopIntegrationSettings:
    if settings.shop_id <= 0:
        raise ListingContractError("shop_id must be greater than zero")
    with connect_database(database) as conn:
        conn.execute(
            """INSERT INTO ebayListingShopSettings (
                   shopId, integrationValidated, publicationEnabled,
                   automaticPublicationEnabled, integrationValidatedAt
               ) VALUES (?, ?, 0, 0,
                   CASE WHEN ?=1 THEN strftime('%s', 'now') ELSE NULL END)
               ON CONFLICT(shopId) DO UPDATE SET
                   integrationValidated=excluded.integrationValidated,
                   publicationEnabled=0,
                   automaticPublicationEnabled=0,
                   integrationValidatedAt=CASE
                       WHEN excluded.integrationValidated=0 THEN NULL
                       WHEN ebayListingShopSettings.integrationValidated=0
                           THEN strftime('%s', 'now')
                       ELSE ebayListingShopSettings.integrationValidatedAt
                   END,
                   updated=strftime('%s', 'now')""",
            (settings.shop_id, int(settings.integration_validated), int(settings.integration_validated)),
        )
    return get_shop_integration_settings(settings.shop_id, database=database)
