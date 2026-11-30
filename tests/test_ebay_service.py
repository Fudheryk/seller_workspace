import sqlite3
from decimal import Decimal
from types import SimpleNamespace

import pytest

import projects.seller_workspace.services.ebay.service as ES
from projects.seller_workspace.services.ebay.client import EbayConfigurationError, EbayUpdateResult
from projects.seller_workspace.services.ebay.inventory_client import (
    EbayInventoryBulkUpdateResult,
    EbayInventoryRequestError,
)
from projects.seller_workspace.services.ebay.listing.aspect_resolution import AspectResolution
from projects.seller_workspace.services.ebay.listing.models import AspectDefinition
from projects.seller_workspace.services.ebay.listing_economics import (
    get_listing_advertising_settings,
    save_shop_profit_settings,
)
from projects.seller_workspace.services.ebay.listing_routes import EbayListingRoute
from projects.seller_workspace.services.ebay.listing.schema import initialize_seller_marketplace_config_schema
from projects.seller_workspace.services.ebay.accounts import initialize_ebay_account_tables
from projects.seller_workspace.services.ebay.api_cutover import (
    ApiCutoverError,
    get_api_cutover_pilot,
    initialize_cutover_pilot_table,
)
from projects.seller_workspace.tests.sqlite_test_support import ensure_core_parent_tables


def make_platform_db(path, domain="ebay.co.uk"):
    conn = sqlite3.connect(path)
    conn.executescript("""
        CREATE TABLE shops (id INTEGER, platformId INTEGER);
        CREATE TABLE platforms (id INTEGER, domain TEXT);
        INSERT INTO shops VALUES (11, 12);
        """)
    conn.execute("INSERT INTO platforms VALUES (12, ?)", (domain,))
    conn.commit()
    conn.close()


def seed_api_shop(path, shop_id=11, max_updates_per_run=2):
    initialize_ebay_account_tables(str(path))
    with sqlite3.connect(path) as conn:
        conn.execute(
            """
            INSERT INTO ebayAccounts (
                id, environment, identityHash, refreshTokenEncrypted, scopes, status
            ) VALUES (1, 'production', 'hash', 'token', 'scope', 'connected')
            """
        )
        conn.execute(
            """
            INSERT INTO shopEbayAccounts (
                shopId, ebayAccountId, marketplaceId, siteId, enabled, updateMode,
                maxUpdatesPerRun, allowZeroQuantity
            ) VALUES (?, 1, 'EBAY_GB', 3, 1, 'api', ?, 1)
            """,
            (shop_id, max_updates_per_run),
        )


def test_get_shop_ebay_site_id_uses_platform_domain(tmp_path, monkeypatch):
    database = tmp_path / "database.db"
    make_platform_db(database)
    monkeypatch.setattr(ES, "DATABASE", str(database))

    assert ES.get_shop_ebay_site_id(11) == 3


def test_get_marketplace_site_id_uses_operator_marketplace_not_shop_platform():
    assert ES.get_ebay_marketplace_site_id("EBAY_DE") == 77
    assert ES.get_ebay_marketplace_site_id("EBAY_FR") == 71


def test_apply_listing_advertising_rate_supports_override_and_managed(
    tmp_path, monkeypatch
):
    database = tmp_path / "database.db"
    ensure_core_parent_tables(database, shop_ids=(1,))
    save_shop_profit_settings(1, "12", "0.35", "2", database=database)
    with sqlite3.connect(database) as conn:
        conn.execute(
            """CREATE TABLE ebayDiscoveredListings (
                shopId INTEGER, ebayId TEXT, marketplaceId TEXT,
                sku TEXT, remoteState TEXT
            )"""
        )
        conn.execute(
            "INSERT INTO ebayDiscoveredListings VALUES (1, '111', 'EBAY_FR', 'SKU-1', 'active')"
        )
    monkeypatch.setattr(
        ES,
        "get_shop_connection",
        lambda *args, **kwargs: SimpleNamespace(enabled=True, update_mode="api"),
    )
    aligned = []
    monkeypatch.setattr(
        "projects.seller_workspace.services.ebay.listing.marketing_client.EbayMarketingClient",
        lambda provider: object(),
    )
    monkeypatch.setattr(
        "projects.seller_workspace.services.ebay.listing.marketing_client.align_promoted_listing_rate",
        lambda client, ebay_id, marketplace_id, rate, sku="": aligned.append(
            (ebay_id, marketplace_id, rate, sku)
        ) or 2,
    )
    monkeypatch.setattr(
        "projects.seller_workspace.services.ebay.performance_collection.record_listing_observation",
        lambda *args, **kwargs: None,
    )

    custom = ES.apply_listing_advertising_rate(
        1, "111", advertising_rate="3.5", database=database
    )
    assert custom["mode"] == "custom"
    assert get_listing_advertising_settings(1, ["111"], database=database)["111"]["managed"] is False

    with pytest.raises(ES.ListingContractError, match="4.0% marketplace guardrail"):
        ES.apply_listing_advertising_rate(
            1, "111", advertising_rate="4.5", database=database
        )

    automatic = ES.apply_listing_advertising_rate(
        1, "111", advertising_rate="3", automation=True, database=database
    )
    automatic_setting = get_listing_advertising_settings(
        1, ["111"], database=database
    )["111"]
    assert automatic["mode"] == "automatic"
    assert automatic_setting["source"] == "ads_automation"
    assert automatic_setting["managed"] is True

    managed = ES.apply_listing_advertising_rate(
        1, "111", managed=True, database=database
    )
    assert managed["advertisingRate"] == "2.0"
    assert get_listing_advertising_settings(1, ["111"], database=database)["111"]["managed"] is True
    assert aligned == [
        ("111", "EBAY_FR", "3.5", "SKU-1"),
        ("111", "EBAY_FR", "3.0", "SKU-1"),
        ("111", "EBAY_FR", "2.0", "SKU-1"),
    ]


