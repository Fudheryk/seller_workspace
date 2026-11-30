from __future__ import annotations

import secrets
import time
from dataclasses import dataclass
from pathlib import Path

from projects.seller_workspace.core.database import DATABASE, connect_database, sqlite3
from projects.seller_workspace.services.ebay.listing.models import (
    SUPPORTED_MARKETPLACES,
    ListingContractError,
)
from projects.seller_workspace.services.ebay.listing.shop_pricing import ensure_shop_pricing_schema
from projects.seller_workspace.services.ebay.shop_mode import initialize_shop_mode_table
from projects.seller_workspace.services.ebay.shop_preferences import initialize_shop_preferences_table
from projects.seller_workspace.services.ebay.stock_strategy import initialize_marketplace_stock_settings
from projects.seller_workspace.services.web_auth import initialize_web_auth_schema


MARKETPLACE_BOOTSTRAP = {
    "EBAY_FR": {"domain": "ebay.fr", "currency": "EUR", "timezone": "Europe/Paris"},
    "EBAY_DE": {"domain": "ebay.de", "currency": "EUR", "timezone": "Europe/Paris"},
    "EBAY_GB": {"domain": "ebay.co.uk", "currency": "GBP", "timezone": "Europe/London"},
    "EBAY_US": {"domain": "ebay.com", "currency": "USD", "timezone": "America/New_York"},
}
ACCESS_END_TIMESTAMP = 2_147_483_647


@dataclass(frozen=True)
class ProvisionedApiShop:
    shop_id: int
    name: str
    marketplace_id: str
    token: str


def provision_api_shop(
    user_id: int,
    user_email: str,
    name: object,
    marketplace_id: object,
    *,
    now: int | None = None,
    database: str | Path = DATABASE,
) -> ProvisionedApiShop:
    """Create a minimal API-first shop and grant it to the current web user."""

    shop_name = str(name or "").strip()
    marketplace = str(marketplace_id or "").strip().upper()
    email = str(user_email or "").strip().casefold()
    if not 2 <= len(shop_name) <= 80:
        raise ListingContractError("shop name must contain between 2 and 80 characters")
    if marketplace not in SUPPORTED_MARKETPLACES or marketplace not in MARKETPLACE_BOOTSTRAP:
        raise ListingContractError("select a supported eBay marketplace")
    if user_id <= 0 or "@" not in email:
        raise ListingContractError("an authenticated web user is required")

    initialize_web_auth_schema(database)
    initialize_shop_mode_table(database)
    initialize_shop_preferences_table(database)
    initialize_marketplace_stock_settings(database)
    ensure_shop_pricing_schema(database)
    current = int(time.time()) if now is None else int(now)
    bootstrap = MARKETPLACE_BOOTSTRAP[marketplace]
    token = secrets.token_urlsafe(48)
    legacy_placeholder = f"api-only-{secrets.token_urlsafe(24)}"

    with connect_database(database) as conn:
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute(
            "SELECT 1 FROM webUsers WHERE id=? AND status='active'", (int(user_id),)
        ).fetchone() is None:
            raise ListingContractError("authenticated web user is no longer active")
        provider = conn.execute(
            "SELECT providerId FROM platforms WHERE domain LIKE 'ebay.%' ORDER BY id LIMIT 1"
        ).fetchone()
        if provider is None:
            raise ListingContractError("the eBay platform provider is not configured")
        platform = conn.execute(
            "SELECT id FROM platforms WHERE domain=?", (bootstrap["domain"],)
        ).fetchone()
        if platform is None:
            platform_id = int(
                conn.execute(
                    "INSERT INTO platforms (domain, providerId, proposed, tracked) VALUES (?, ?, 1, 0)",
                    (bootstrap["domain"], int(provider[0])),
                ).lastrowid
            )
        else:
            platform_id = int(platform[0])
        timezone = conn.execute(
            "SELECT id FROM timezones WHERE label=?", (bootstrap["timezone"],)
        ).fetchone()
        if timezone is None:
            timezone_id = int(
                conn.execute(
                    "INSERT INTO timezones (label) VALUES (?)", (bootstrap["timezone"],)
                ).lastrowid
            )
        else:
            timezone_id = int(timezone[0])
        seller_id = int(
            conn.execute(
                "INSERT INTO sellers (fullname, created, updated) VALUES (?, ?, ?)",
                (shop_name, current, current),
            ).lastrowid
        )
        shop_id = int(
            conn.execute(
                """INSERT INTO shops
                   (sellerId, platformId, internal, email, created, updated)
                   VALUES (?, ?, 1, ?, ?, ?)""",
                (seller_id, platform_id, email, current, current),
            ).lastrowid
        )
        # Every internal shop owns a personal catalog.  Source-listing
        # association relies on this record to create the supplier product
        # before linking it to an existing eBay listing.
        catalog_id = int(
            conn.execute(
                "INSERT INTO catalogs (shopId, created, updated) VALUES (?, ?, ?)",
                (shop_id, current, current),
            ).lastrowid
        )
        conn.execute(
            """INSERT INTO shopCatalog
               (shopId, catalogId, created, updated) VALUES (?, ?, ?, ?)""",
            (shop_id, catalog_id, current, current),
        )
        conn.execute(
            """INSERT INTO shopParameters
               (shopId, gsheetId, email, name, shippingDelay, defaultQuantity,
                maxPendingOrder, timezoneId, token, created, updated)
               VALUES (?, ?, ?, ?, 5, 1, 0, ?, ?, ?, ?)""",
            (
                shop_id,
                legacy_placeholder,
                email,
                shop_name,
                timezone_id,
                token,
                current,
                current,
            ),
        )
        access = conn.execute(
            "SELECT id FROM features WHERE functionName='access'"
        ).fetchone()
        if access is None:
            raise ListingContractError("the workspace access feature is not configured")
        conn.execute(
            """INSERT INTO shopFeatures
               (shopId, featureId, start, end, created, updated)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (shop_id, int(access[0]), current, ACCESS_END_TIMESTAMP, current, current),
        )
        conn.execute(
            "INSERT INTO webUserShops (userId, shopId, created) VALUES (?, ?, ?)",
            (int(user_id), shop_id, current),
        )
        conn.execute(
            "INSERT INTO ebayShopIntegrationModes (shopId, mode, created, updated) VALUES (?, 'api', ?, ?)",
            (shop_id, current, current),
        )
        conn.execute(
            """INSERT INTO ebayShopPreferences
               (shopId, defaultMarketplaceId, created, updated) VALUES (?, ?, ?, ?)""",
            (shop_id, marketplace, current, current),
        )
        conn.execute(
            """INSERT INTO ebayMarketplaceStockSettings
               (shopId, marketplaceId, shippingDelayBusinessDays,
                minimumAutoStockConfidence, updated, defaultStockMode)
               VALUES (?, ?, 5, 8, ?, 'Suiveur')""",
            (shop_id, marketplace, current),
        )
        conn.execute(
            """INSERT INTO ebayListingShopPricing
               (shopId, defaultMargin, currencyCode, defaultPricingMode,
                defaultAmount, syncedAt, updated)
               VALUES (?, '3', ?, 'managed', NULL, ?, ?)""",
            (shop_id, bootstrap["currency"], current, current),
        )
    return ProvisionedApiShop(shop_id, shop_name, marketplace, token)
