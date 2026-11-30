import sqlite3
import json
from datetime import datetime
from types import SimpleNamespace

import pytest

import projects.seller_workspace.services.ebay.listing_removal as removal
from projects.seller_workspace.services.ebay.listing.models import ListingContractError
from projects.seller_workspace.tests.sqlite_test_support import ensure_core_parent_tables


def _confirmations(count):
    return {
        "selectionReviewed": True,
        "permanentRemovalAccepted": True,
        "phrase": f"DELETE {count}",
    }


def test_low_availability_keeps_the_business_reason_in_audit(tmp_path, monkeypatch):
    events = []
    monkeypatch.setattr(
        removal,
        "purge_ended_listing_references",
        lambda *args, **kwargs: {"removed": True},
    )
    monkeypatch.setattr(
        removal,
        "record_activity_event",
        lambda *args, **kwargs: events.append(kwargs),
    )

    database = tmp_path / "removal.db"
    ensure_core_parent_tables(database, shop_ids=(1,))
    removal._record_local_removals(1, ["123"], "LowAvailability", database)

    assert events[0]["after"]["endingReason"] == "LowAvailability"
    assert events[0]["details"]["ebayEndingReason"] == "NotAvailable"


def test_low_visibility_keeps_the_business_reason_in_audit(tmp_path, monkeypatch):
    events = []
    monkeypatch.setattr(
        removal,
        "purge_ended_listing_references",
        lambda *args, **kwargs: {"removed": True},
    )
    monkeypatch.setattr(
        removal,
        "record_activity_event",
        lambda *args, **kwargs: events.append(kwargs),
    )

    database = tmp_path / "removal.db"
    ensure_core_parent_tables(database, shop_ids=(1,))
    removal._record_local_removals(1, ["124"], "LowVisibility", database)

    assert events[0]["after"]["endingReason"] == "LowVisibility"
    assert events[0]["details"]["ebayEndingReason"] == "OtherListingError"


def test_unsupported_supplier_monitoring_keeps_the_business_reason_in_audit(tmp_path, monkeypatch):
    events = []
    monkeypatch.setattr(
        removal,
        "purge_ended_listing_references",
        lambda *args, **kwargs: {"removed": True},
    )
    monkeypatch.setattr(
        removal,
        "record_activity_event",
        lambda *args, **kwargs: events.append(kwargs),
    )

    database = tmp_path / "removal.db"
    ensure_core_parent_tables(database, shop_ids=(1,))
    removal._record_local_removals(
        1,
        ["125"],
        "SupplierMonitoringUnsupported",
        database,
        operator_comment="Amazon Germany is outside the current Supplier Monitor scope",
    )

    assert events[0]["after"]["endingReason"] == "SupplierMonitoringUnsupported"
    assert events[0]["details"]["ebayEndingReason"] == "NotAvailable"
    assert events[0]["details"]["operatorComment"] == (
        "Amazon Germany is outside the current Supplier Monitor scope"
    )


def test_cost_too_high_keeps_the_business_reason_in_audit(tmp_path, monkeypatch):
    events = []
    monkeypatch.setattr(
        removal,
        "purge_ended_listing_references",
        lambda *args, **kwargs: {"removed": True},
    )
    monkeypatch.setattr(
        removal,
        "record_activity_event",
        lambda *args, **kwargs: events.append(kwargs),
    )

    database = tmp_path / "removal.db"
    ensure_core_parent_tables(database, shop_ids=(1,))
    removal._record_local_removals(1, ["456"], "CostTooHigh", database)

    assert events[0]["after"]["endingReason"] == "CostTooHigh"
    assert events[0]["details"]["ebayEndingReason"] == "NotAvailable"


def test_require_compliance_keeps_the_business_reason_in_audit(tmp_path, monkeypatch):
    events = []
    monkeypatch.setattr(
        removal,
        "purge_ended_listing_references",
        lambda *args, **kwargs: {"removed": True},
    )
    monkeypatch.setattr(
        removal,
        "record_activity_event",
        lambda *args, **kwargs: events.append(kwargs),
    )

    database = tmp_path / "removal.db"
    ensure_core_parent_tables(database, shop_ids=(1,))
    removal._record_local_removals(1, ["789"], "RequireCompliance", database)

    assert events[0]["after"]["endingReason"] == "RequireCompliance"
    assert events[0]["details"]["ebayEndingReason"] == "OtherListingError"