def test_vevor_policy_compliance_uses_configured_de_policies_only(tmp_path):
    database = tmp_path / "database.db"
    seed_api_shop(database)
    initialize_seller_marketplace_config_schema(database=database)
    with sqlite3.connect(database) as conn:
        conn.execute(
            """
            INSERT INTO ebaySellerMarketplaceConfigs (
                ebayAccountId, marketplaceId, paymentPolicyId,
                fulfillmentPolicyId, returnPolicyId, inventoryLocationKey, enabled
            ) VALUES (1, 'EBAY_DE', '274181735012', '274181755012',
                      '274181750012', 'w3line_1_ebay_de', 1)
            """
        )

    assert ES._vevor_policy_ids(
        1, "EBAY_DE", managed=True, database=database
    ) == {
        "paymentPolicyId": "274181735012",
        "fulfillmentPolicyId": "274181755012",
        "returnPolicyId": "274181750012",
    }
    assert ES._vevor_policy_ids(
        1, "EBAY_FR", managed=True, database=database
    ) is None
    assert ES._vevor_policy_ids(
        1, "EBAY_DE", managed=False, database=database
    ) is None


def test_get_shop_ebay_site_id_rejects_non_ebay_platform(tmp_path, monkeypatch):
    database = tmp_path / "database.db"
    make_platform_db(database, domain="amazon.co.uk")
    monkeypatch.setattr(ES, "DATABASE", str(database))

    with pytest.raises(EbayConfigurationError, match="not attached"):
        ES.get_shop_ebay_site_id(11)


def test_update_shop_listings_converts_csv_rows_to_typed_updates(monkeypatch):
    captured = {}
    monkeypatch.setattr(ES, "assert_listings_writable", lambda *args, **kwargs: None)

    class Client:
        def revise_inventory(self, values):
            captured["values"] = values
            return "result"

    rows = [("Revise", "123", 2, 19.95)]

    assert ES.update_shop_listings(11, rows, client=Client()) == "result"
    assert captured["values"][0].item_id == "123"
    assert captured["values"][0].quantity == 2
    assert captured["values"][0].price == Decimal("19.95")


def test_update_changed_shop_listings_skips_unchanged_rows(tmp_path):
    database = tmp_path / "database.db"
    with sqlite3.connect(database) as conn:
        conn.executescript("""
            CREATE TABLE ebayListingSyncState (
                shopId INTEGER, ebayId TEXT, quantity INTEGER, price TEXT,
                lastSyncedAt INTEGER, created INTEGER DEFAULT 0,
                updated INTEGER DEFAULT 0, PRIMARY KEY (shopId, ebayId)
            );
            INSERT INTO ebayListingSyncState VALUES
                (11, '123', 2, '19.95', 1000, 1000, 1000);
        """)

    class Client:
        def revise_inventory(self, values):
            raise AssertionError("unchanged rows must not call eBay")

    result = ES.update_changed_shop_listings(
        11,
        [("Revise", "123", 2, 19.95)],
        client=Client(),
        database=database,
    )

    assert result == EbayUpdateResult()


