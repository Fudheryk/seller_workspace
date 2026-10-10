import sqlite3
from decimal import Decimal
from types import SimpleNamespace

from projects.seller_workspace.services.ebay.accounts import initialize_ebay_account_tables
import pytest

from projects.seller_workspace.services.ebay.api_cutover import (
    ApiCutoverError,
    apply_api_cutover,
    build_api_cutover_dry_run,
    enforce_api_cutover_pilot,
    get_api_cutover_pilot,
    mark_cutover_pilot_submitted,
    rollback_api_cutover,
)
from projects.seller_workspace.services.ebay.api_migration import initialize_api_migration_table
from projects.seller_workspace.services.ebay.api_cutover_verification import verify_api_cutover_pilot
from projects.seller_workspace.services.ebay.discovered_listings import (
    DiscoveredListingObservation,
    upsert_discovered_listing,
)
from projects.seller_workspace.services.ebay.review_queue import ReviewFinding, sync_review_findings
from projects.seller_workspace.services.ebay.shop_mode import configure_shop_integration_mode
from projects.seller_workspace.services.ebay.listing_routes import ROUTE_SCHEMA
from projects.seller_workspace.services.ebay.review_queue import list_review_items


def _ready_database(tmp_path):
    database = tmp_path / "cutover.db"
    with sqlite3.connect(database) as conn:
        conn.execute("CREATE TABLE shops (id INTEGER PRIMARY KEY)")
        conn.execute("INSERT INTO shops VALUES (1)")
    initialize_ebay_account_tables(str(database))
    with sqlite3.connect(database) as conn:
        cursor = conn.execute(
            """
            INSERT INTO ebayAccounts (
                environment, identityHash, refreshTokenEncrypted, scopes
            ) VALUES ('production', 'seller-1', 'encrypted', 'sell.inventory')
            """
        )
        conn.execute(
            """
            INSERT INTO shopEbayAccounts (
                shopId, ebayAccountId, marketplaceId, siteId, enabled,
                updateMode, maxUpdatesPerRun
            ) VALUES (1, ?, 'EBAY_FR', 71, 0, 'csv', 10)
            """,
            (cursor.lastrowid,),
        )
    configure_shop_integration_mode(1, "manual_csv", database=database)
    for channel in ("seller_hub_csv", "api"):
        upsert_discovered_listing(
            DiscoveredListingObservation(
                1,
                "EBAY_FR",
                "111",
                channel,
                title="Pilot",
                api_model="trading" if channel == "api" else "unknown",
            ),
            observed_at=1000,
            database=database,
        )
    initialize_api_migration_table(database)
    with sqlite3.connect(database) as conn:
        conn.execute(
            """
            INSERT INTO ebayShopApiMigrations (
                shopId, state, baselineImportedAt, baselineListingCount,
                apiObservedAt, apiListingCount, matchedCount
            ) VALUES (1, 'ready_for_cutover', 900, 1, 1000, 1, 1)
            """
        )
    sync_review_findings(1, "api_migration", [], database=database)
    return database


def test_dry_run_reports_exact_pilot_cutover_without_mutating_state(tmp_path):
    database = _ready_database(tmp_path)

    plan = build_api_cutover_dry_run(1, "111", database=database)

    assert plan.allowed is True
    assert plan.writes_performed == 0
    assert plan.before == {
        "integrationMode": "manual_csv",
        "migrationState": "ready_for_cutover",
        "apiEnabled": False,
        "updateMode": "csv",
        "maxUpdatesPerRun": 10,
        "automaticSyncEnabled": False,
        "csvExportAvailable": True,
    }
    assert plan.after["firstRunItemIds"] == ["111"]
    assert plan.after["maxUpdatesPerRun"] == 1
    assert {change["field"] for change in plan.changes} == {
        "mode", "state", "enabled", "updateMode", "maxUpdatesPerRun"
    }
    with sqlite3.connect(database) as conn:
        assert conn.execute(
            "SELECT mode FROM ebayShopIntegrationModes WHERE shopId=1"
        ).fetchone()[0] == "manual_csv"
        assert conn.execute(
            "SELECT enabled, updateMode, maxUpdatesPerRun "
            "FROM shopEbayAccounts WHERE shopId=1"
        ).fetchone() == (0, "csv", 10)
        assert conn.execute(
            "SELECT state FROM ebayShopApiMigrations WHERE shopId=1"
        ).fetchone()[0] == "ready_for_cutover"


