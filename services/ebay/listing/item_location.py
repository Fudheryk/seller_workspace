from __future__ import annotations
from projects.seller_workspace.core.database import connect_database

import re
import time
from dataclasses import dataclass, replace
from pathlib import Path

from projects.seller_workspace.core.database import DATABASE, sqlite3
from projects.seller_workspace.services.ebay.accounts import get_shop_connection, get_valid_access_token
from projects.seller_workspace.services.ebay.inventory_client import EbayInventoryClient
from projects.seller_workspace.services.ebay.listing.models import SUPPORTED_MARKETPLACES, ListingContractError
from projects.seller_workspace.services.ebay.listing.schema import initialize_marketplace_item_location_schema
from projects.seller_workspace.services.ebay.listing.seller_config import (
    get_seller_marketplace_config,
    save_seller_marketplace_config,
)

_COUNTRY = re.compile(r"^[A-Z]{2}$")
LOCATION_REFRESH_SECONDS = 24 * 60 * 60
SHARED_LOCATION_TEMPLATE_MARKETPLACES = ("EBAY_FR", "EBAY_DE")


@dataclass(frozen=True)
class MarketplaceItemLocation:
    ebay_account_id: int
    marketplace_id: str
    merchant_location_key: str
    name: str
    address_line1: str
    city: str
    postal_code: str
    country: str
    address_line2: str = ""
    state_or_province: str = ""
    last_synced_at: int | None = None
    last_error: str | None = None

    def to_dict(self) -> dict:
        return {
            "marketplaceId": self.marketplace_id,
            "merchantLocationKey": self.merchant_location_key,
            "name": self.name,
            "addressLine1": self.address_line1,
            "addressLine2": self.address_line2,
            "city": self.city,
            "stateOrProvince": self.state_or_province,
            "postalCode": self.postal_code,
            "country": self.country,
            "lastSyncedAt": self.last_synced_at,
            "lastError": self.last_error,
        }

    def ebay_payload(self, *, create: bool) -> dict:
        address = {
            "addressLine1": self.address_line1,
            "city": self.city,
            "postalCode": self.postal_code,
            "country": self.country,
        }
        if self.address_line2:
            address["addressLine2"] = self.address_line2
        if self.state_or_province:
            address["stateOrProvince"] = self.state_or_province
        payload = {"name": self.name, "location": {"address": address}}
        if create:
            payload.update({"locationTypes": ["WAREHOUSE"], "merchantLocationStatus": "ENABLED"})
        return payload


def build_marketplace_item_location(
    ebay_account_id: int,
    marketplace_id: str,
    value: object,
    *,
    existing_key: str = "",
) -> MarketplaceItemLocation:
    if not isinstance(value, dict):
        raise ListingContractError("item location must be a JSON object")
    marketplace = str(marketplace_id or "").strip().upper()
    if marketplace not in SUPPORTED_MARKETPLACES:
        raise ListingContractError(f"unsupported eBay marketplace: {marketplace or 'missing'}")
    fields = {
        "name": str(value.get("name") or "").strip(),
        "address_line1": str(value.get("addressLine1") or "").strip(),
        "city": str(value.get("city") or "").strip(),
        "postal_code": str(value.get("postalCode") or "").strip(),
        "country": str(value.get("country") or "").strip().upper(),
    }
    missing = [name for name, field_value in fields.items() if not field_value]
    if missing:
        raise ListingContractError(
            f"item location for {marketplace} is missing: {', '.join(missing)}"
        )
    if not _COUNTRY.fullmatch(fields["country"]):
        raise ListingContractError(
            f"item location country for {marketplace} must be a two-letter ISO code"
        )
    key = existing_key or f"w3line_{ebay_account_id}_{marketplace.lower()}"
    if len(key) > 50:
        raise ListingContractError("generated merchant location key exceeds 50 characters")
    return MarketplaceItemLocation(
        ebay_account_id=ebay_account_id,
        marketplace_id=marketplace,
        merchant_location_key=key,
        name=fields["name"],
        address_line1=fields["address_line1"],
        address_line2=str(value.get("addressLine2") or "").strip(),
        city=fields["city"],
        state_or_province=str(value.get("stateOrProvince") or "").strip(),
        postal_code=fields["postal_code"],
        country=fields["country"],
    )


def get_marketplace_item_location(
    ebay_account_id: int,
    marketplace_id: str,
    *,
    database: str | Path = DATABASE,
) -> MarketplaceItemLocation | None:
    try:
        with connect_database(database) as conn:
            row = conn.execute(
                """
                SELECT ebayAccountId, marketplaceId, merchantLocationKey, name,
                       addressLine1, city, postalCode, country, addressLine2,
                       stateOrProvince, lastSyncedAt, lastError
                FROM ebayMarketplaceItemLocations
                WHERE ebayAccountId = ? AND marketplaceId = ?
                """,
                (ebay_account_id, str(marketplace_id).strip().upper()),
            ).fetchone()
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc).lower():
            return None
        raise
    return MarketplaceItemLocation(*row) if row else None