def test_zero_stock_replaces_last_confirmed_price_with_unavailable_sentinel(tmp_path):
    database = tmp_path / "database.db"
    with sqlite3.connect(database) as conn:
        conn.executescript("""
            CREATE TABLE ebayListingSyncState (
                shopId INTEGER, ebayId TEXT, quantity INTEGER, price TEXT,
                lastSyncedAt INTEGER, created INTEGER DEFAULT 0,
                updated INTEGER DEFAULT 0, PRIMARY KEY (shopId, ebayId)
            );
            INSERT INTO ebayListingSyncState VALUES
                (11, '123', 1, '100.00', 1000, 1000, 1000),
                (11, '456', 0, '200.00', 1000, 1000, 1000);
        """)

    rows = ES.filter_changed_listing_rows(
        11,
        [("Revise", "123", 0, 9.99), ("Revise", "456", 0, 9.99)],
        database=database,
    )

    assert rows == [
        ("Revise", "123", 0, 9.99),
        ("Revise", "456", 0, 9.99),
    ]


def test_update_changed_shop_listings_records_confirmed_change(tmp_path):
    database = tmp_path / "database.db"
    ensure_core_parent_tables(database, shop_ids=(11,))
    with sqlite3.connect(database) as conn:
        conn.executescript("""
            CREATE TABLE ebayListingSyncState (
                shopId INTEGER, ebayId TEXT, quantity INTEGER, price TEXT,
                lastSyncedAt INTEGER, created INTEGER DEFAULT 0,
                updated INTEGER DEFAULT 0, PRIMARY KEY (shopId, ebayId)
            );
        """)

    class Client:
        def revise_inventory(self, values):
            assert len(values) == 1
            return EbayUpdateResult(["123"], [], 1)

    result = ES.update_changed_shop_listings(
        11,
        [("Revise", "123", 1, 8)],
        client=Client(),
        database=database,
    )

    assert result.updated_item_ids == ["123"]
    with sqlite3.connect(database) as conn:
        assert conn.execute(
            "SELECT quantity, price FROM ebayListingSyncState WHERE shopId=11 AND ebayId='123'"
        ).fetchone() == (1, "8.00")


def test_update_changed_shop_listings_sends_over_limit_in_batches(tmp_path):
    database = tmp_path / "database.db"
    ensure_core_parent_tables(database, shop_ids=(11,))
    with sqlite3.connect(database) as conn:
        conn.executescript(
            """
            CREATE TABLE ebayListingSyncState (
                shopId INTEGER, ebayId TEXT, quantity INTEGER, price TEXT,
                lastSyncedAt INTEGER, created INTEGER DEFAULT 0,
                updated INTEGER DEFAULT 0, PRIMARY KEY (shopId, ebayId)
            );
            """
        )
    seed_api_shop(database, max_updates_per_run=2)
    batches = []

    class Client:
        def revise_inventory(self, values):
            item_ids = [value.item_id for value in values]
            batches.append(item_ids)
            return EbayUpdateResult(item_ids, [], 1)

    result = ES.update_changed_shop_listings(
        11,
        [
            ("Revise", "1", 1, 10),
            ("Revise", "2", 1, 20),
            ("Revise", "3", 1, 30),
            ("Revise", "4", 1, 40),
            ("Revise", "5", 1, 50),
        ],
        client=Client(),
        database=database,
    )

    assert batches == [["1", "2"], ["3", "4"], ["5"]]
    assert result.updated_item_ids == ["1", "2", "3", "4", "5"]
    assert result.calls == 3
    assert "5 listing update(s) in 3 batches of at most 2" in result.warnings[0]
    with sqlite3.connect(database) as conn:
        assert conn.execute("SELECT COUNT(*) FROM ebayListingSyncState WHERE shopId=11").fetchone()[0] == 5


def test_update_changed_shop_listings_keeps_successful_batch_after_later_failure(tmp_path):
    database = tmp_path / "database.db"
    ensure_core_parent_tables(database, shop_ids=(11,))
    with sqlite3.connect(database) as conn:
        conn.executescript(
            """
            CREATE TABLE ebayListingSyncState (
                shopId INTEGER, ebayId TEXT, quantity INTEGER, price TEXT,
                lastSyncedAt INTEGER, created INTEGER DEFAULT 0,
                updated INTEGER DEFAULT 0, PRIMARY KEY (shopId, ebayId)
            );
            """
        )
    seed_api_shop(database, max_updates_per_run=2)
    batches = []
    progress = []

    class Client:
        def revise_inventory(self, values):
            item_ids = [value.item_id for value in values]
            batches.append(item_ids)
            if len(batches) == 2:
                raise EbayConfigurationError("eBay rejected the second batch")
            return EbayUpdateResult(item_ids, [], 1)

    with pytest.raises(EbayConfigurationError, match="second batch"):
        ES.update_changed_shop_listings(
            11,
            [
                ("Revise", "1", 1, 10),
                ("Revise", "2", 1, 20),
                ("Revise", "3", 1, 30),
                ("Revise", "4", 1, 40),
            ],
            client=Client(),
            database=database,
            progress_callback=lambda done, total, result: progress.append(
                (done, total, result.updated_count)
            ),
        )

    assert batches == [["1", "2"], ["3", "4"]]
    assert progress == [(2, 4, 2)]
    with sqlite3.connect(database) as conn:
        synced = conn.execute(
            "SELECT ebayId FROM ebayListingSyncState WHERE shopId=11 ORDER BY ebayId"
        ).fetchall()
    assert synced == [("1",), ("2",)]


