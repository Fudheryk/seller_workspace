import sqlite3
from types import SimpleNamespace

import pytest

import projects.seller_workspace.services.ebay.api_migration as migration
from projects.seller_workspace.services.ebay.discovered_listings import (
    DiscoveredListingObservation,
    upsert_discovered_listing,
)
from projects.seller_workspace.services.ebay.review_queue import list_review_items


def _database(tmp_path):
    path = tmp_path / "migration.db"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE shops (id INTEGER PRIMARY KEY)")
        conn.execute("INSERT INTO shops VALUES (1)")
    return path


def _observe(database, ebay_id, channel, *, at=1000, marketplace="EBAY_FR"):
    return upsert_discovered_listing(
        DiscoveredListingObservation(
            1, marketplace, ebay_id, channel, title=f"Item {ebay_id}"
        ),
        observed_at=at,
        database=database,
    )


def test_migration_requires_a_recent_csv_baseline(monkeypatch, tmp_path):
    database = _database(tmp_path)
    monkeypatch.setattr(migration, "get_shop_connection", lambda *args, **kwargs: None)
    with pytest.raises(migration.ApiMigrationError, match="baseline must be imported"):
        migration.start_api_migration(1, now=1000, database=database)

    _observe(database, "111", "seller_hub_csv", at=100)
    with pytest.raises(migration.ApiMigrationError, match="baseline is too old"):
        migration.start_api_migration(
            1, now=1000, max_baseline_age_seconds=500, database=database
        )


def test_start_keeps_manual_channel_while_waiting_for_oauth(monkeypatch, tmp_path):
    database = _database(tmp_path)
    _observe(database, "111", "seller_hub_csv", at=900)
    monkeypatch.setattr(migration, "get_shop_connection", lambda *args, **kwargs: None)

    state = migration.start_api_migration(1, now=1000, database=database)

    assert state.state == "api_pending_oauth"
    assert state.baseline_listing_count == 1
    assert state.baseline_imported_at == 900
    assert state.ready is False


def test_evaluation_becomes_ready_only_for_exact_api_csv_match(monkeypatch, tmp_path):
    database = _database(tmp_path)
    _observe(database, "111", "seller_hub_csv", at=900)
    monkeypatch.setattr(migration, "get_shop_connection", lambda *args, **kwargs: None)
    migration.start_api_migration(1, now=1000, database=database)
    connection = SimpleNamespace(account_id=7, enabled=False)
    monkeypatch.setattr(
        migration, "get_shop_connection", lambda *args, **kwargs: connection
    )
    _observe(database, "111", "api", at=1100)

    ready = migration.evaluate_api_migration(1, database=database)

    assert ready.state == "ready_for_cutover"
    assert ready.ready is True
    assert ready.matched_count == 1
    assert ready.csv_only_count == 0
    assert ready.api_only_count == 0
    assert ready.report["matchedItemIds"] == ["111"]


def test_evaluation_reports_but_does_not_block_unsupported_marketplace(
    monkeypatch, tmp_path
):
    database = _database(tmp_path)
    _observe(database, "111", "seller_hub_csv", at=900)
    monkeypatch.setattr(migration, "get_shop_connection", lambda *args, **kwargs: None)
    migration.start_api_migration(1, now=1000, database=database)
    monkeypatch.setattr(
        migration,
        "get_shop_connection",
        lambda *args, **kwargs: SimpleNamespace(account_id=7, enabled=False),
    )
    _observe(database, "111", "api", at=1100)
    _observe(database, "999", "api", at=1100, marketplace="EBAY_UNKNOWN")

    ready = migration.evaluate_api_migration(1, database=database)

    assert ready.state == "ready_for_cutover"
    assert ready.api_only_count == 0
    assert ready.report["unsupportedMarketplaceItemIds"] == ["999"]


def test_evaluation_reports_missing_extra_and_conflicting_items(monkeypatch, tmp_path):
    database = _database(tmp_path)
    for ebay_id in ("111", "222", "444"):
        _observe(database, ebay_id, "seller_hub_csv", at=900)
    monkeypatch.setattr(migration, "get_shop_connection", lambda *args, **kwargs: None)
    migration.start_api_migration(1, now=1000, database=database)
    monkeypatch.setattr(
        migration,
        "get_shop_connection",
        lambda *args, **kwargs: SimpleNamespace(account_id=7, enabled=False),
    )
    _observe(database, "111", "api", at=1100)
    _observe(database, "333", "api", at=1100)
    _observe(database, "444", "api", at=1100, marketplace="EBAY_DE")

    state = migration.evaluate_api_migration(1, database=database)

    assert state.state == "reconciling"
    assert state.ready is False
    assert state.csv_only_count == 1
    assert state.api_only_count == 1
    assert state.conflict_count == 1
    assert state.report["csvOnlyItemIds"] == ["222"]
    assert state.report["apiOnlyItemIds"] == ["333"]
    assert state.report["conflictItemIds"] == ["444"]
    review_items, review_total = list_review_items(1, database=database)
    assert review_total == 3
    assert {item.kind for item in review_items} == {
        "missing_from_api", "missing_from_csv", "marketplace_conflict"
    }


def test_evaluation_blocks_duplicate_item_ids_across_csv_marketplaces(
    monkeypatch, tmp_path
):
    database = _database(tmp_path)
    _observe(database, "111", "seller_hub_csv", at=900)
    with sqlite3.connect(database) as conn:
        conn.execute(
            """
            CREATE TABLE ebayManualListings (
                shopId INTEGER, marketplaceId TEXT, ebayId TEXT
            )
            """
        )
        conn.executemany(
            "INSERT INTO ebayManualListings VALUES (1, ?, '111')",
            (("EBAY_FR",), ("EBAY_DE",)),
        )
    monkeypatch.setattr(migration, "get_shop_connection", lambda *args, **kwargs: None)
    migration.start_api_migration(1, now=1000, database=database)
    monkeypatch.setattr(
        migration,
        "get_shop_connection",
        lambda *args, **kwargs: SimpleNamespace(account_id=7, enabled=False),
    )
    _observe(database, "111", "api", at=1100)

    state = migration.evaluate_api_migration(1, database=database)

    assert state.state == "reconciling"
    assert state.duplicate_count == 1
    assert state.report["duplicateItemIds"] == ["111"]
    reviews, total = list_review_items(1, database=database)
    assert total == 1
    assert reviews[0].kind == "duplicate_item_id"


def test_evaluation_requires_started_migration(tmp_path):
    with pytest.raises(migration.ApiMigrationError, match="has not been started"):
        migration.evaluate_api_migration(1, database=_database(tmp_path))


def test_pending_migration_blocks_legacy_api_activation(monkeypatch, tmp_path):
    database = _database(tmp_path)
    _observe(database, "111", "seller_hub_csv", at=900)
    monkeypatch.setattr(migration, "get_shop_connection", lambda *args, **kwargs: None)
    migration.start_api_migration(1, now=1000, database=database)
    with pytest.raises(migration.ApiMigrationError, match="api_pending_oauth"):
        migration.ensure_api_activation_allowed(1, database=database)


def test_no_migration_keeps_existing_api_enrollment_path_available(tmp_path):
    migration.ensure_api_activation_allowed(1, database=_database(tmp_path))
