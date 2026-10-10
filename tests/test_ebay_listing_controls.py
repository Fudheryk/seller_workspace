import sqlite3

import pytest

from projects.seller_workspace.services.ebay.discovered_listings import (
    DiscoveredListingObservation,
    get_discovered_listing,
    upsert_discovered_listing,
)
from projects.seller_workspace.services.ebay.listing.models import ListingContractError
from projects.seller_workspace.services.ebay.listing_controls import (
    ignore_untracked_listing,
    pause_linked_listing,
    restore_ignored_listing,
    resume_linked_listing,
)
from projects.seller_workspace.services.ebay.listing_protection import get_listing_protection


def _database(tmp_path):
    database = tmp_path / "controls.db"
    with sqlite3.connect(database) as conn:
        conn.executescript(
            """
            CREATE TABLE shops (id INTEGER PRIMARY KEY);
            CREATE TABLE listings (shopId INTEGER, productId INTEGER, ebayId TEXT);
            INSERT INTO shops VALUES (1);
            INSERT INTO listings VALUES (1, 42, '111');
            """
        )
    upsert_discovered_listing(
        DiscoveredListingObservation(1, "EBAY_FR", "111", "api", "Linked", product_id=42),
        database=database,
    )
    upsert_discovered_listing(
        DiscoveredListingObservation(1, "EBAY_FR", "222", "api", "Untracked"),
        database=database,
    )
    return database


def test_operator_can_pause_and_resume_only_its_local_monitoring(tmp_path):
    database = _database(tmp_path)
    pause_linked_listing(1, "111", database=database)
    assert get_listing_protection(1, "111", database=database).reason == "operator_hold"
    resume_linked_listing(1, "111", database=database)
    assert get_listing_protection(1, "111", database=database) is None


def test_untracked_listing_can_be_ignored_without_ebay_write(tmp_path):
    database = _database(tmp_path)
    ignore_untracked_listing(1, "222", database=database)
    assert get_discovered_listing(1, "222", database=database).link_status == "ignored"
    restore_ignored_listing(1, "222", database=database)
    assert get_discovered_listing(1, "222", database=database).link_status == "untracked"
    with pytest.raises(ListingContractError, match="unmonitored"):
        ignore_untracked_listing(1, "111", database=database)