def test_update_changed_shop_listings_skips_blocked_rows(tmp_path, monkeypatch):
    database = tmp_path / "database.db"
    ensure_core_parent_tables(database, shop_ids=(11,))
    with sqlite3.connect(database) as conn:
        conn.execute(
            """
            CREATE TABLE ebayListingSyncState (
                shopId INTEGER, ebayId TEXT, quantity INTEGER, price TEXT,
                lastSyncedAt INTEGER, created INTEGER DEFAULT 0,
                updated INTEGER DEFAULT 0, PRIMARY KEY (shopId, ebayId)
            )
            """
        )
    monkeypatch.setattr(
        ES,
        "get_blocked_listing_ids",
        lambda shop_id, ebay_ids, **kwargs: ["999"],
    )

    class Client:
        def revise_inventory(self, values):
            assert [value.item_id for value in values] == ["123"]
            return EbayUpdateResult(["123"], [], 1)

    result = ES.update_changed_shop_listings(
        11,
        [("Revise", "123", 1, 8), ("Revise", "999", 2, 9)],
        client=Client(),
        database=database,
    )

    assert result.updated_item_ids == ["123"]
    assert result.warnings == ["Skipped protected or unsupported eBay listing 999"]


def test_update_changed_shop_listings_applies_shop_price_guard(tmp_path, monkeypatch):
    database = tmp_path / "database.db"
    ensure_core_parent_tables(database, shop_ids=(11,))
    with sqlite3.connect(database) as conn:
        conn.executescript(
            """
            CREATE TABLE ebayListingSyncState (
                shopId INTEGER, ebayId TEXT, quantity INTEGER, price TEXT,
                lastSyncedAt INTEGER, created INTEGER DEFAULT 0,
                updated INTEGER DEFAULT 0, PRIMARY KEY (shopId, ebayId)
            );
            CREATE TABLE products (
                id INTEGER PRIMARY KEY, price REAL, title TEXT, reference TEXT
            );
            CREATE TABLE listings (
                shopId INTEGER, productId INTEGER, ebayId INTEGER
            );
            INSERT INTO products VALUES (1, 80, 'Bike', 'PAI1'), (2, 80, 'Bike 2', 'PAI2');
            INSERT INTO listings VALUES (11, 1, 123), (11, 2, 999), (11, 1, 555);
            INSERT INTO ebayListingSyncState VALUES
                (11, '123', 0, '466.69', 1, 1, 1),
                (11, '999', 1, '100.00', 1, 1, 1),
                (11, '555', 1, '100.00', 1, 1, 1);
            """
        )
    save_shop_profit_settings(11, "10", "0.35", "2", database=database)
    monkeypatch.setattr(
        ES, "get_blocked_listing_ids", lambda *args, **kwargs: []
    )

    class Client:
        def revise_inventory(self, values):
            assert [value.item_id for value in values] == ["123", "555"]
            return EbayUpdateResult(["123", "555"], [], 2)

    result = ES.update_changed_shop_listings(
        11,
        [
            ("Revise", "123", 1, 332.78),
            ("Revise", "999", 1, 85),
            ("Revise", "555", 0, 9.99),
        ],
        client=Client(),
        database=database,
    )

    assert result.updated_item_ids == ["123", "555"]
    assert "below supplier cost + eBay fees 91.31" in result.warnings[0]


