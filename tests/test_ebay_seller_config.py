import sqlite3
from types import SimpleNamespace

import pytest

from projects.seller_workspace.services.ebay.listing.models import ListingContractError
from projects.seller_workspace.services.ebay.listing.schema import initialize_seller_marketplace_config_schema
from projects.seller_workspace.services.ebay.listing.seller_config import (
    SellerMarketplaceConfig,
    get_enabled_seller_marketplace_configs,
    get_seller_marketplace_config,
    inherit_seller_marketplace_config,
    save_seller_marketplace_config,
)
from projects.seller_workspace.services.ebay.listing.readiness import NamedEbayResource


def config(**changes):
    values = {
        "ebay_account_id": 7,
        "marketplace_id": "EBAY_FR",
        "payment_policy_id": "pay-1",
        "fulfillment_policy_id": "ship-1",
        "return_policy_id": "return-1",
        "inventory_location_key": "warehouse-1",
        "enabled": False,
    }
    values.update(changes)
    return SellerMarketplaceConfig(**values)


def prepare_database(tmp_path):
    database = tmp_path / "database.db"
    with sqlite3.connect(database) as conn:
        conn.execute("CREATE TABLE ebayAccounts (id INTEGER PRIMARY KEY)")
        conn.execute("INSERT INTO ebayAccounts (id) VALUES (7)")
    initialize_seller_marketplace_config_schema(
        database=database,
        backup_dir=tmp_path / "backups",
    )
    return database


def test_seller_config_round_trip_and_update(tmp_path):
    database = prepare_database(tmp_path)

    save_seller_marketplace_config(config(), database=database)
    assert get_seller_marketplace_config(7, "EBAY_FR", database=database) == config()

    updated = config(payment_policy_id="pay-2", enabled=True)
    save_seller_marketplace_config(updated, database=database)

    assert get_seller_marketplace_config(7, "EBAY_FR", database=database) == updated
    assert get_seller_marketplace_config(7, "EBAY_DE", database=database) is None


def test_seller_config_persists_return_policy_fallback(tmp_path):
    database = prepare_database(tmp_path)
    expected = config(
        enabled=True, fallback_return_policy_id="return-seller-paid"
    )

    save_seller_marketplace_config(expected, database=database)

    assert get_seller_marketplace_config(7, "EBAY_FR", database=database) == expected


def test_seller_config_adds_fallback_column_to_existing_table_without_data_loss(tmp_path):
    database = tmp_path / "legacy.db"
    with sqlite3.connect(database) as conn:
        conn.executescript(
            """
            CREATE TABLE ebaySellerMarketplaceConfigs (
                ebayAccountId INTEGER NOT NULL, marketplaceId TEXT NOT NULL,
                paymentPolicyId TEXT NOT NULL, fulfillmentPolicyId TEXT NOT NULL,
                returnPolicyId TEXT NOT NULL, inventoryLocationKey TEXT NOT NULL,
                enabled INTEGER NOT NULL DEFAULT 0, created INTEGER NOT NULL DEFAULT 0,
                updated INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (ebayAccountId, marketplaceId)
            );
            INSERT INTO ebaySellerMarketplaceConfigs VALUES
                (7, 'EBAY_FR', 'pay', 'ship', 'return', 'warehouse', 1, 1, 1);
            """
        )

    stored = get_seller_marketplace_config(7, "EBAY_FR", database=database)

    assert stored is not None
    assert stored.return_policy_id == "return"
    assert stored.fallback_return_policy_id == ""


def test_seller_config_rejects_incomplete_values_before_write(tmp_path):
    database = prepare_database(tmp_path)

    with pytest.raises(ListingContractError, match="payment_policy_id"):
        save_seller_marketplace_config(config(payment_policy_id="  "), database=database)

    assert get_seller_marketplace_config(7, "EBAY_FR", database=database) is None


def _readiness(marketplace, *, payment, fulfillment, returns):
    return SimpleNamespace(
        marketplace_id=marketplace,
        ready=True,
        missing=(),
        payment_policies=tuple(payment),
        fulfillment_policies=tuple(fulfillment),
        return_policies=tuple(returns),
        inventory_locations=(NamedEbayResource("warehouse-1", "Warehouse", "ENABLED"),),
    )


def test_inherits_equivalent_named_policies_without_copying_marketplace_ids(tmp_path):
    database = prepare_database(tmp_path)
    source = config(enabled=True)
    save_seller_marketplace_config(source, database=database)
    source_readiness = _readiness(
        "EBAY_FR",
        payment=[NamedEbayResource("pay-1", "Shop payment")],
        fulfillment=[NamedEbayResource("ship-1", "Shop shipping")],
        returns=[NamedEbayResource("return-1", "Shop returns")],
    )
    target_readiness = _readiness(
        "EBAY_DE",
        payment=[NamedEbayResource("pay-de", "Shop payment")],
        fulfillment=[NamedEbayResource("ship-de", "Shop shipping")],
        returns=[NamedEbayResource("return-de", "Shop returns")],
    )

    inherited = inherit_seller_marketplace_config(
        7, "EBAY_DE", source, source_readiness, target_readiness, database=database
    )

    assert inherited == SellerMarketplaceConfig(
        7, "EBAY_DE", "pay-de", "ship-de", "return-de", "warehouse-1", True
    )
    assert get_seller_marketplace_config(7, "EBAY_DE", database=database) == inherited
    assert get_enabled_seller_marketplace_configs(7, database=database) == (
        inherited,
        source,
    )


def test_inheritance_uses_single_localized_target_policy(tmp_path):
    database = prepare_database(tmp_path)
    source = config(enabled=True)
    source_readiness = _readiness(
        "EBAY_FR",
        payment=[NamedEbayResource("pay-1", "Shop payment")],
        fulfillment=[NamedEbayResource("ship-1", "Shop shipping")],
        returns=[NamedEbayResource("return-1", "Shop returns")],
    )
    target_readiness = _readiness(
        "EBAY_GB",
        payment=[NamedEbayResource("pay-gb", "Different payment")],
        fulfillment=[NamedEbayResource("ship-gb", "Shop shipping")],
        returns=[NamedEbayResource("return-gb", "Shop returns")],
    )

    inherited = inherit_seller_marketplace_config(
        7, "EBAY_GB", source, source_readiness, target_readiness, database=database
    )

    assert inherited.payment_policy_id == "pay-gb"
