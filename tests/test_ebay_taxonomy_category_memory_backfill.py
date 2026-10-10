import sqlite3

from projects.seller_workspace.services.ebay.taxonomy.category_memory import TaxonomyCategoryMemory
from projects.seller_workspace.services.ebay.taxonomy.category_memory_backfill import (
    backfill_shop_category_memory,
)


def _database(tmp_path):
    database = tmp_path / "backfill.db"
    with sqlite3.connect(database) as conn:
        conn.executescript(
            """
            CREATE TABLE ebayTaxonomyTrees (
                marketplaceId TEXT PRIMARY KEY,
                categoryTreeId TEXT NOT NULL,
                categoryTreeVersion TEXT NOT NULL,
                checkedAt INTEGER NOT NULL
            );
            CREATE TABLE providers (id INTEGER PRIMARY KEY, label TEXT, letter TEXT);
            CREATE TABLE products (
                id INTEGER PRIMARY KEY, reference TEXT, url TEXT, title TEXT,
                countryId INTEGER, providerId INTEGER, price REAL, quantity INTEGER,
                online INTEGER, created INTEGER, updated INTEGER
            );
            CREATE TABLE ebayDiscoveredListings (
                shopId INTEGER, ebayId TEXT, marketplaceId TEXT, categoryId TEXT,
                remoteState TEXT, productId INTEGER, linkStatus TEXT
            );
            INSERT INTO ebayTaxonomyTrees VALUES ('EBAY_DE', '77', 'v1', 1);
            INSERT INTO providers VALUES (1, 'VEVOR', 'V');
            INSERT INTO products VALUES (
                10, 'PVD000010',
                'https://www.vevor.de/tool-p_010904111138',
                'VEVOR Magnetbohrmaschine 1450 W 40 mm',
                1, 1, 100, 1, 1, 1, 1
            );
            INSERT INTO ebayDiscoveredListings VALUES
                (1, '111', 'EBAY_DE', '71273', 'active', 10, 'linked'),
                (1, '222', 'EBAY_DE', '99999', 'ended', 10, 'linked'),
                (1, '333', 'EBAY_DE', '88888', 'active', 10, 'untracked');
            """
        )
    return database


def test_backfill_learns_only_active_linked_shop_listings(tmp_path):
    database = _database(tmp_path)

    result = backfill_shop_category_memory(1, database=database)
    remembered = TaxonomyCategoryMemory(database).recommend(
        "EBAY_DE",
        "different query",
        source_title="VEVOR Magnetbohrmaschine 1600 W 50 mm",
    )

    assert result.scanned == 1
    assert result.remembered == 1
    assert result.skipped == 0
    assert result.marketplaces == ("EBAY_DE",)
    assert result.categories == 1
    assert remembered is not None
    assert remembered.category_id == "71273"