def test_successful_cutover_pilot_pauses_further_api_writes(tmp_path):
    database = tmp_path / "database.db"
    ensure_core_parent_tables(database, shop_ids=(11,))
    with sqlite3.connect(database) as conn:
        conn.execute(
            """
            CREATE TABLE ebayListingSyncState (
                shopId INTEGER, ebayId TEXT, quantity INTEGER, price TEXT,
                lastSyncedAt INTEGER, created INTEGER DEFAULT 0,
                updated INTEGER DEFAULT 0, PRIMARY KEY (shopId, ebayId)
            )
            """
        )
    initialize_cutover_pilot_table(database)
    with sqlite3.connect(database) as conn:
        conn.execute(
            """
            INSERT INTO ebayApiCutoverPilots (
                shopId, ebayId, marketplaceId, apiModel, status
            ) VALUES (11, '123', 'EBAY_GB', 'trading', 'pending')
            """
        )

    class Client:
        def revise_inventory(self, values):
            return EbayUpdateResult(["123"], [], 1)

    result = ES.update_changed_shop_listings(
        11,
        [("Revise", "123", 1, 8)],
        client=Client(),
        database=database,
    )

    assert result.updated_item_ids == ["123"]
    assert get_api_cutover_pilot(11, database=database).status == "awaiting_verification"
    with pytest.raises(ApiCutoverError, match="awaiting remote verification"):
        ES.update_changed_shop_listings(
            11,
            [("Revise", "123", 2, 9)],
            client=Client(),
            database=database,
        )


def test_routed_updates_require_inventory_api_and_never_fall_back_to_trading(monkeypatch):
    calls = []
    routes = {
        "111": EbayListingRoute(1, "111", 7, "EBAY_DE", "trading"),
        "222": EbayListingRoute(1, "222", 7, "EBAY_FR", "inventory", "offer-2", "sku-2"),
    }
    monkeypatch.setattr(ES, "get_listing_routes", lambda *args, **kwargs: routes)
    monkeypatch.setattr(ES, "get_shop_ebay_marketplace", lambda shop_id: "EBAY_FR")
    monkeypatch.setattr(ES, "get_valid_access_token", lambda *args, **kwargs: "token")

    class TradingClient:
        def __init__(self, *args, **kwargs):
            pass

        def revise_inventory(self, updates):
            values = list(updates)
            calls.append(("trading", [value.item_id for value in values]))
            return EbayUpdateResult(["111"], [], 1)

    class InventoryClient:
        def __init__(self, *args, **kwargs):
            pass

        def bulk_update_price_quantity(self, payload, marketplace_id):
            calls.append(("inventory", marketplace_id, payload))
            return EbayInventoryBulkUpdateResult(("offer-2",))

    monkeypatch.setattr(ES, "EbayClient", TradingClient)
    monkeypatch.setattr(ES, "EbayInventoryClient", InventoryClient)
    connection = type("Connection", (), {"account_id": 7})()
    result = ES._update_routed_listings(
        1,
        [
            ES.EbayListingUpdate("111", 1, Decimal("10")),
            ES.EbayListingUpdate("222", 2, Decimal("20")),
        ],
        connection,
        database=":memory:",
    )

    assert result.updated_item_ids == ["222"]
    assert len(calls) == 1
    assert calls[0][0:2] == ("inventory", "EBAY_FR")
    assert calls[0][2][0]["offers"][0]["availableQuantity"] == 2
    assert result.warnings == [
        "Listing 111: trading route is not writable; migrate it to Inventory API before synchronization"
    ]
    assert result.errors == {
        "111": "Listing 111: trading route is not writable; migrate it to Inventory API before synchronization"
    }


def test_routed_updates_skip_invalid_data_batch_and_continue_next_chunk(monkeypatch):
    routes = {
        str(index): EbayListingRoute(
            1, str(index), 7, "EBAY_DE", "inventory", f"offer-{index}", f"sku-{index}"
        )
        for index in range(1, 27)
    }
    monkeypatch.setattr(ES, "get_listing_routes", lambda *args, **kwargs: routes)
    calls = []

    class InventoryClient:
        def __init__(self, *args, **kwargs):
            pass

        def bulk_update_price_quantity(self, payload, marketplace_id):
            calls.append([entry["sku"] for entry in payload])
            if len(calls) == 1:
                raise EbayInventoryRequestError(
                    "invalid product data", status_code=400, error_ids=("25002",)
                )
            return EbayInventoryBulkUpdateResult(("offer-26",))

    monkeypatch.setattr(ES, "EbayInventoryClient", InventoryClient)
    connection = SimpleNamespace(account_id=7)
    updates = [
        ES.EbayListingUpdate(str(index), 1, Decimal("10"))
        for index in range(1, 27)
    ]

    result = ES._update_routed_listings(1, updates, connection, database=":memory:")

    assert len(calls) == 2
    assert result.updated_item_ids == ["26"]
    assert len(result.errors) == 25
    assert result.calls == 2
    assert "Batch skipped" in result.warnings[0]


