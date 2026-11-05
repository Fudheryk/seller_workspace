import sqlite3

import pytest

from projects.seller_workspace.services.ebay.listing.models import ListingContractError
from projects.seller_workspace.services.ebay.listing.schema import initialize_shop_publication_settings_schema
from projects.seller_workspace.services.ebay.listing.shop_settings import (
    ShopIntegrationSettings,
    get_shop_integration_settings,
    save_shop_integration_settings,
)
from projects.seller_workspace.tests.sqlite_test_support import ensure_core_parent_tables


def database(tmp_path):
    path = tmp_path / "database.db"
    initialize_shop_publication_settings_schema(database=path, backup_dir=tmp_path / "backups")
    ensure_core_parent_tables(path, shop_ids=(11,))
    ensure_core_parent_tables(path, shop_ids=(11,))
    return path


def test_missing_shop_integration_is_not_validated(tmp_path):
    assert get_shop_integration_settings(11, database=database(tmp_path)) == (
        ShopIntegrationSettings(shop_id=11)
    )


def test_shop_integration_validation_can_be_enabled_and_disabled(tmp_path):
    path = database(tmp_path)
    enabled = save_shop_integration_settings(
        ShopIntegrationSettings(shop_id=11, integration_validated=True), database=path
    )
    assert enabled.integration_validated is True
    assert enabled.integration_validated_at is not None

    disabled = save_shop_integration_settings(ShopIntegrationSettings(shop_id=11), database=path)
    assert disabled == ShopIntegrationSettings(shop_id=11)


def test_saving_integration_clears_removed_legacy_publication_switches(tmp_path):
    path = database(tmp_path)
    with sqlite3.connect(path) as conn:
        conn.execute(
            """INSERT INTO ebayListingShopSettings
                   (shopId, integrationValidated, publicationEnabled, automaticPublicationEnabled)
               VALUES (11, 1, 1, 1)"""
        )
    save_shop_integration_settings(
        ShopIntegrationSettings(shop_id=11, integration_validated=True), database=path
    )
    with sqlite3.connect(path) as conn:
        assert conn.execute(
            "SELECT publicationEnabled, automaticPublicationEnabled FROM ebayListingShopSettings WHERE shopId=11"
        ).fetchone() == (0, 0)


def test_shop_integration_rejects_invalid_shop_id(tmp_path):
    with pytest.raises(ListingContractError, match="greater than zero"):
        save_shop_integration_settings(ShopIntegrationSettings(shop_id=0), database=database(tmp_path))