def find_shared_marketplace_item_location_template(
    shop_id: int,
    marketplace_id: str,
    *,
    database: str | Path = DATABASE,
) -> MarketplaceItemLocation | None:
    """Find the newest valid FR/DE location owned by the same web user."""

    marketplace = str(marketplace_id or "").strip().upper()
    if marketplace not in SHARED_LOCATION_TEMPLATE_MARKETPLACES:
        return None
    expected_country = marketplace.removeprefix("EBAY_")
    try:
        with connect_database(database) as conn:
            row = conn.execute(
                """
                SELECT location.ebayAccountId, location.marketplaceId,
                       location.merchantLocationKey, location.name,
                       location.addressLine1, location.city, location.postalCode,
                       location.country, location.addressLine2,
                       location.stateOrProvince, location.lastSyncedAt,
                       location.lastError
                FROM webUserShops targetOwner
                JOIN webUserShops sourceOwner
                  ON sourceOwner.userId = targetOwner.userId
                 AND sourceOwner.shopId <> targetOwner.shopId
                JOIN shopEbayAccounts targetAccount
                  ON targetAccount.shopId = targetOwner.shopId
                JOIN shopEbayAccounts sourceAccount
                  ON sourceAccount.shopId = sourceOwner.shopId
                 AND sourceAccount.ebayAccountId <> targetAccount.ebayAccountId
                JOIN ebayMarketplaceItemLocations location
                  ON location.ebayAccountId = sourceAccount.ebayAccountId
                WHERE targetOwner.shopId = ?
                  AND location.marketplaceId = ?
                  AND location.country = ?
                  AND location.lastSyncedAt IS NOT NULL
                  AND COALESCE(location.lastError, '') = ''
                ORDER BY location.lastSyncedAt DESC, location.updated DESC,
                         sourceOwner.shopId ASC
                LIMIT 1
                """,
                (int(shop_id), marketplace, expected_country),
            ).fetchone()
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc).lower():
            return None
        raise
    return MarketplaceItemLocation(*row) if row else None


def configure_marketplace_item_location_from_shared_template(
    shop_id: int,
    marketplace_id: str,
    *,
    database: str | Path = DATABASE,
    client=None,
    now: int | None = None,
) -> MarketplaceItemLocation | None:
    """Create a missing FR/DE eBay location from a same-owner template.

    Existing target locations are never modified. The source merchant key is
    deliberately discarded so the target eBay account receives its own key.
    """

    marketplace = str(marketplace_id or "").strip().upper()
    if marketplace not in SHARED_LOCATION_TEMPLATE_MARKETPLACES:
        return None
    connection = get_shop_connection(shop_id, database=str(database))
    if connection is None:
        return None
    if get_marketplace_item_location(
        connection.account_id, marketplace, database=database
    ) is not None:
        return None
    template = find_shared_marketplace_item_location_template(
        shop_id, marketplace, database=database
    )
    if template is None:
        return None
    return configure_marketplace_item_location(
        shop_id,
        marketplace,
        template.to_dict(),
        database=database,
        client=client,
        now=now,
    )


def list_marketplace_item_locations(
    ebay_account_id: int, *, database: str | Path = DATABASE
) -> tuple[MarketplaceItemLocation, ...]:
    try:
        with connect_database(database) as conn:
            rows = conn.execute(
                """
                SELECT ebayAccountId, marketplaceId, merchantLocationKey, name,
                       addressLine1, city, postalCode, country, addressLine2,
                       stateOrProvince, lastSyncedAt, lastError
                FROM ebayMarketplaceItemLocations
                WHERE ebayAccountId = ? ORDER BY marketplaceId
                """,
                (ebay_account_id,),
            ).fetchall()
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc).lower():
            return ()
        raise
    return tuple(MarketplaceItemLocation(*row) for row in rows)


def save_marketplace_item_location(
    location: MarketplaceItemLocation, *, database: str | Path = DATABASE
) -> MarketplaceItemLocation:
    initialize_marketplace_item_location_schema(database=database)
    with connect_database(database) as conn:
        conn.execute(
            """
            INSERT INTO ebayMarketplaceItemLocations (
                ebayAccountId, marketplaceId, merchantLocationKey, name,
                addressLine1, addressLine2, city, stateOrProvince, postalCode,
                country, lastSyncedAt, lastError
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(ebayAccountId, marketplaceId) DO UPDATE SET
                name=excluded.name, addressLine1=excluded.addressLine1,
                addressLine2=excluded.addressLine2, city=excluded.city,
                stateOrProvince=excluded.stateOrProvince, postalCode=excluded.postalCode,
                country=excluded.country, lastSyncedAt=excluded.lastSyncedAt,
                lastError=excluded.lastError,
                updated=CASE
                    WHEN ebayMarketplaceItemLocations.name IS NOT excluded.name
                      OR ebayMarketplaceItemLocations.addressLine1 IS NOT excluded.addressLine1
                      OR ebayMarketplaceItemLocations.addressLine2 IS NOT excluded.addressLine2
                      OR ebayMarketplaceItemLocations.city IS NOT excluded.city
                      OR ebayMarketplaceItemLocations.stateOrProvince IS NOT excluded.stateOrProvince
                      OR ebayMarketplaceItemLocations.postalCode IS NOT excluded.postalCode
                      OR ebayMarketplaceItemLocations.country IS NOT excluded.country
                    THEN strftime('%s', 'now')
                    ELSE ebayMarketplaceItemLocations.updated
                END
            """,
            (
                location.ebay_account_id, location.marketplace_id,
                location.merchant_location_key, location.name, location.address_line1,
                location.address_line2, location.city, location.state_or_province,
                location.postal_code, location.country, location.last_synced_at,
                location.last_error,
            ),
        )
    return location