def test_policy_removed_inventory_listing_is_isolated_without_ebay_write(monkeypatch):
    route = EbayListingRoute(
        1, "123", 7, "EBAY_DE", "inventory", "offer-1", "sku-1"
    )
    monkeypatch.setattr(ES, "get_listing_routes", lambda *args, **kwargs: {"123": route})
    detections = []
    monkeypatch.setattr(
        "projects.seller_workspace.services.ebay.listing_restrictions.record_restriction_detection",
        lambda *args, **kwargs: detections.append((args, kwargs)),
    )

    class InventoryClient:
        def __init__(self, *args, **kwargs):
            pass

        def bulk_update_price_quantity(self, payload, marketplace_id):
            assert payload[0]["offers"][0]["offerId"] == "offer-1"
            return EbayInventoryBulkUpdateResult(
                (),
                errors=((
                    "offer-1",
                    "HTTP 400: 25097: This listing has been removed for violating Product safety policy.",
                ),),
            )

    monkeypatch.setattr(ES, "EbayInventoryClient", InventoryClient)
    result = ES._update_routed_listings(
        1,
        [ES.EbayListingUpdate("123", 1, Decimal("10"))],
        SimpleNamespace(account_id=7),
        database=":memory:",
    )

    assert "25097" in result.errors["123"]
    assert detections[0][0][:2] == (1, "123")
    assert detections[0][1]["source"] == "ebay_inventory_update"
    assert detections[0][1]["substatus"] == "removed"
    assert any("archived as Restricted" in warning for warning in result.warnings)


def test_sync_applies_item_location_even_without_price_or_stock_delta(monkeypatch):
    calls = []
    monkeypatch.setattr(ES, "get_blocked_listing_ids", lambda *args, **kwargs: ())
    monkeypatch.setattr(ES, "filter_changed_listing_rows", lambda *args, **kwargs: [])
    monkeypatch.setattr(
        ES, "_compliance_due_listing_ids", lambda shop_id, ebay_ids, database: ebay_ids
    )
    monkeypatch.setattr(
        ES,
        "_apply_item_location_compliance",
        lambda shop_id, ebay_ids, database, warnings: (
            calls.append((shop_id, ebay_ids)), warnings.append("category warning"), 2
        )[-1],
    )

    result = ES.update_changed_shop_listings(
        1, [(1, "111", 2, Decimal("20"))], database=":memory:"
    )

    assert calls == [(1, ["111"])]
    assert result.updated_item_ids == []
    assert result.calls == 2
    assert result.warnings == ["category warning"]


def test_compliance_reapplies_on_change_and_retries_failures_after_one_day(tmp_path):
    database = tmp_path / "database.db"
    seed_api_shop(database)
    now = 200000
    with sqlite3.connect(database) as conn:
        conn.executescript("""
            CREATE TABLE ebayListingCompliance (
                shopId INTEGER, ebayId TEXT, marketplaceId TEXT,
                complianceAppliedAt INTEGER, lastError TEXT, updated INTEGER
            );
            CREATE TABLE ebayListingRoutes (
                shopId INTEGER, ebayId TEXT, marketplaceId TEXT
            );
            CREATE TABLE ebaySellerMarketplaceConfigs (
                ebayAccountId INTEGER, marketplaceId TEXT, updated INTEGER
            );
        """)
        conn.execute(
            "INSERT INTO ebayListingRoutes VALUES (11, '123', 'EBAY_GB')"
        )
        conn.execute(
            "INSERT INTO ebayListingCompliance VALUES (11, '123', 'EBAY_GB', ?, NULL, ?)",
            (now - 60, now - 60),
        )
        conn.execute(
            "INSERT INTO ebaySellerMarketplaceConfigs VALUES (1, 'EBAY_GB', ?)",
            (now - 120,),
        )

    assert ES._compliance_due_listing_ids(
        11, ["123"], database=database, now=now
    ) == []
    assert ES._compliance_due_listing_ids(
        11, ["123"], database=database,
        now=now + ES.COMPLIANCE_REFRESH_SECONDS + 1,
    ) == []

    with sqlite3.connect(database) as conn:
        conn.execute(
            "UPDATE ebaySellerMarketplaceConfigs SET updated=?",
            (now + 1,),
        )
    assert ES._compliance_due_listing_ids(
        11, ["123"], database=database, now=now + 2
    ) == ["123"]

    with sqlite3.connect(database) as conn:
        conn.execute(
            """UPDATE ebayListingCompliance
               SET complianceAppliedAt=NULL, lastError='temporary failure', updated=?""",
            (now + 2,),
        )
    assert ES._compliance_due_listing_ids(
        11, ["123"], database=database, now=now + 3
    ) == []
    assert ES._compliance_due_listing_ids(
        11, ["123"], database=database,
        now=now + 3 + ES.COMPLIANCE_REFRESH_SECONDS,
    ) == ["123"]


