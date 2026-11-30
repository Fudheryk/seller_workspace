from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path
from typing import Iterable

from projects.seller_workspace.core.database import DATABASE
from projects.seller_workspace.services.ebay.accounts import get_shop_connection, get_valid_access_token
from projects.seller_workspace.services.ebay.client import EbayClient
from projects.seller_workspace.services.ebay.config import load_ebay_config
from projects.seller_workspace.services.ebay.inventory_client import EbayInventoryClient
from projects.seller_workspace.services.ebay.listing.models import ListingContractError
from projects.seller_workspace.services.ebay.listing_routes import (
    EbayListingRoute,
    get_shop_listing_routes,
    save_inventory_listing_route,
    save_trading_listing_route,
)
from projects.seller_workspace.services.ebay.sku_identity import get_canonical_skus


@dataclass(frozen=True)
class ListingMigrationResult:
    attempted: int
    migrated: int
    failed: tuple[str, ...]
    candidate_listing_ids: tuple[str, ...] = ()


def migrate_shop_trading_listings(
    shop_id: int, *, execute: bool = False,
    listing_ids: Iterable[str] | None = None,
    database: str | Path = DATABASE, client=None, trading_client_factory=None,
) -> ListingMigrationResult:
    """Migrate eligible same-marketplace batches, persisting only eBay successes."""

    routes = get_shop_listing_routes(shop_id, api_model="trading", database=database)
    if listing_ids is not None:
        raw_listing_ids = tuple(str(listing_id).strip() for listing_id in listing_ids)
        if any(not listing_id for listing_id in raw_listing_ids):
            raise ListingContractError("listing IDs must not be empty")
        requested_listing_ids = tuple(dict.fromkeys(raw_listing_ids))
        routes_by_id = {route.ebay_id: route for route in routes}
        missing = tuple(
            listing_id for listing_id in requested_listing_ids
            if listing_id not in routes_by_id
        )
        if missing:
            raise ListingContractError(
                f"shop {shop_id} Trading migration candidate(s) not found: "
                f"{', '.join(missing)}"
            )
        routes = tuple(routes_by_id[listing_id] for listing_id in requested_listing_ids)
    candidate_listing_ids = tuple(route.ebay_id for route in routes)
    if not execute:
        return ListingMigrationResult(
            len(routes), 0, (), candidate_listing_ids
        )
    connection = get_shop_connection(shop_id, database=str(database))
    if connection is None:
        raise ListingContractError(f"shop {shop_id} eBay account is not connected")
    def token_provider(force_refresh=False):
        return get_valid_access_token(
            shop_id, force_refresh=force_refresh, database=str(database)
        )

    inventory = client or EbayInventoryClient(token_provider)
    migrated = 0
    failures = []
    # Dependency-injected Inventory clients may deliberately own their
    # preflight. Production execution repairs missing legacy SKUs first.
    if client is None or trading_client_factory is not None:
        routes, preparation_failures = _prepare_missing_listing_skus(
            shop_id,
            routes,
            database=database,
            token_provider=token_provider,
            trading_client_factory=trading_client_factory,
        )
        failures.extend(preparation_failures)
    by_marketplace: dict[str, list[EbayListingRoute]] = {}
    for route in routes:
        by_marketplace.setdefault(route.marketplace_id, []).append(route)
    for marketplace_id, marketplace_routes in by_marketplace.items():
        for offset in range(0, len(marketplace_routes), 5):
            chunk = marketplace_routes[offset : offset + 5]
            try:
                payload = inventory.bulk_migrate_listings(
                    [route.ebay_id for route in chunk], marketplace_id
                )
            except Exception as exc:
                failures.extend(
                    f"{route.ebay_id}: Inventory migration request failed: {exc}"
                    for route in chunk
                )
                continue
            responses = payload.get("responses")
            if not isinstance(responses, list):
                raise ListingContractError("eBay bulk migration returned invalid responses")
            response_by_listing = {
                str(response.get("listingId")): response
                for response in responses if isinstance(response, dict)
            }
            for route in chunk:
                response = response_by_listing.get(route.ebay_id, {})
                status = int(response.get("statusCode") or 0)
                sku, offer_id = _migration_identity(response)
                if 200 <= status < 300 and sku and offer_id:
                    save_inventory_listing_route(
                        EbayListingRoute(
                            route.shop_id, route.ebay_id, connection.account_id,
                            route.marketplace_id, "inventory", offer_id, sku,
                        ),
                        database=database,
                    )
                    migrated += 1
                else:
                    failures.append(
                        f"{route.ebay_id}: HTTP {status or 'unknown'} "
                        f"{response.get('errors') or 'missing SKU/offerId'}"
                    )
    return ListingMigrationResult(
        len(candidate_listing_ids), migrated, tuple(failures), candidate_listing_ids
    )


def _prepare_missing_listing_skus(
    shop_id: int,
    routes: tuple[EbayListingRoute, ...],
    *,
    database: str | Path,
    token_provider,
    trading_client_factory=None,
) -> tuple[tuple[EbayListingRoute, ...], tuple[str, ...]]:
    missing = tuple(route for route in routes if not str(route.sku or "").strip())
    if not missing:
        return routes, ()
    canonical_skus = get_canonical_skus(
        shop_id, (route.ebay_id for route in missing), database=database
    )
    clients = {}
    prepared = []
    failures = []
    for route in routes:
        if str(route.sku or "").strip():
            prepared.append(route)
            continue
        sku = str(canonical_skus.get(route.ebay_id) or "").strip()
        if not sku:
            failures.append(f"{route.ebay_id}: no canonical SKU available")
            continue
        try:
            trading = clients.get(route.marketplace_id)
            if trading is None:
                trading = (
                    trading_client_factory(route.marketplace_id, token_provider)
                    if trading_client_factory is not None
                    else _build_trading_client(shop_id, route.marketplace_id, token_provider)
                )
                clients[route.marketplace_id] = trading
            trading.set_listing_sku_for_inventory_migration(route.ebay_id, sku)
            updated = replace(route, sku=sku)
            save_trading_listing_route(updated, database=database)
            prepared.append(updated)
        except Exception as exc:
            failures.append(f"{route.ebay_id}: SKU preparation failed: {exc}")
    return tuple(prepared), tuple(failures)


def _build_trading_client(shop_id: int, marketplace_id: str, token_provider) -> EbayClient:
    from projects.seller_workspace.services.ebay.service import get_ebay_marketplace_site_id

    return EbayClient(
        load_ebay_config(shop_id, get_ebay_marketplace_site_id(marketplace_id)),
        token_provider=token_provider,
    )


def _migration_identity(response: dict) -> tuple[str, str]:
    sku = str(response.get("sku") or "").strip()
    offer_id = str(response.get("offerId") or "").strip()
    items = response.get("inventoryItems")
    if isinstance(items, list) and len(items) == 1 and isinstance(items[0], dict):
        sku = str(items[0].get("sku") or sku).strip()
        offer_id = str(items[0].get("offerId") or offer_id).strip()
    return sku, offer_id