def import_existing_marketplace_item_location(
    shop_id: int,
    marketplace_id: str,
    merchant_location_key: str,
    *,
    database: str | Path = DATABASE,
    client=None,
    now: int | None = None,
) -> MarketplaceItemLocation:
    """Import an existing eBay location without modifying it remotely."""

    connection = get_shop_connection(shop_id, database=str(database))
    if connection is None:
        raise ListingContractError(f"shop {shop_id} has no connected eBay account")
    marketplace = str(marketplace_id or "").strip().upper()
    key = str(merchant_location_key or "").strip()
    if marketplace not in SUPPORTED_MARKETPLACES or not key:
        raise ListingContractError("an eBay marketplace and inventory location are required")
    inventory = client or EbayInventoryClient(
        lambda force_refresh=False: get_valid_access_token(
            shop_id, force_refresh=force_refresh, database=str(database)
        )
    )
    remote = inventory.get_inventory_location(key, marketplace)
    if not isinstance(remote, dict):
        raise ListingContractError(f"eBay inventory location {key} is no longer available")
    location_value = remote.get("location") if isinstance(remote.get("location"), dict) else {}
    address = location_value.get("address") if isinstance(location_value.get("address"), dict) else {}
    value = {
        "name": remote.get("name") or location_value.get("name") or key,
        "addressLine1": address.get("addressLine1"),
        "addressLine2": address.get("addressLine2"),
        "city": address.get("city"),
        "stateOrProvince": address.get("stateOrProvince"),
        "postalCode": address.get("postalCode"),
        "country": address.get("country"),
    }
    imported = build_marketplace_item_location(
        connection.account_id, marketplace, value, existing_key=key
    )
    return save_marketplace_item_location(
        replace(imported, last_synced_at=int(time.time()) if now is None else int(now)),
        database=database,
    )


def configure_marketplace_item_location(
    shop_id: int,
    marketplace_id: str,
    value: object,
    *,
    database: str | Path = DATABASE,
    client=None,
    now: int | None = None,
) -> MarketplaceItemLocation:
    """Create/update the eBay warehouse and bind the marketplace config to it."""

    connection = get_shop_connection(shop_id, database=str(database))
    if connection is None:
        raise ListingContractError(f"shop {shop_id} has no connected eBay account")
    current = get_marketplace_item_location(
        connection.account_id, marketplace_id, database=database
    )
    location = build_marketplace_item_location(
        connection.account_id,
        marketplace_id,
        value,
        existing_key=current.merchant_location_key if current else "",
    )
    inventory = client or EbayInventoryClient(
        lambda force_refresh=False: get_valid_access_token(
            shop_id, force_refresh=force_refresh, database=str(database)
        )
    )
    try:
        remote = inventory.get_inventory_location(
            location.merchant_location_key, location.marketplace_id
        )
        if remote is None:
            inventory.create_inventory_location(
                location.merchant_location_key,
                location.ebay_payload(create=True),
                location.marketplace_id,
            )
        else:
            inventory.update_inventory_location(
                location.merchant_location_key,
                location.ebay_payload(create=False),
                location.marketplace_id,
            )
    except Exception as exc:
        save_marketplace_item_location(replace(location, last_error=str(exc)[:1000]), database=database)
        raise
    saved = save_marketplace_item_location(
        replace(location, last_synced_at=int(time.time()) if now is None else int(now)),
        database=database,
    )
    seller = get_seller_marketplace_config(
        connection.account_id, saved.marketplace_id, database=database
    )
    if seller is not None and seller.inventory_location_key != saved.merchant_location_key:
        save_seller_marketplace_config(
            replace(seller, inventory_location_key=saved.merchant_location_key),
            database=database,
        )
    return saved


def ensure_marketplace_item_location(
    shop_id: int,
    marketplace_id: str,
    *,
    database: str | Path = DATABASE,
    client=None,
) -> MarketplaceItemLocation | None:
    """Reapply a configured location during a listing synchronization."""

    try:
        connection = get_shop_connection(shop_id, database=str(database))
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc).lower():
            return None
        raise
    if connection is None:
        return None
    location = get_marketplace_item_location(
        connection.account_id, marketplace_id, database=database
    )
    if location is None:
        return None
    now = int(time.time())
    if (
        location.last_error is None
        and location.last_synced_at is not None
        and location.last_synced_at > now - LOCATION_REFRESH_SECONDS
    ):
        return location
    return configure_marketplace_item_location(
        shop_id, marketplace_id, location.to_dict(), database=database, client=client,
        now=now,
    )
