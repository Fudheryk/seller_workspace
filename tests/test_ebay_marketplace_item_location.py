import sqlite3
from types import SimpleNamespace

import pytest

import projects.seller_workspace.services.ebay.listing.item_location as locations
from projects.seller_workspace.services.ebay.accounts import initialize_ebay_account_tables
from projects.seller_workspace.services.ebay.listing.models import ListingContractError
from projects.seller_workspace.services.ebay.listing.schema import SELLER_MARKETPLACE_CONFIG_SCHEMA
from projects.seller_workspace.services.ebay.listing.seller_config import (
    SellerMarketplaceConfig,
    get_seller_marketplace_config,
    save_seller_marketplace_config,
)


class InventoryClient:
    def __init__(self, existing=None):
        self.existing = existing
        self.calls = []

    def get_inventory_location(self, key, marketplace):
        self.calls.append(("get", key, marketplace))
        return self.existing

    def create_inventory_location(self, key, payload, marketplace):
        self.calls.append(("create", key, payload, marketplace))

    def update_inventory_location(self, key, payload, marketplace):
        self.calls.append(("update", key, payload, marketplace))


def database(tmp_path):
    path = tmp_path / "location.db"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE shops (id INTEGER PRIMARY KEY)")
        conn.execute("INSERT INTO shops VALUES (1)")
    initialize_ebay_account_tables(str(path))
    with sqlite3.connect(path) as conn:
        conn.executescript(SELLER_MARKETPLACE_CONFIG_SCHEMA)
        conn.execute(
            """INSERT INTO ebayAccounts (
                id, environment, identityHash, refreshTokenEncrypted, scopes
            ) VALUES (7, 'production', 'hash', 'token', 'scope')"""
        )
        conn.execute(
            """INSERT INTO shopEbayAccounts (
                shopId, ebayAccountId, marketplaceId, siteId, enabled, updateMode,
                maxUpdatesPerRun, maxPriceChangePercent, allowZeroQuantity
            ) VALUES (1, 7, 'EBAY_FR', 71, 1, 'api', 10, 20, 1)"""
        )
    save_seller_marketplace_config(
        SellerMarketplaceConfig(7, "EBAY_FR", "pay", "ship", "return", "old", True),
        database=path,
    )
    return path


def input_address(**changes):
    value = {
        "name": "Entrepôt France",
        "addressLine1": "1 rue Test",
        "city": "Paris",
        "postalCode": "75001",
        "country": "fr",
    }
    value.update(changes)
    return value


def test_configure_creates_stable_marketplace_location_and_binds_seller_config(tmp_path):
    path = database(tmp_path)
    client = InventoryClient()

    saved = locations.configure_marketplace_item_location(
        1, "EBAY_FR", input_address(), database=path, client=client, now=123
    )

    assert saved.merchant_location_key == "w3line_7_ebay_fr"
    assert saved.country == "FR"
    assert saved.last_synced_at == 123
    assert client.calls[1][0] == "create"
    assert client.calls[1][2]["location"]["address"]["postalCode"] == "75001"
    assert get_seller_marketplace_config(7, "EBAY_FR", database=path).inventory_location_key == saved.merchant_location_key


def test_configure_updates_existing_location_without_changing_key(tmp_path):
    path = database(tmp_path)
    first = InventoryClient()
    locations.configure_marketplace_item_location(
        1, "EBAY_FR", input_address(), database=path, client=first
    )
    client = InventoryClient(existing={"merchantLocationKey": "w3line_7_ebay_fr"})

    saved = locations.configure_marketplace_item_location(
        1, "EBAY_FR", input_address(city="Lyon", postalCode="69001"),
        database=path, client=client
    )

    assert saved.merchant_location_key == "w3line_7_ebay_fr"
    assert client.calls[1][0] == "update"
    assert client.calls[1][2]["location"]["address"]["city"] == "Lyon"


