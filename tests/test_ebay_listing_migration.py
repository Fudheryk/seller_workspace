from types import SimpleNamespace

import pytest

import projects.seller_workspace.services.ebay.listing_migration as migration
from projects.seller_workspace.services.ebay.listing.models import ListingContractError
from projects.seller_workspace.services.ebay.listing_routes import EbayListingRoute


def test_migration_persists_only_successful_ebay_responses(monkeypatch):
    routes = (
        EbayListingRoute(1, "111", 7, "EBAY_DE", "trading"),
        EbayListingRoute(1, "222", 7, "EBAY_DE", "trading"),
    )
    saved = []
    monkeypatch.setattr(migration, "get_shop_listing_routes", lambda *args, **kwargs: routes)
    monkeypatch.setattr(
        migration, "get_shop_connection", lambda *args, **kwargs: SimpleNamespace(account_id=7, enabled=True)
    )
    monkeypatch.setattr(
        migration, "save_inventory_listing_route", lambda route, **kwargs: saved.append(route)
    )

    class Client:
        def bulk_migrate_listings(self, ids, marketplace):
            assert ids == ["111", "222"]
            assert marketplace == "EBAY_DE"
            return {"responses": [
                {"listingId": "111", "statusCode": 200,
                 "inventoryItems": [{"sku": "sku-1", "offerId": "offer-1"}]},
                {"listingId": "222", "statusCode": 400,
                 "errors": [{"message": "SKU required"}]},
            ]}

    result = migration.migrate_shop_trading_listings(
        1, execute=True, database=":memory:", client=Client()
    )
    assert result.migrated == 1
    assert len(result.failed) == 1
    assert (saved[0].api_model, saved[0].sku, saved[0].offer_id) == (
        "inventory", "sku-1", "offer-1"
    )


def test_migration_can_preview_and_execute_one_selected_listing(monkeypatch):
    routes = (
        EbayListingRoute(1, "111", 7, "EBAY_DE", "trading"),
        EbayListingRoute(1, "222", 7, "EBAY_DE", "trading"),
    )
    monkeypatch.setattr(migration, "get_shop_listing_routes", lambda *args, **kwargs: routes)
    monkeypatch.setattr(
        migration, "get_shop_connection", lambda *args, **kwargs: SimpleNamespace(account_id=7)
    )
    saved = []
    monkeypatch.setattr(
        migration, "save_inventory_listing_route", lambda route, **kwargs: saved.append(route)
    )

    class Client:
        def bulk_migrate_listings(self, ids, marketplace):
            assert ids == ["222"]
            assert marketplace == "EBAY_DE"
            return {"responses": [{
                "listingId": "222", "statusCode": 200,
                "inventoryItems": [{"sku": "sku-222", "offerId": "offer-222"}],
            }]}

    preview = migration.migrate_shop_trading_listings(
        1, listing_ids=["222"], database=":memory:"
    )
    assert preview.candidate_listing_ids == ("222",)
    assert preview.attempted == 1

    result = migration.migrate_shop_trading_listings(
        1, execute=True, listing_ids=["222"], database=":memory:", client=Client()
    )
    assert (result.attempted, result.migrated, result.failed) == (1, 1, ())
    assert saved[0].ebay_id == "222"


def test_migration_rejects_unknown_or_non_trading_selected_listing(monkeypatch):
    monkeypatch.setattr(
        migration,
        "get_shop_listing_routes",
        lambda *args, **kwargs: (
            EbayListingRoute(1, "111", 7, "EBAY_DE", "trading"),
        ),
    )

    with pytest.raises(ListingContractError, match="candidate.*not found"):
        migration.migrate_shop_trading_listings(
            1, listing_ids=["999"], database=":memory:"
        )


