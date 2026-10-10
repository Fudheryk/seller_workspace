import sqlite3

import pytest

from projects.seller_workspace.services.ebay.client import EbayConfigurationError
from projects.seller_workspace.services.ebay.discovered_listings import DISCOVERED_LISTINGS_SCHEMA, get_discovered_listing
from projects.seller_workspace.services.ebay.listing_protection import (
    POLICY_VIOLATION,
    REMOTE_ENDED,
    assert_listings_writable,
    ensure_protected_listings_are_discoverable,
    get_listing_protection,
    isolate_missing_listings_after_discovery,
    protect_listing,
)


def _database(tmp_path):
    database = tmp_path / "listing-protection.db"
    with sqlite3.connect(database) as conn:
        conn.executescript(
            """
            CREATE TABLE shops (id INTEGER PRIMARY KEY);
            CREATE TABLE listings (
                shopId INTEGER, productId INTEGER, ebayId TEXT, updated INTEGER
            );
            CREATE TABLE ebayShopEnrollmentDiscovery (
                shopId INTEGER PRIMARY KEY, status TEXT, lastCompletedAt INTEGER
            );
            INSERT INTO shops VALUES (1);
            """
            + DISCOVERED_LISTINGS_SCHEMA
        )
    return database


def test_missing_historical_listing_is_isolated_after_successful_discovery(tmp_path):
    database = _database(tmp_path)
    with sqlite3.connect(database) as conn:
        conn.executescript(
            """
            INSERT INTO listings VALUES (1, 10, '111', 100);
            INSERT INTO listings VALUES (1, 20, '222', 100);
            INSERT INTO listings VALUES (1, 30, '333', 600);
            INSERT INTO ebayShopEnrollmentDiscovery VALUES (1, 'success', 500);
            INSERT INTO ebayDiscoveredListings (
                shopId, ebayId, marketplaceId, remoteState, productId, linkStatus
            ) VALUES (1, '111', 'EBAY_FR', 'active', 10, 'linked');
            """
        )

    isolated = isolate_missing_listings_after_discovery(1, database=database)

    assert isolated == 1
    assert get_listing_protection(1, "111", database=database) is None
    assert get_listing_protection(1, "222", database=database).reason == REMOTE_ENDED
    assert get_listing_protection(1, "333", database=database) is None


def test_policy_violation_cannot_be_downgraded_by_a_later_missing_audit(tmp_path):
    database = _database(tmp_path)
    protect_listing(
        1,
        "111",
        POLICY_VIOLATION,
        source="operator",
        details={"message": "Removed by eBay"},
        database=database,
    )

    protect_listing(
        1,
        "111",
        REMOTE_ENDED,
        source="audit",
        database=database,
    )

    protection = get_listing_protection(1, "111", database=database)
    assert protection.reason == POLICY_VIOLATION
    assert protection.source == "operator"
    assert protection.details == {"message": "Removed by eBay"}


def test_protected_or_non_active_listing_is_blocked_at_the_write_boundary(tmp_path):
    database = _database(tmp_path)
    with sqlite3.connect(database) as conn:
        conn.executescript(
            """
            INSERT INTO ebayDiscoveredListings (
                shopId, ebayId, marketplaceId, remoteState, linkStatus
            ) VALUES
                (1, '111', 'EBAY_FR', 'active', 'linked'),
                (1, '222', 'EBAY_FR', 'ended', 'linked');
            """
        )
    protect_listing(1, "333", POLICY_VIOLATION, source="operator", database=database)

    assert_listings_writable(1, ["111"], database=database)
    with pytest.raises(EbayConfigurationError, match="222"):
        assert_listings_writable(1, ["222"], database=database)
    with pytest.raises(EbayConfigurationError, match="333"):
        assert_listings_writable(1, ["333"], database=database)

    with sqlite3.connect(database) as conn:
        conn.execute(
            "INSERT INTO ebayShopEnrollmentDiscovery VALUES (1, 'success', 500)"
        )
    with pytest.raises(EbayConfigurationError, match="444"):
        assert_listings_writable(1, ["444"], database=database)


def test_policy_protection_without_a_local_row_becomes_a_discovered_issue(tmp_path):
    database = _database(tmp_path)
    with sqlite3.connect(database) as conn:
        conn.executescript(
            """
            CREATE TABLE platforms (id INTEGER PRIMARY KEY, domain TEXT);
            INSERT INTO platforms VALUES (11, 'ebay.fr');
            ALTER TABLE shops ADD COLUMN platformId INTEGER;
            UPDATE shops SET platformId=11;
            """
        )
    protect_listing(
        1,
        "395678371744",
        POLICY_VIOLATION,
        source="trading_api_get_item",
        details={"policyText": "Pesticides policy"},
        database=database,
    )

    assert ensure_protected_listings_are_discoverable(1, database=database) == 1
    listing = get_discovered_listing(1, "395678371744", database=database)
    assert listing.remote_state == "ended"
    assert listing.link_status == "untracked"
    assert listing.marketplace_id == "EBAY_FR"
    assert ensure_protected_listings_are_discoverable(1, database=database) == 0