def test_dry_run_is_blocked_by_review_and_unknown_pilot(tmp_path):
    database = _ready_database(tmp_path)
    sync_review_findings(
        1,
        "api_migration",
        [ReviewFinding("missing_from_api", "222", "Missing")],
        database=database,
    )

    plan = build_api_cutover_dry_run(1, "999", database=database)

    assert plan.allowed is False
    failed = {check.code for check in plan.checks if not check.passed}
    assert failed == {"review_clear", "pilot_reconciled", "pilot_route_safe"}
    assert plan.writes_performed == 0


def test_cutover_atomically_enables_only_the_explicit_pilot(tmp_path):
    database = _ready_database(tmp_path)

    with pytest.raises(ApiCutoverError, match="requires confirmation"):
        apply_api_cutover(1, "111", "wrong", database=database)

    pilot = apply_api_cutover(
        1, "111", "CUTOVER-SHOP-1-ITEM-111", database=database
    )

    assert pilot.status == "pending"
    assert pilot.ebay_id == "111"
    assert pilot.previous_max_updates_per_run == 10
    assert enforce_api_cutover_pilot(
        1, [("Revise", "111", 1, "19.95")], database=database
    )[0][1] == "111"
    with pytest.raises(ApiCutoverError, match="restricted to pilot"):
        enforce_api_cutover_pilot(
            1, [("Revise", "222", 1, "9.95")], database=database
        )
    with sqlite3.connect(database) as conn:
        assert conn.execute(
            "SELECT mode FROM ebayShopIntegrationModes WHERE shopId=1"
        ).fetchone()[0] == "api"
        assert conn.execute(
            "SELECT enabled, updateMode, maxUpdatesPerRun "
            "FROM shopEbayAccounts WHERE shopId=1"
        ).fetchone() == (1, "api", 1)
        assert conn.execute(
            "SELECT state FROM ebayShopApiMigrations WHERE shopId=1"
        ).fetchone()[0] == "api"


def test_cutover_seeds_reconciled_remote_price_and_stock_baseline(tmp_path):
    database = _ready_database(tmp_path)
    with sqlite3.connect(database) as conn:
        conn.execute(
            """
            UPDATE ebayDiscoveredListings
            SET availableQuantity=0, currentPrice='265.0', productId=54374,
                linkStatus='linked'
            WHERE shopId=1 AND ebayId='111'
            """
        )

    apply_api_cutover(
        1, "111", "CUTOVER-SHOP-1-ITEM-111", database=database
    )

    with sqlite3.connect(database) as conn:
        assert conn.execute(
            """
            SELECT quantity, price FROM ebayListingSyncState
            WHERE shopId=1 AND ebayId='111'
            """
        ).fetchone() == (0, "265.00")


def test_cutover_persists_discovered_trading_route(tmp_path):
    database = _ready_database(tmp_path)
    with sqlite3.connect(database) as conn:
        conn.execute(
            """
            UPDATE ebayDiscoveredListings
            SET productId=54374, linkStatus='linked'
            WHERE shopId=1 AND ebayId='111'
            """
        )

    apply_api_cutover(
        1, "111", "CUTOVER-SHOP-1-ITEM-111", database=database
    )

    with sqlite3.connect(database) as conn:
        assert conn.execute(
            """
            SELECT marketplaceId, apiModel FROM ebayListingRoutes
            WHERE shopId=1 AND ebayId='111'
            """
        ).fetchone() == ("EBAY_FR", "trading")


def test_submitted_pilot_blocks_every_write_until_verification(tmp_path):
    database = _ready_database(tmp_path)
    apply_api_cutover(
        1, "111", "CUTOVER-SHOP-1-ITEM-111", database=database
    )

    mark_cutover_pilot_submitted(
        1, "111", 2, "19.95", database=database
    )

    pilot = get_api_cutover_pilot(1, database=database)
    assert pilot is not None
    assert pilot.status == "awaiting_verification"
    assert pilot.expected_quantity == 2
    assert pilot.expected_price == "19.95"
    with pytest.raises(ApiCutoverError, match="awaiting remote verification"):
        enforce_api_cutover_pilot(
            1, [("Revise", "111", 2, "19.95")], database=database
        )


