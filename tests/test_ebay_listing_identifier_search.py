import sqlite3

import pytest

from projects.seller_workspace.services.ebay.discovered_listings import DiscoveredListingError
from projects.seller_workspace.services.ebay.listing_identifier_search import (
    normalize_listing_identifiers,
    resolve_shop_listing_identifiers,
)


def _database(tmp_path):
    database = tmp_path / "identifiers.db"
    with sqlite3.connect(database) as conn:
        conn.executescript(
            """
            CREATE TABLE ebayDiscoveredListings (
                shopId INTEGER, ebayId TEXT, sku TEXT, productId INTEGER,
                remoteState TEXT
            );
            CREATE TABLE listings (shopId INTEGER, ebayId TEXT, productId INTEGER);
            CREATE TABLE products (id INTEGER, reference TEXT, url TEXT);
            CREATE TABLE ebaySkuIdentities (
                shopId INTEGER, ebayId TEXT, canonicalSku TEXT, remoteSku TEXT
            );
            INSERT INTO ebayDiscoveredListings VALUES
                (1, '398111111111', 'REMOTE-ONE', 10, 'active'),
                (1, '398222222222', 'REMOTE-TWO', 20, 'active'),
                (2, '398999999999', 'SHOP-TWO', 90, 'active'),
                (1, '398333333333', 'ENDED', 30, 'ended');
            INSERT INTO listings VALUES
                (1, '398111111111', 10), (1, '398222222222', 20),
                (2, '398999999999', 90);
            INSERT INTO products VALUES
                (10, 'PVD000010', 'https://www.vevor.de/example-p_010966491989'),
                (20, 'PAU000020', 'https://www.amazon.co.uk/dp/B0ABC12345'),
                (90, 'OTHER-SHOP', 'https://www.vevor.de/example-p_010000000090');
            INSERT INTO ebaySkuIdentities VALUES
                (1, '398111111111', 'W3I-CANONICAL-ONE', 'LEGACY-ONE'),
                (1, '398222222222', 'W3I-CANONICAL-TWO', 'LEGACY-TWO');
            """
        )
    return database


def test_resolves_all_supported_aliases_inside_the_requested_shop(tmp_path):
    matches = resolve_shop_listing_identifiers(
        1,
        [
            "398111111111", "REMOTE-ONE", "W3I-CANONICAL-ONE",
            "PVD000010", "10", "010966491989", "B0ABC12345",
            "SHOP-TWO", "unknown",
        ],
        database=_database(tmp_path),
    )

    by_identifier = {match["identifier"]: match for match in matches}
    for identifier in (
        "398111111111", "REMOTE-ONE", "W3I-CANONICAL-ONE",
        "PVD000010", "10", "010966491989", "B0ABC12345",
    ):
        assert by_identifier[identifier]["exists"] is True
        assert by_identifier[identifier]["itemIds"]
    assert by_identifier["SHOP-TWO"] == {
        "identifier": "SHOP-TWO", "exists": False, "itemIds": []
    }
    assert by_identifier["unknown"]["exists"] is False


def test_identifier_contract_deduplicates_and_limits_input():
    assert normalize_listing_identifiers([" SKU-1 ", "sku-1", "SKU-2"]) == [
        "SKU-1", "SKU-2"
    ]
    with pytest.raises(DiscoveredListingError):
        normalize_listing_identifiers([])
    with pytest.raises(DiscoveredListingError):
        normalize_listing_identifiers(["1"] * 201)
