import sqlite3

from projects.seller_workspace.services.ebay.listing_daily_metrics import (
    initialize_daily_metrics_schema,
)
from projects.seller_workspace.services.ebay.listing_series import (
    backfill_listing_series,
    get_listing_series_member,
    listing_series_metric_summary,
    register_listing_series_member,
)


def _base_database(path):
    with sqlite3.connect(path) as conn:
        conn.executescript(
            """
            CREATE TABLE ebayDiscoveredListings (
                shopId INTEGER NOT NULL,
                ebayId TEXT NOT NULL,
                marketplaceId TEXT NOT NULL,
                productId INTEGER,
                remoteState TEXT NOT NULL,
                created INTEGER NOT NULL,
                updated INTEGER NOT NULL,
                PRIMARY KEY (shopId, ebayId)
            );
            CREATE TABLE ebayListingHistory (
                shopId INTEGER NOT NULL,
                ebayId TEXT NOT NULL,
                productId INTEGER,
                marketplaceId TEXT NOT NULL,
                occurredAt INTEGER NOT NULL
            );
            """
        )


def test_recreated_listing_reconciles_new_item_id_into_the_same_identity(tmp_path):
    database = tmp_path / "series.db"
    _base_database(database)
    with sqlite3.connect(database) as conn:
        conn.execute(
            "INSERT INTO ebayListingHistory VALUES (1, '111', 42, 'EBAY_DE', 200)"
        )

    assert backfill_listing_series(database=database, now=300)["created"] == 1
    old = get_listing_series_member(1, "111", database=database)
    with sqlite3.connect(database) as conn:
        historical = conn.execute(
            "SELECT currentEbayId, reconciliationState FROM ebayListingSeries WHERE id=?",
            (old.series_id,),
        ).fetchone()
    assert historical == (None, "historical")
    new = register_listing_series_member(
        1,
        "222",
        product_id=42,
        marketplace_id="EBAY_DE",
        infer_replacement=True,
        now=400,
        database=database,
    )

    assert new.series_id == old.series_id
    assert new.predecessor_ebay_id == "111"
    with sqlite3.connect(database) as conn:
        current, state = conn.execute(
            "SELECT currentEbayId, reconciliationState FROM ebayListingSeries WHERE id=?",
            (new.series_id,),
        ).fetchone()
    assert (current, state) == ("222", "active")


def test_marketplace_is_part_of_unique_internal_identity(tmp_path):
    database = tmp_path / "series.db"
    _base_database(database)

    germany = register_listing_series_member(
        1, "111", product_id=42, marketplace_id="EBAY_DE", now=100, database=database
    )
    france = register_listing_series_member(
        1, "222", product_id=42, marketplace_id="EBAY_FR", now=100, database=database
    )

    assert germany.series_id != france.series_id
    with sqlite3.connect(database) as conn:
        identities = conn.execute(
            "SELECT shopId, productId, marketplaceId FROM ebayListingSeries ORDER BY marketplaceId"
        ).fetchall()
    assert identities == [(1, 42, "EBAY_DE"), (1, 42, "EBAY_FR")]


def test_two_active_item_ids_raise_reconciliation_conflict(tmp_path):
    database = tmp_path / "series.db"
    _base_database(database)
    with sqlite3.connect(database) as conn:
        conn.executemany(
            "INSERT INTO ebayDiscoveredListings VALUES (1, ?, 'EBAY_DE', 42, 'active', 100, 100)",
            [("111",), ("222",)],
        )

    backfill_listing_series(database=database, now=200)
    first = get_listing_series_member(1, "111", database=database)
    second = get_listing_series_member(1, "222", database=database)

    assert first.series_id == second.series_id
    with sqlite3.connect(database) as conn:
        count, state = conn.execute(
            "SELECT COUNT(*), MAX(reconciliationState) FROM ebayListingSeries"
        ).fetchone()
    assert count == 1
    assert state == "conflict"


def test_series_stats_sum_old_and_recreated_item_ids_without_rewriting_facts(tmp_path):
    database = tmp_path / "series.db"
    _base_database(database)
    register_listing_series_member(
        1, "111", product_id=42, marketplace_id="EBAY_DE", ended_at=200,
        now=200, database=database,
    )
    register_listing_series_member(
        1, "222", product_id=42, marketplace_id="EBAY_DE",
        predecessor_ebay_id="111", now=300, database=database,
    )
    with sqlite3.connect(database) as conn:
        initialize_daily_metrics_schema(conn)
        conn.execute(
            """INSERT INTO ebayListingDailyMetrics
                   (shopId, ebayId, day, impressionsValue, impressionsState, impressionsSource, impressionsUpdated)
               VALUES (1, '111', '2026-11-21', 10, 1, 1, 100)"""
        )
        conn.execute(
            """INSERT INTO ebayListingDailyMetrics
                   (shopId, ebayId, day, impressionsValue, impressionsState, impressionsSource, impressionsUpdated)
               VALUES (1, '222', '2026-11-22', 15, 1, 1, 200)"""
        )

    summary = listing_series_metric_summary(
        1,
        "222",
        start_day="2026-11-01",
        end_day="2026-11-30",
        database=database,
    )

    assert summary["currentEbayId"] == "222"
    assert summary["memberCount"] == 2
    assert summary["totals"]["impressions"] == {
        "value": "25.0",
        "listingCount": 2,
        "observationCount": 2,
    }
    with sqlite3.connect(database) as conn:
        raw = conn.execute(
            "SELECT ebayId, impressionsValue FROM ebayListingDailyMetrics ORDER BY ebayId"
        ).fetchall()
    assert raw == [("111", 10), ("222", 15)]