def test_migration_prepares_missing_sku_before_inventory_migration(monkeypatch):
    route = EbayListingRoute(15, "377673779312", 3, "EBAY_FR", "trading")
    monkeypatch.setattr(
        migration, "get_valid_access_token", lambda *args, **kwargs: "access-token"
    )
    monkeypatch.setattr(migration, "get_shop_listing_routes", lambda *args, **kwargs: (route,))
    monkeypatch.setattr(
        migration, "get_shop_connection", lambda *args, **kwargs: SimpleNamespace(account_id=3)
    )
    monkeypatch.setattr(
        migration, "get_canonical_skus",
        lambda *args, **kwargs: {"377673779312": "SW-CANONICAL"},
    )
    trading_saved = []
    inventory_saved = []
    monkeypatch.setattr(
        migration, "save_trading_listing_route", lambda value, **kwargs: trading_saved.append(value)
    )
    monkeypatch.setattr(
        migration, "save_inventory_listing_route", lambda value, **kwargs: inventory_saved.append(value)
    )

    class TradingClient:
        def set_listing_sku_for_inventory_migration(self, item_id, sku):
            assert (item_id, sku) == ("377673779312", "SW-CANONICAL")

    class InventoryClient:
        def bulk_migrate_listings(self, ids, marketplace):
            assert ids == ["377673779312"]
            assert marketplace == "EBAY_FR"
            return {"responses": [{
                "listingId": ids[0], "statusCode": 200,
                "inventoryItems": [{"sku": "SW-CANONICAL", "offerId": "offer-15"}],
            }]}

    result = migration.migrate_shop_trading_listings(
        15,
        execute=True,
        database=":memory:",
        client=InventoryClient(),
        trading_client_factory=lambda marketplace, token: (
            token(force_refresh=True) and TradingClient()
        ),
    )

    assert result.migrated == 1
    assert result.failed == ()
    assert trading_saved[0].sku == "SW-CANONICAL"
    assert inventory_saved[0].sku == "SW-CANONICAL"


def test_migration_isolates_sku_preparation_failure(monkeypatch):
    routes = (
        EbayListingRoute(15, "111", 3, "EBAY_FR", "trading"),
        EbayListingRoute(15, "222", 3, "EBAY_FR", "trading"),
    )
    monkeypatch.setattr(migration, "get_shop_listing_routes", lambda *args, **kwargs: routes)
    monkeypatch.setattr(
        migration, "get_shop_connection", lambda *args, **kwargs: SimpleNamespace(account_id=3)
    )
    monkeypatch.setattr(
        migration, "get_canonical_skus", lambda *args, **kwargs: {"111": "SKU-111", "222": "SKU-222"}
    )
    monkeypatch.setattr(migration, "save_trading_listing_route", lambda *args, **kwargs: None)
    monkeypatch.setattr(migration, "save_inventory_listing_route", lambda *args, **kwargs: None)

    class TradingClient:
        def set_listing_sku_for_inventory_migration(self, item_id, sku):
            if item_id == "111":
                raise RuntimeError("remote refusal")

    class InventoryClient:
        def bulk_migrate_listings(self, ids, marketplace):
            assert ids == ["222"]
            return {"responses": [{
                "listingId": "222", "statusCode": 200,
                "inventoryItems": [{"sku": "SKU-222", "offerId": "offer-222"}],
            }]}

    result = migration.migrate_shop_trading_listings(
        15,
        execute=True,
        database=":memory:",
        client=InventoryClient(),
        trading_client_factory=lambda marketplace, token: TradingClient(),
    )

    assert result.attempted == 2
    assert result.migrated == 1
    assert len(result.failed) == 1
    assert result.failed[0].startswith("111: SKU preparation failed")


def test_migration_reports_inventory_batch_failure_without_crashing(monkeypatch):
    routes = (
        EbayListingRoute(15, "111", 3, "EBAY_FR", "trading", sku="SKU-111"),
        EbayListingRoute(15, "222", 3, "EBAY_FR", "trading", sku="SKU-222"),
    )
    monkeypatch.setattr(migration, "get_shop_listing_routes", lambda *args, **kwargs: routes)
    monkeypatch.setattr(
        migration, "get_shop_connection", lambda *args, **kwargs: SimpleNamespace(account_id=3)
    )

    class InventoryClient:
        def bulk_migrate_listings(self, ids, marketplace):
            raise RuntimeError("eBay HTTP 500")

    result = migration.migrate_shop_trading_listings(
        15, execute=True, database=":memory:", client=InventoryClient()
    )

    assert result.attempted == 2
    assert result.migrated == 0
    assert len(result.failed) == 2
    assert all("Inventory migration request failed" in value for value in result.failed)