def test_trading_compliance_is_deferred_until_inventory_migration(monkeypatch):
    revised = []
    recorded = []
    location = SimpleNamespace(
        country="DE", city="Berlin", postal_code="10115",
        merchant_location_key="w3line_1_ebay_de",
    )
    route = EbayListingRoute(
        shop_id=1, ebay_id="111", ebay_account_id=1,
        marketplace_id="EBAY_DE", api_model="trading",
    )
    monkeypatch.setattr(
        ES, "get_shop_connection",
        lambda *args, **kwargs: SimpleNamespace(
            enabled=True, update_mode="api", account_id=1
        ),
    )
    monkeypatch.setattr(ES, "get_listing_routes", lambda *args, **kwargs: {"111": route})
    monkeypatch.setattr(ES, "get_shop_ebay_marketplace", lambda shop_id: "EBAY_DE")
    monkeypatch.setattr(ES, "get_marketplace_item_location", lambda *args, **kwargs: location)
    monkeypatch.setattr(ES, "ensure_marketplace_item_location", lambda *args, **kwargs: location)
    monkeypatch.setattr(ES, "_listing_source_brands", lambda *args, **kwargs: {"111": "VEVOR"})
    monkeypatch.setattr(ES, "get_listing_compliance", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        ES, "_vevor_policy_ids", lambda *args, **kwargs: {
            "paymentPolicyId": "pay-de",
            "fulfillmentPolicyId": "ship-de",
            "returnPolicyId": "return-de",
        },
    )
    monkeypatch.setattr(ES, "get_valid_access_token", lambda *args, **kwargs: "token")
    monkeypatch.setattr(ES, "load_ebay_config", lambda *args, **kwargs: object())
    monkeypatch.setattr(ES, "EbayInventoryClient", lambda *args, **kwargs: object())
    monkeypatch.setattr(
        ES, "LazyTaxonomyResolver",
        lambda *args, **kwargs: SimpleNamespace(
            get_or_refresh_category_aspects=lambda *args: ()
        ),
    )

    class Trading:
        def __init__(self, *args, **kwargs):
            pass

        def get_listing_content(self, ebay_id):
            return SimpleNamespace(
                category_id="184015", title="VEVOR item", description_html="old",
                images=(), aspects=(("Marke", "VEVOR"),),
                payment_policy_id="old-pay", fulfillment_policy_id="old-ship",
                return_policy_id="old-return",
            )

        def revise_fixed_price_content(self, ebay_id, **kwargs):
            revised.append((ebay_id, kwargs))

    monkeypatch.setattr(ES, "EbayClient", Trading)
    monkeypatch.setattr(
        ES, "record_compliance_applied",
        lambda *args, **kwargs: recorded.append(kwargs),
    )
    warnings = []

    calls = ES._apply_item_location_compliance(
        1, ["111"], database=":memory:", warnings=warnings
    )

    assert calls == 0
    assert revised == []
    assert recorded == []
    assert warnings == [
        "Listing 111: conformité différée jusqu'à la migration Inventory API"
    ]


def test_compliance_failure_never_blocks_price_and_stock_sync(tmp_path, monkeypatch):
    database = tmp_path / "database.db"
    ensure_core_parent_tables(database, shop_ids=(11,))
    with sqlite3.connect(database) as conn:
        conn.executescript("""
            CREATE TABLE ebayListingSyncState (
                shopId INTEGER, ebayId TEXT, quantity INTEGER, price TEXT,
                lastSyncedAt INTEGER, created INTEGER DEFAULT 0,
                updated INTEGER DEFAULT 0, PRIMARY KEY (shopId, ebayId)
            );
        """)
    monkeypatch.setattr(ES, "get_blocked_listing_ids", lambda *args, **kwargs: ())
    monkeypatch.setattr(
        ES, "_apply_item_location_compliance",
        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("taxonomy timeout")),
    )

    class Client:
        def revise_inventory(self, values):
            assert [value.item_id for value in values] == ["123"]
            return EbayUpdateResult(["123"], [], 1)

    result = ES.update_changed_shop_listings(
        11, [("Revise", "123", 1, 8)], client=Client(), database=database
    )

    assert result.updated_item_ids == ["123"]
    assert any("Compliance eBay différée" in warning for warning in result.warnings)


