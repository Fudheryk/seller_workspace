from types import SimpleNamespace

from projects.seller_workspace.services.ebay.listing.optimization_campaign import (
    create_optimization_campaign,
)
from projects.seller_workspace.services.ebay.listing.optimization_source import (
    synchronize_shop_optimization_source,
)
from projects.seller_workspace.services.ebay.client import EbayApiError


def test_grouped_synchronization_uses_seller_list_without_getitem_fallback(
    tmp_path, monkeypatch
):
    database = tmp_path / "source.db"
    base = SimpleNamespace(
        ebay_id="123456789012",
        marketplace_id="EBAY_FR",
        sku="SKU-1",
        db_category_id="123",
        db_category_name="Outils",
    )
    live = SimpleNamespace(
        item_id=base.ebay_id,
        marketplace_id="EBAY_FR",
        sku="SKU-1",
        title="VEVOR Outil atelier",
        description_html="<p>Description</p>",
        category_id="123",
        category_name="Outils",
        aspects=(("Marque", "VEVOR"),),
    )

    class Trading:
        def __init__(self, *args, **kwargs):
            pass

        def get_active_listing_contents(self, **kwargs):
            return (live,)

        def get_listing_content(self, ebay_id):
            raise AssertionError("GetItem fallback must not be used")

    class Inventory:
        def __init__(self, *args, **kwargs):
            pass

        def get_inventory_items(self, marketplace_id):
            return ()

    module = "projects.seller_workspace.services.ebay.listing.optimization_source"
    monkeypatch.setattr(f"{module}.load_shop_listings", lambda *args, **kwargs: [base])
    monkeypatch.setattr(f"{module}.EbayClient", Trading)
    monkeypatch.setattr(f"{module}.EbayInventoryClient", Inventory)
    monkeypatch.setattr(f"{module}.load_ebay_config", lambda *args, **kwargs: object())
    monkeypatch.setattr(f"{module}.get_valid_access_token", lambda *args, **kwargs: "token")

    result = synchronize_shop_optimization_source(1, database=database)
    campaign = create_optimization_campaign(1, "model", database=database)

    assert result["getItemFallbackCount"] == 0
    assert result["listingCount"] == 1
    assert campaign["totalListings"] == 1


def test_grouped_synchronization_skips_policy_removed_fallback_listing(
    tmp_path, monkeypatch
):
    database = tmp_path / "source.db"
    bases = [
        SimpleNamespace(
            ebay_id="123456789012",
            marketplace_id="EBAY_FR",
            sku="SKU-1",
            db_category_id="123",
            db_category_name="Outils",
        ),
        SimpleNamespace(
            ebay_id="987654321098",
            marketplace_id="EBAY_FR",
            sku="SKU-2",
            db_category_id="456",
            db_category_name="Maison",
        ),
    ]
    live = SimpleNamespace(
        item_id=bases[0].ebay_id,
        marketplace_id="EBAY_FR",
        sku="SKU-1",
        title="VEVOR Outil atelier",
        description_html="<p>Description</p>",
        category_id="123",
        category_name="Outils",
        aspects=(("Marque", "VEVOR"),),
    )

    class Trading:
        def __init__(self, *args, **kwargs):
            pass

        def get_active_listing_contents(self, **kwargs):
            return (live,)

        def get_listing_content(self, ebay_id):
            raise EbayApiError(
                "21920397: This listing was removed because it was reported by "
                "the intellectual property rights owner."
            )

    class Inventory:
        def __init__(self, *args, **kwargs):
            pass

        def get_inventory_items(self, marketplace_id):
            return ()

    module = "projects.seller_workspace.services.ebay.listing.optimization_source"
    monkeypatch.setattr(f"{module}.load_shop_listings", lambda *args, **kwargs: bases)
    monkeypatch.setattr(f"{module}.EbayClient", Trading)
    monkeypatch.setattr(f"{module}.EbayInventoryClient", Inventory)
    monkeypatch.setattr(f"{module}.load_ebay_config", lambda *args, **kwargs: object())
    monkeypatch.setattr(f"{module}.get_valid_access_token", lambda *args, **kwargs: "token")

    result = synchronize_shop_optimization_source(1, database=database)

    assert result["listingCount"] == 1
    assert result["getItemFallbackCount"] == 0
    assert result["skippedListingCount"] == 1
    assert result["skippedListings"][0]["ebayId"] == "987654321098"