def test_confirmed_ebay_end_time_is_preserved_with_its_provenance(tmp_path, monkeypatch):
    events = []
    monkeypatch.setattr(
        removal,
        "purge_ended_listing_references",
        lambda *args, **kwargs: {"removed": True},
    )
    monkeypatch.setattr(
        removal,
        "record_activity_event",
        lambda *args, **kwargs: events.append(kwargs),
    )
    database = tmp_path / "removal.db"
    ensure_core_parent_tables(database, shop_ids=(1,))

    removal._record_local_removals(
        1,
        ["123"],
        "NotAvailable",
        database,
        confirmed_ends={
            "123": {
                "endTime": "2026-11-14T08:15:30Z",
                "endSource": "trading.EndItems.EndTime",
            }
        },
    )

    expected = int(datetime.fromisoformat("2026-11-14T08:15:30+00:00").timestamp())
    with sqlite3.connect(database) as conn:
        occurred_at, details_json = conn.execute(
            "SELECT occurredAt, detailsJson FROM ebayListingHistory "
            "WHERE shopId=1 AND ebayId='123' AND state='manual_ended'"
        ).fetchone()
    details = json.loads(details_json)
    assert occurred_at == expected
    assert details["endConfirmed"] is True
    assert details["endSource"] == "trading.EndItems.EndTime"
    assert details["endTime"] == "2026-11-14T08:15:30Z"
    assert events[0]["created_at"] == expected
    assert events[0]["details"]["endSource"] == "trading.EndItems.EndTime"


def test_require_compliance_requires_an_operator_comment_before_any_lookup(tmp_path, monkeypatch):
    monkeypatch.setattr(
        removal,
        "get_shop_connection",
        lambda *args, **kwargs: pytest.fail("shop lookup must not run"),
    )

    with pytest.raises(ListingContractError, match="operator comment is required"):
        removal.remove_shop_listings(
            1,
            ["123"],
            "RequireCompliance",
            confirmations=_confirmations(1),
            database=tmp_path / "removal.db",
        )


@pytest.mark.parametrize(
    ("confirmations", "message"),
    [
        ({}, "confirmation 1/3"),
        (
            {"selectionReviewed": True},
            "confirmation 2/3",
        ),
        (
            {
                "selectionReviewed": True,
                "permanentRemovalAccepted": True,
                "phrase": "DELETE 1",
            },
            "confirmation 3/3",
        ),
    ],
)
def test_bulk_removal_requires_all_three_confirmations_before_any_lookup(
    tmp_path, monkeypatch, confirmations, message
):
    monkeypatch.setattr(
        removal,
        "get_shop_connection",
        lambda *args, **kwargs: pytest.fail("shop lookup must not run"),
    )

    with pytest.raises(ListingContractError, match=message):
        removal.remove_shop_listings(
            1,
            ["111", "222"],
            "NotAvailable",
            confirmations=confirmations,
            database=tmp_path / "removal.db",
        )


def test_bulk_removal_routes_trading_and_inventory_and_updates_local_view(tmp_path, monkeypatch):
    database = tmp_path / "removal.db"
    ensure_core_parent_tables(database, shop_ids=(1, 11))
    with sqlite3.connect(database) as conn:
        conn.executescript(
            """
            CREATE TABLE ebayDiscoveredListings (
                shopId INTEGER, ebayId TEXT, marketplaceId TEXT, apiModel TEXT,
                remoteState TEXT, currency TEXT, updated INTEGER,
                PRIMARY KEY(shopId, ebayId)
            );
            CREATE TABLE ebayListingRoutes (
                shopId INTEGER, ebayId TEXT, ebayAccountId INTEGER, marketplaceId TEXT,
                apiModel TEXT, offerId TEXT, sku TEXT
            );
            CREATE TABLE listings (shopId INTEGER, productId INTEGER, ebayId INTEGER);
            INSERT INTO ebayDiscoveredListings VALUES
                (1, '111', 'EBAY_DE', 'trading', 'active', 'EUR', 1),
                (1, '222', 'EBAY_FR', 'inventory', 'active', 'EUR', 1);
            INSERT INTO ebayListingRoutes VALUES
                (1, '111', 7, 'EBAY_DE', 'trading', NULL, NULL),
                (1, '222', 7, 'EBAY_FR', 'inventory', 'offer-222', 'sku-222');
            INSERT INTO listings VALUES (1, 10, 111);
            """
        )
    calls = []
    monkeypatch.setattr(removal, "get_shop_connection", lambda *args, **kwargs: SimpleNamespace(account_id=7))
    monkeypatch.setattr(removal, "load_ebay_config", lambda *args: object())
    monkeypatch.setattr(removal, "get_valid_access_token", lambda *args, **kwargs: "token")
    monkeypatch.setattr(removal, "record_activity_event", lambda *args, **kwargs: calls.append(("activity", args[3])))

    class Trading:
        def __init__(self, *args, **kwargs):
            pass

        def end_listings(self, item_ids, reason):
            calls.append(("trading", item_ids, reason))
            return SimpleNamespace(ended_item_ids=["111"], errors={}, calls=1)

    class Inventory:
        def __init__(self, *args, **kwargs):
            pass

        def delete_offer(self, offer_id, marketplace_id):
            calls.append(("inventory", offer_id, marketplace_id))

    monkeypatch.setattr(removal, "EbayClient", Trading)
    monkeypatch.setattr(removal, "EbayInventoryClient", Inventory)

    result = removal.remove_shop_listings(
        1,
        ["111", "222"],
        "Ineffective",
        confirmations=_confirmations(2),
        database=database,
    )

    assert result.ended_item_ids == ("111", "222")
    assert result.errors == {}
    assert result.calls == 2
    assert ("trading", ["111"], "OtherListingError") in calls
    assert ("inventory", "offer-222", "EBAY_FR") in calls
    with sqlite3.connect(database) as conn:
        assert conn.execute(
            "SELECT 1 FROM ebayDiscoveredListings WHERE ebayId='111'"
        ).fetchone() is None
        assert conn.execute(
            "SELECT 1 FROM ebayDiscoveredListings WHERE ebayId='222'"
        ).fetchone() is None
        assert conn.execute("SELECT 1 FROM listings").fetchone() is None
        assert conn.execute("SELECT 1 FROM ebayListingRoutes").fetchone() is None


