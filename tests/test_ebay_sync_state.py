import sqlite3
import time

from projects.seller_workspace.services.ebay.sync_state import (
    SyncIntent,
    filter_changed_listing_rows,
    record_listing_sync_success,
)
from projects.seller_workspace.services.ebay.activity import list_activity_events
from projects.seller_workspace.tests.sqlite_test_support import ensure_core_parent_tables


def database(tmp_path):
    path = tmp_path / "database.db"
    with sqlite3.connect(path) as conn:
        conn.executescript("""
            CREATE TABLE ebayListingSyncState (
                shopId INTEGER NOT NULL,
                ebayId TEXT NOT NULL,
                quantity INTEGER NOT NULL,
                price TEXT NOT NULL,
                lastSyncedAt INTEGER NOT NULL,
                created INTEGER DEFAULT 0,
                updated INTEGER DEFAULT 0,
                PRIMARY KEY (shopId, ebayId)
            );
        """)
    ensure_core_parent_tables(path, shop_ids=(11,))
    ensure_core_parent_tables(path, shop_ids=(11,))
    return path


def test_only_price_or_stock_changes_are_selected_after_success(tmp_path):
    path = database(tmp_path)
    initial_rows = [
        ("Revise", "100", 2, 19.9),
        ("Revise", "200", 0, 9.99),
    ]

    assert filter_changed_listing_rows(11, initial_rows, database=path) == initial_rows
    assert (
        record_listing_sync_success(
            11,
            initial_rows,
            ["100", "200"],
            now=1000,
            database=path,
        )
        == 2
    )
    assert filter_changed_listing_rows(11, initial_rows, database=path) == []

    changed_rows = [
        ("Revise", "100", 1, 19.9),
        ("Revise", "200", 0, 10.49),
    ]
    assert filter_changed_listing_rows(11, changed_rows, database=path) == [
        ("Revise", "100", 1, 19.9),
    ]


def test_unavailable_always_uses_sentinel_and_restock_restores_calculated_price(tmp_path):
    path = database(tmp_path)
    live = [("Revise", "100", 1, 42.50)]
    record_listing_sync_success(11, live, ["100"], now=1000, database=path)

    unavailable = filter_changed_listing_rows(
        11, [("Revise", "100", 0, 37.25)], database=path
    )
    assert unavailable == [("Revise", "100", 0, "9.99")]
    record_listing_sync_success(11, unavailable, ["100"], now=1100, database=path)

    assert filter_changed_listing_rows(11, live, database=path) == live


def test_only_item_ids_confirmed_by_ebay_are_recorded(tmp_path):
    path = database(tmp_path)
    rows = [("Revise", "100", 2, 19.9), ("Revise", "200", 1, 8)]

    assert record_listing_sync_success(11, rows, ["100"], database=path) == 1
    assert filter_changed_listing_rows(11, rows, database=path) == [rows[1]]


def test_sale_detected_from_fresh_live_inventory_triggers_restock(tmp_path):
    path = database(tmp_path)
    rows = [("Revise", "100", 1, 19.9)]
    record_listing_sync_success(11, rows, ["100"], now=1000, database=path)
    with sqlite3.connect(path) as conn:
        conn.execute(
            """CREATE TABLE ebayDiscoveredListings (
                   shopId INTEGER, ebayId TEXT, availableQuantity INTEGER,
                   currentPrice TEXT, lastSeenApiAt INTEGER, remoteState TEXT)"""
        )
        conn.execute(
            "INSERT INTO ebayDiscoveredListings VALUES (11, '100', 0, '19.90', 1100, 'active')"
        )

    assert filter_changed_listing_rows(11, rows, database=path) == rows


def test_success_records_only_the_price_or_stock_components_that_changed(tmp_path):
    path = database(tmp_path)
    now = int(time.time())
    record_listing_sync_success(11, [("Revise", "100", 2, 19.9)], ["100"], now=now - 100, database=path)
    record_listing_sync_success(11, [("Revise", "100", 1, 19.9)], ["100"], now=now, database=path)

    stock_events, stock_total = list_activity_events(11, category="stock", database=path)
    price_events, price_total = list_activity_events(11, category="price", database=path)

    assert stock_total == 2
    assert price_total == 1
    assert stock_events[0].before == {"quantity": 2}
    assert stock_events[0].after == {"quantity": 1}


