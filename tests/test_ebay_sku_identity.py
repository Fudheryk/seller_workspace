import sqlite3

from projects.seller_workspace.services.ebay.listing.publisher import is_canonical_inventory_sku
from projects.seller_workspace.services.ebay.sku_identity import (
    get_canonical_skus,
    get_remote_sku,
    reconcile_shop_sku_identities,
)


def _database(tmp_path):
    database = tmp_path / "sku.db"
    with sqlite3.connect(database) as conn:
        conn.executescript(
            """
            CREATE TABLE listings (
                id INTEGER PRIMARY KEY,
                shopId INTEGER NOT NULL,
                productId INTEGER NOT NULL,
                ebayId TEXT NOT NULL
            );
            CREATE TABLE ebayListingRoutes (
                shopId INTEGER NOT NULL,
                ebayId TEXT NOT NULL,
                sku TEXT,
                PRIMARY KEY (shopId, ebayId)
            );
            INSERT INTO listings VALUES
                (41, 1, 100, '395000000001'),
                (42, 1, 101, '395000000002');
            INSERT INTO ebayListingRoutes VALUES
                (1, '395000000001', 'w3-1-ebay-de-010115347344-13a44be06edb'),
                (1, '395000000002', 'W3I-ABCDEFGHIJKLMNOP');
            """
        )
    return database


def test_reconcile_exposes_one_canonical_format_without_mutating_remote_sku(tmp_path):
    database = _database(tmp_path)

    summary = reconcile_shop_sku_identities(1, database=database)
    canonical = get_canonical_skus(
        1, ("395000000001", "395000000002"), database=database
    )

    assert summary.total == 2
    assert summary.legacy_remote_aliases == 1
    assert summary.canonical_remote == 1
    assert all(is_canonical_inventory_sku(value) for value in canonical.values())
    assert get_remote_sku(1, "395000000001", database=database) == (
        "w3-1-ebay-de-010115347344-13a44be06edb"
    )
    with sqlite3.connect(database) as conn:
        assert conn.execute(
            "SELECT sku FROM ebayListingRoutes WHERE ebayId='395000000001'"
        ).fetchone()[0] == "w3-1-ebay-de-010115347344-13a44be06edb"


def test_reconcile_keeps_canonical_identity_stable_when_remote_observation_changes(tmp_path):
    database = _database(tmp_path)
    reconcile_shop_sku_identities(1, database=database)
    before = get_canonical_skus(1, ("395000000001",), database=database)
    with sqlite3.connect(database) as conn:
        conn.execute(
            "UPDATE ebayListingRoutes SET sku='another-legacy-label' "
            "WHERE ebayId='395000000001'"
        )

    reconcile_shop_sku_identities(1, database=database)

    assert get_canonical_skus(1, ("395000000001",), database=database) == before
    assert get_remote_sku(1, "395000000001", database=database) == "another-legacy-label"


def test_reconcile_allocates_distinct_identity_when_remote_canonical_sku_is_shared(tmp_path):
    database = _database(tmp_path)
    with sqlite3.connect(database) as conn:
        conn.execute(
            "UPDATE ebayListingRoutes SET sku='W3I-ABCDEFGHIJKLMNOP' "
            "WHERE ebayId='395000000001'"
        )

    first = reconcile_shop_sku_identities(1, database=database)
    identities = get_canonical_skus(
        1, ("395000000001", "395000000002"), database=database
    )
    second = reconcile_shop_sku_identities(1, database=database)

    assert first.total == second.total == 2
    assert len(set(identities.values())) == 2
    assert identities == get_canonical_skus(
        1, ("395000000001", "395000000002"), database=database
    )
    assert get_remote_sku(1, "395000000001", database=database) == "W3I-ABCDEFGHIJKLMNOP"