def test_bulk_removal_rejects_inactive_or_unknown_items_without_api_calls(tmp_path, monkeypatch):
    database = tmp_path / "removal.db"
    ensure_core_parent_tables(database, shop_ids=(1, 11))
    with sqlite3.connect(database) as conn:
        conn.executescript(
            """
            CREATE TABLE ebayDiscoveredListings (
                shopId INTEGER, ebayId TEXT, marketplaceId TEXT, apiModel TEXT,
                remoteState TEXT, currency TEXT, updated INTEGER,
                PRIMARY KEY(shopId, ebayId)
            );
            CREATE TABLE ebayListingRoutes (
                shopId INTEGER, ebayId TEXT, ebayAccountId INTEGER, marketplaceId TEXT,
                apiModel TEXT, offerId TEXT, sku TEXT
            );
            CREATE TABLE listings (shopId INTEGER, productId INTEGER, ebayId INTEGER);
            INSERT INTO ebayDiscoveredListings VALUES
                (1, '111', 'EBAY_DE', 'trading', 'ended', 'EUR', 1);
            """
        )
    monkeypatch.setattr(removal, "get_shop_connection", lambda *args, **kwargs: SimpleNamespace(account_id=7))

    result = removal.remove_shop_listings(
        1,
        ["111", "999"],
        "NotAvailable",
        confirmations=_confirmations(2),
        database=database,
    )

    assert result.ended_item_ids == ()
    assert set(result.errors) == {"111", "999"}
    assert result.calls == 0


def test_bulk_removal_recovers_legacy_australian_marketplace(tmp_path, monkeypatch):
    database = tmp_path / "removal.db"
    ensure_core_parent_tables(database, shop_ids=(1, 11))
    with sqlite3.connect(database) as conn:
        conn.executescript(
            """
            CREATE TABLE ebayDiscoveredListings (
                shopId INTEGER, ebayId TEXT, marketplaceId TEXT, apiModel TEXT,
                remoteState TEXT, currency TEXT, updated INTEGER,
                PRIMARY KEY(shopId, ebayId)
            );
            CREATE TABLE ebayListingRoutes (
                shopId INTEGER, ebayId TEXT, ebayAccountId INTEGER, marketplaceId TEXT,
                apiModel TEXT, offerId TEXT, sku TEXT
            );
            CREATE TABLE listings (shopId INTEGER, productId INTEGER, ebayId INTEGER);
            INSERT INTO ebayDiscoveredListings VALUES
                (1, '396717473124', 'EBAY_UNKNOWN', 'trading', 'active', 'AUD', 1);
            """
        )
    calls = []
    monkeypatch.setattr(
        removal, "get_shop_connection",
        lambda *args, **kwargs: SimpleNamespace(account_id=7),
    )
    monkeypatch.setattr(
        removal, "get_ebay_marketplace_site_id",
        lambda marketplace_id: calls.append(("site", marketplace_id)) or 15,
    )
    monkeypatch.setattr(removal, "load_ebay_config", lambda *args: object())
    monkeypatch.setattr(removal, "get_valid_access_token", lambda *args, **kwargs: "token")
    monkeypatch.setattr(removal, "record_activity_event", lambda *args, **kwargs: None)

    class Trading:
        def __init__(self, *args, **kwargs):
            pass

        def end_listings(self, item_ids, reason):
            calls.append(("trading", item_ids, reason))
            return SimpleNamespace(
                ended_item_ids=["396717473124"], errors={}, calls=1
            )

    monkeypatch.setattr(removal, "EbayClient", Trading)

    result = removal.remove_shop_listings(
        1,
        ["396717473124"],
        "NotAvailable",
        confirmations=_confirmations(1),
        database=database,
    )

    assert result.ended_item_ids == ("396717473124",)
    assert result.errors == {}
    assert ("site", "EBAY_AU") in calls
