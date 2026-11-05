import sqlite3

from projects.seller_workspace.services.ebay.automatic_sync import (
    AutomaticSyncSettings,
    claim_due_shop_ids,
    configure_automatic_sync,
    finish_automatic_sync,
    get_automatic_sync_settings,
    get_enabled_shop_ids_for_products,
    request_automatic_sync,
    request_product_delta_sync,
)
from projects.seller_workspace.services.ebay.sync_schema import initialize_ebay_automatic_sync_schema
from projects.seller_workspace.tests.sqlite_test_support import ensure_core_parent_tables


def database(tmp_path):
    path = tmp_path / "database.db"
    ensure_core_parent_tables(path, shop_ids=(11,))
    with sqlite3.connect(path) as conn:
        conn.executescript("""
            CREATE TABLE ebayAccounts (id INTEGER PRIMARY KEY, status TEXT NOT NULL);
            CREATE TABLE shopEbayAccounts (
                shopId INTEGER PRIMARY KEY, ebayAccountId INTEGER NOT NULL,
                enabled INTEGER NOT NULL, updateMode TEXT NOT NULL
            );
            CREATE TABLE features (id INTEGER PRIMARY KEY, functionName TEXT);
            CREATE TABLE shopFeatures (shopId INTEGER, featureId INTEGER, start INTEGER, end INTEGER);
            CREATE TABLE listings (shopId INTEGER, productId INTEGER);
        """)
    initialize_ebay_automatic_sync_schema(database=path, backup_dir=tmp_path / "backups")
    return path


def enroll_api_shop(path, shop_id=11):
    with sqlite3.connect(path) as conn:
        conn.execute("INSERT INTO ebayAccounts VALUES (1, 'connected')")
        conn.execute("INSERT INTO shopEbayAccounts VALUES (?, 1, 1, 'api')", (shop_id,))
        conn.execute("INSERT INTO features VALUES (1, 'access')")
        conn.execute("INSERT INTO shopFeatures VALUES (?, 1, 0, 9999999999)", (shop_id,))


def test_missing_settings_are_disabled(tmp_path):
    path = database(tmp_path)
    assert get_automatic_sync_settings(11, database=path) == AutomaticSyncSettings(shop_id=11)


def test_due_shop_requires_both_automatic_switch_and_api_enrollment(tmp_path):
    path = database(tmp_path)
    configure_automatic_sync(11, True, now=1000, database=path)
    assert claim_due_shop_ids(now=1000, database=path) == []

    enroll_api_shop(path)
    assert claim_due_shop_ids(now=1000, database=path) == [11]
    assert claim_due_shop_ids(now=1001, database=path) == []


def test_success_waits_twelve_hours_and_failure_waits_thirty_minutes(tmp_path):
    path = database(tmp_path)
    enroll_api_shop(path)
    configure_automatic_sync(11, True, now=1000, database=path)
    claim_due_shop_ids(now=1000, database=path)

    success = finish_automatic_sync(11, success=True, now=1100, database=path)
    assert success.next_due_at == 1100 + 12 * 60 * 60
    assert claim_due_shop_ids(now=success.next_due_at - 1, database=path) == []
    assert claim_due_shop_ids(now=success.next_due_at, database=path) == [11]

    failed = finish_automatic_sync(11, success=False, error="network", now=50000, database=path)
    assert failed.last_status == "failed"
    assert failed.last_error == "network"
    assert failed.next_due_at == 50000 + 30 * 60


def test_sheet_refresh_brings_forward_only_an_enabled_shop(tmp_path):
    path = database(tmp_path)
    assert request_automatic_sync(11, now=1000, database=path) is False

    configure_automatic_sync(11, True, now=5000, database=path)
    finish_automatic_sync(11, success=True, now=5100, database=path)

    assert request_automatic_sync(11, now=6000, database=path) is True
    assert get_automatic_sync_settings(11, database=path).next_due_at == 6000


def test_retry_success_targets_only_enabled_shops_listing_the_product(tmp_path):
    path = database(tmp_path)
    enroll_api_shop(path)
    configure_automatic_sync(11, True, now=1000, database=path)
    with sqlite3.connect(path) as conn:
        conn.execute("INSERT INTO listings VALUES (11, 42)")

    assert get_enabled_shop_ids_for_products([42], now=1000, database=path) == [11]
    assert get_enabled_shop_ids_for_products([99], now=1000, database=path) == []


def test_product_delta_sync_is_debounced_and_rate_limited(tmp_path):
    path = database(tmp_path)
    enroll_api_shop(path)
    configure_automatic_sync(11, True, now=1000, database=path)
    finish_automatic_sync(11, success=True, now=1100, database=path)
    with sqlite3.connect(path) as conn:
        conn.execute("INSERT INTO listings VALUES (11, 42)")

    assert request_product_delta_sync([42], now=1200, database=path) == [11]
    # The previous run completed at 1100, so the one-hour API cadence wins
    # over the five-minute observation debounce.
    assert get_automatic_sync_settings(11, database=path).next_due_at == 4700

    # A later observation is coalesced into the already planned run.
    assert request_product_delta_sync([42], now=1300, database=path) == [11]
    assert get_automatic_sync_settings(11, database=path).next_due_at == 4700