def _prepare_submitted_pilot(database, *, api_model="trading"):
    apply_api_cutover(
        1, "111", "CUTOVER-SHOP-1-ITEM-111", database=database
    )
    mark_cutover_pilot_submitted(
        1, "111", 2, "19.95", database=database
    )
    with sqlite3.connect(database) as conn:
        conn.executescript(ROUTE_SCHEMA)
        conn.execute(
            """
            INSERT INTO ebayListingRoutes (
                shopId, ebayId, ebayAccountId, marketplaceId, apiModel,
                offerId, sku
            ) VALUES (1, '111', 1, 'EBAY_FR', ?, ?, ?)
            """,
            (
                api_model,
                "offer-1" if api_model == "inventory" else None,
                "sku-1" if api_model == "inventory" else None,
            ),
        )
        conn.execute(
            "UPDATE ebayApiCutoverPilots SET apiModel=? WHERE shopId=1",
            (api_model,),
        )


def test_remote_trading_verification_unlocks_matching_pilot(tmp_path):
    database = _ready_database(tmp_path)
    _prepare_submitted_pilot(database)

    class Client:
        def get_listing(self, ebay_id):
            assert ebay_id == "111"
            return SimpleNamespace(
                quantity_available=2,
                current_price=Decimal("19.95"),
            )

    result = verify_api_cutover_pilot(
        1, trading_client=Client(), database=database
    )

    assert result.matched is True
    assert result.api_calls == 1
    assert get_api_cutover_pilot(1, database=database).status == "verified"
    assert enforce_api_cutover_pilot(
        1, [("Revise", "222", 1, "9.95")], database=database
    )[0][1] == "222"


def test_remote_inventory_mismatch_stays_blocked_and_opens_review(tmp_path):
    database = _ready_database(tmp_path)
    _prepare_submitted_pilot(database, api_model="inventory")

    class Client:
        def get_offer(self, offer_id, marketplace_id):
            assert (offer_id, marketplace_id) == ("offer-1", "EBAY_FR")
            return SimpleNamespace(available_quantity=1, price="20.95")

    result = verify_api_cutover_pilot(
        1, inventory_client=Client(), database=database
    )

    assert result.matched is False
    assert get_api_cutover_pilot(1, database=database).status == "failed"
    reviews, total = list_review_items(
        1, source="api_cutover", database=database
    )
    assert total == 1
    assert reviews[0].kind == "pilot_verification_failed"
    with pytest.raises(ApiCutoverError, match="pilot is failed"):
        enforce_api_cutover_pilot(
            1, [("Revise", "111", 2, "19.95")], database=database
        )


def test_rollback_restores_exact_manual_writer_configuration(tmp_path):
    database = _ready_database(tmp_path)
    apply_api_cutover(
        1, "111", "CUTOVER-SHOP-1-ITEM-111", database=database
    )

    with pytest.raises(ApiCutoverError, match="requires confirmation"):
        rollback_api_cutover(1, "wrong", database=database)
    rolled_back = rollback_api_cutover(
        1, "ROLLBACK-SHOP-1-ITEM-111", database=database
    )

    assert rolled_back.status == "rolled_back"
    with sqlite3.connect(database) as conn:
        assert conn.execute(
            "SELECT mode FROM ebayShopIntegrationModes WHERE shopId=1"
        ).fetchone()[0] == "manual_csv"
        assert conn.execute(
            "SELECT enabled, updateMode, maxUpdatesPerRun "
            "FROM shopEbayAccounts WHERE shopId=1"
        ).fetchone() == (0, "csv", 10)
        assert conn.execute(
            "SELECT state FROM ebayShopApiMigrations WHERE shopId=1"
        ).fetchone()[0] == "manual_csv"


def test_rollback_refuses_an_active_automatic_sync(tmp_path):
    database = _ready_database(tmp_path)
    apply_api_cutover(
        1, "111", "CUTOVER-SHOP-1-ITEM-111", database=database
    )
    with sqlite3.connect(database) as conn:
        conn.execute(
            """
            CREATE TABLE ebayAutomaticSyncSettings (
                shopId INTEGER PRIMARY KEY,
                automaticPriceUpdateEnabled INTEGER,
                lastStatus TEXT
            )
            """
        )
        conn.execute(
            "INSERT INTO ebayAutomaticSyncSettings VALUES (1, 1, 'running')"
        )

    with pytest.raises(ApiCutoverError, match="wait for the active run"):
        rollback_api_cutover(
            1, "ROLLBACK-SHOP-1-ITEM-111", database=database
        )
