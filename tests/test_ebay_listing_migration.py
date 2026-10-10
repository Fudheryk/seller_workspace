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