def _install_live_state(
    path,
    *,
    quantity,
    price,
    seen_at,
):
    with sqlite3.connect(path) as conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS ebayDiscoveredListings (
                   shopId INTEGER,
                   ebayId TEXT,
                   availableQuantity INTEGER,
                   currentPrice TEXT,
                   lastSeenApiAt INTEGER,
                   remoteState TEXT
               )"""
        )
        conn.execute(
            """INSERT INTO ebayDiscoveredListings
               (shopId, ebayId, availableQuantity, currentPrice, lastSeenApiAt, remoteState)
               VALUES (11, '100', ?, ?, ?, 'active')""",
            (quantity, price, seen_at),
        )


def test_manual_selected_reapplies_desired_state_when_only_last_submit_matches(tmp_path):
    path = database(tmp_path)
    desired = [("Revise", "100", 1, 19.9)]

    record_listing_sync_success(
        11,
        desired,
        ["100"],
        now=1000,
        database=path,
    )

    assert (
        filter_changed_listing_rows(
            11,
            desired,
            database=path,
            intent=SyncIntent.AUTOMATIC,
        )
        == []
    )

    assert (
        filter_changed_listing_rows(
            11,
            desired,
            database=path,
            intent=SyncIntent.MANUAL_SELECTED,
        )
        == desired
    )


def test_newer_remote_zero_overrides_last_submitted_and_triggers_update(tmp_path):
    path = database(tmp_path)
    desired = [("Revise", "100", 1, 19.9)]

    record_listing_sync_success(
        11,
        desired,
        ["100"],
        now=1000,
        database=path,
    )

    _install_live_state(
        path,
        quantity=0,
        price="19.90",
        seen_at=1100,
    )

    assert filter_changed_listing_rows(
        11,
        desired,
        database=path,
        intent=SyncIntent.AUTOMATIC,
    ) == desired


def test_newer_remote_matching_desired_does_not_suppress_manual_selected_update(tmp_path):
    path = database(tmp_path)
    desired = [("Revise", "100", 1, 19.9)]

    record_listing_sync_success(
        11,
        desired,
        ["100"],
        now=1000,
        database=path,
    )

    _install_live_state(
        path,
        quantity=1,
        price="19.90",
        seen_at=1100,
    )

    assert filter_changed_listing_rows(
        11,
        desired,
        database=path,
        intent=SyncIntent.MANUAL_SELECTED,
    ) == desired


def test_newer_remote_matching_desired_does_not_suppress_manual_all_update(tmp_path):
    path = database(tmp_path)
    desired = [("Revise", "100", 1, 19.9)]

    record_listing_sync_success(
        11,
        desired,
        ["100"],
        now=1000,
        database=path,
    )
    _install_live_state(
        path,
        quantity=1,
        price="19.90",
        seen_at=1100,
    )

    assert filter_changed_listing_rows(
        11,
        desired,
        database=path,
        intent=SyncIntent.MANUAL_ALL,
    ) == desired


def test_newer_remote_matching_desired_still_prevents_automatic_update(tmp_path):
    path = database(tmp_path)
    desired = [("Revise", "100", 1, 19.9)]

    record_listing_sync_success(
        11,
        desired,
        ["100"],
        now=1000,
        database=path,
    )
    _install_live_state(
        path,
        quantity=1,
        price="19.90",
        seen_at=1100,
    )

    assert filter_changed_listing_rows(
        11,
        desired,
        database=path,
        intent=SyncIntent.AUTOMATIC,
    ) == []


def test_newer_remote_price_drift_triggers_update(tmp_path):
    path = database(tmp_path)
    desired = [("Revise", "100", 1, 19.9)]

    record_listing_sync_success(
        11,
        desired,
        ["100"],
        now=1000,
        database=path,
    )

    _install_live_state(
        path,
        quantity=1,
        price="18.90",
        seen_at=1100,
    )

    assert filter_changed_listing_rows(
        11,
        desired,
        database=path,
        intent=SyncIntent.AUTOMATIC,
    ) == desired


def test_older_remote_state_does_not_override_newer_submission(tmp_path):
    path = database(tmp_path)
    desired = [("Revise", "100", 1, 19.9)]

    record_listing_sync_success(
        11,
        desired,
        ["100"],
        now=1100,
        database=path,
    )

    _install_live_state(
        path,
        quantity=0,
        price="19.90",
        seen_at=1000,
    )

    assert filter_changed_listing_rows(
        11,
        desired,
        database=path,
        intent=SyncIntent.AUTOMATIC,
    ) == []