def test_inventory_compliance_drops_zero_weight_and_records_item_failure(monkeypatch):
    route = EbayListingRoute(1, "123", 7, "EBAY_FR", "inventory", "offer-1", "sku-1")
    definition = AspectDefinition(
        "Garantie fabricant", False, "FREE_TEXT", "SINGLE", ()
    )
    resolution = AspectResolution(
        "manufacturer_warranty", definition, "1 an", "1 an", "resolved"
    )
    payloads = []
    recorded = []

    class InventoryClient:
        def __init__(self, *args, **kwargs):
            pass

        def get_inventory_item(self, sku, marketplace_id):
            return {
                "packageWeightAndSize": {
                    "weight": {"value": 0.0, "unit": "KILOGRAM"},
                    "shippingIrregular": False,
                },
                "product": {"aspects": {}},
            }

        def create_or_replace_inventory_item(self, sku, payload, marketplace_id):
            payloads.append(payload)
            raise RuntimeError("temporary write failure")

    monkeypatch.setattr(
        ES, "get_shop_connection",
        lambda *args, **kwargs: SimpleNamespace(enabled=True, update_mode="api", account_id=7),
    )
    monkeypatch.setattr(ES, "get_listing_routes", lambda *args, **kwargs: {"123": route})
    monkeypatch.setattr(ES, "get_shop_ebay_marketplace", lambda shop_id: "EBAY_FR")
    monkeypatch.setattr(ES, "get_marketplace_item_location", lambda *args, **kwargs: None)
    monkeypatch.setattr(ES, "_listing_source_brands", lambda *args, **kwargs: {"123": "VEVOR"})
    monkeypatch.setattr(ES, "get_listing_compliance", lambda *args, **kwargs: None)
    monkeypatch.setattr(ES, "_listing_category_id", lambda *args, **kwargs: "179511")
    monkeypatch.setattr(ES, "resolve_warranty_aspect", lambda *args, **kwargs: resolution)
    monkeypatch.setattr(ES, "_vevor_policy_ids", lambda *args, **kwargs: None)
    monkeypatch.setattr(ES, "EbayInventoryClient", InventoryClient)
    monkeypatch.setattr(
        ES, "LazyTaxonomyResolver",
        lambda *args, **kwargs: SimpleNamespace(get_or_refresh_category_aspects=lambda *args: (definition,)),
    )
    monkeypatch.setattr(
        ES, "record_compliance_applied",
        lambda *args, **kwargs: recorded.append(kwargs),
    )
    warnings = []

    calls = ES._apply_item_location_compliance(
        1, ["123"], database=":memory:", warnings=warnings
    )

    assert calls == 0
    assert "packageWeightAndSize" not in payloads[0]
    assert recorded[-1]["error"] == "temporary write failure"
    assert warnings == ["Listing 123: conformité différée (temporary write failure)"]


def test_missing_inventory_route_is_recovered_from_existing_published_offer(tmp_path, monkeypatch):
    database = tmp_path / "routes.db"
    with sqlite3.connect(database) as conn:
        conn.execute(
            """CREATE TABLE ebayDiscoveredListings (
                   shopId INTEGER, ebayId TEXT, marketplaceId TEXT, sku TEXT,
                   remoteState TEXT
               )"""
        )
        conn.execute(
            "INSERT INTO ebayDiscoveredListings VALUES (1, '123', 'EBAY_DE', 'sku-1', 'active')"
        )
    saved = []
    monkeypatch.setattr(ES, "save_inventory_listing_route", lambda route, database: saved.append(route))
    offer = SimpleNamespace(offer_id="offer-1", listing_id="123")
    client = SimpleNamespace(get_offers=lambda sku, marketplace_id: (offer,))

    routes, warnings, calls = ES._reconcile_missing_inventory_routes(
        1, ["123"], {}, SimpleNamespace(account_id=7), client, database=database
    )

    assert routes["123"].offer_id == "offer-1"
    assert saved == [routes["123"]]
    assert calls == 1
    assert warnings == ["Listing 123: existing Inventory route recovered from eBay"]


def test_missing_inventory_route_reports_no_matching_offer_without_writing(tmp_path, monkeypatch):
    database = tmp_path / "routes.db"
    with sqlite3.connect(database) as conn:
        conn.execute(
            """CREATE TABLE ebayDiscoveredListings (
                   shopId INTEGER, ebayId TEXT, marketplaceId TEXT, sku TEXT,
                   remoteState TEXT
               )"""
        )
        conn.execute(
            "INSERT INTO ebayDiscoveredListings VALUES (1, '123', 'EBAY_US', 'sku-1', 'active')"
        )
    saved = []
    monkeypatch.setattr(ES, "save_inventory_listing_route", lambda route, database: saved.append(route))
    client = SimpleNamespace(get_offers=lambda sku, marketplace_id: ())

    routes, warnings, calls = ES._reconcile_missing_inventory_routes(
        1, ["123"], {}, SimpleNamespace(account_id=7), client, database=database
    )

    assert routes == {}
    assert saved == []
    assert calls == 1
    assert warnings == [
        "Listing 123: no unique published Inventory offer matched SKU sku-1 "
        "(offers=0); no eBay write was performed"
    ]