def test_import_existing_location_is_read_only_and_persists_ebay_address(tmp_path):
    path = database(tmp_path)
    client = InventoryClient(existing={
        "merchantLocationKey": "uk-main",
        "name": "UK warehouse",
        "location": {
            "address": {
                "addressLine1": "1 Test Street",
                "city": "London",
                "postalCode": "SW1A 1AA",
                "country": "GB",
            }
        },
    })

    saved = locations.import_existing_marketplace_item_location(
        1, "EBAY_FR", "uk-main", database=path, client=client, now=456
    )

    assert saved.merchant_location_key == "uk-main"
    assert saved.address_line1 == "1 Test Street"
    assert saved.country == "GB"
    assert saved.last_synced_at == 456
    assert client.calls == [("get", "uk-main", "EBAY_FR")]


def test_ensure_reuses_recent_location_without_remote_write(tmp_path, monkeypatch):
    path = database(tmp_path)
    locations.configure_marketplace_item_location(
        1, "EBAY_FR", input_address(), database=path, client=InventoryClient(), now=100
    )
    monkeypatch.setattr(locations.time, "time", lambda: 101)
    client = InventoryClient(existing={"merchantLocationKey": "w3line_7_ebay_fr"})

    saved = locations.ensure_marketplace_item_location(
        1, "EBAY_FR", database=path, client=client
    )

    assert saved.last_synced_at == 100
    assert client.calls == []


def test_location_sync_timestamp_does_not_mark_configuration_as_changed(tmp_path):
    path = database(tmp_path)
    locations.configure_marketplace_item_location(
        1, "EBAY_FR", input_address(), database=path, client=InventoryClient(), now=100
    )
    with sqlite3.connect(path) as conn:
        conn.execute(
            "UPDATE ebayMarketplaceItemLocations SET updated=55 WHERE ebayAccountId=7"
        )
    locations.configure_marketplace_item_location(
        1, "EBAY_FR", input_address(), database=path,
        client=InventoryClient(existing={"merchantLocationKey": "w3line_7_ebay_fr"}),
        now=200,
    )

    with sqlite3.connect(path) as conn:
        updated, last_synced = conn.execute(
            "SELECT updated, lastSyncedAt FROM ebayMarketplaceItemLocations WHERE ebayAccountId=7"
        ).fetchone()
    assert updated == 55
    assert last_synced == 200


def test_location_requires_complete_address_and_iso_country():
    with pytest.raises(ListingContractError, match="postal_code"):
        locations.build_marketplace_item_location(
            7, "EBAY_DE", input_address(postalCode="")
        )
    with pytest.raises(ListingContractError, match="two-letter"):
        locations.build_marketplace_item_location(
            7, "EBAY_DE", input_address(country="Germany")
        )


def test_same_owner_fr_template_is_copied_with_a_new_account_key(tmp_path):
    path = database(tmp_path)
    with sqlite3.connect(path) as conn:
        conn.executescript("""
            INSERT INTO shops VALUES (2);
            INSERT INTO ebayAccounts (
                id, environment, identityHash, refreshTokenEncrypted, scopes
            ) VALUES (8, 'production', 'target-hash', 'token', 'scope');
            INSERT INTO shopEbayAccounts (
                shopId, ebayAccountId, marketplaceId, siteId, enabled, updateMode,
                maxUpdatesPerRun, maxPriceChangePercent, allowZeroQuantity
            ) VALUES (2, 8, 'EBAY_FR', 71, 0, 'dry_run', 1, 20, 0);
            CREATE TABLE webUserShops (
                userId INTEGER NOT NULL, shopId INTEGER NOT NULL,
                PRIMARY KEY(userId, shopId)
            );
            INSERT INTO webUserShops VALUES (1, 1), (1, 2);
        """)
    locations.configure_marketplace_item_location(
        1, "EBAY_FR", input_address(), database=path,
        client=InventoryClient(), now=100,
    )
    client = InventoryClient()

    copied = locations.configure_marketplace_item_location_from_shared_template(
        2, "EBAY_FR", database=path, client=client, now=200,
    )

    assert copied is not None
    assert copied.ebay_account_id == 8
    assert copied.merchant_location_key == "w3line_8_ebay_fr"
    assert copied.address_line1 == "1 rue Test"
    assert copied.last_synced_at == 200
    assert client.calls[1][0] == "create"
    assert locations.configure_marketplace_item_location_from_shared_template(
        2, "EBAY_FR", database=path, client=client, now=300,
    ) is None
