from unittest.mock import Mock

import pytest

import projects.seller_workspace.sheets.database as SD


def test_listing_helpers_return_zero_when_no_work(monkeypatch):
    monkeypatch.setattr(SD, "console", lambda *args, **kwargs: None)
    cursor = Mock()

    assert SD.update_listings(cursor, []) == 0
    assert SD.insert_listings(cursor, []) == 0
    assert SD.delete_listings(cursor, "7", set()) == 0
    cursor.executemany.assert_not_called()
    cursor.execute.assert_not_called()


def test_listing_helpers_execute_expected_queries(monkeypatch):
    monkeypatch.setattr(SD, "console", lambda *args, **kwargs: None)
    cursor = Mock(rowcount=2)

    assert SD.update_listings(cursor, [(1, 1.2, 3, 0, 4, 7)]) == 2
    assert SD.insert_listings(cursor, [(7, 4, 1, 1.2, 3)]) == 2
    assert SD.delete_listings(cursor, "7", {"REF"}) == 2

    assert cursor.executemany.call_count == 2
    cursor.execute.assert_called_once()
    assert cursor.execute.call_args.args[1] == ["7", "REF"]
    assert "ebayConfirmedListingAssociations" in cursor.execute.call_args.args[0]


def test_confirmed_ui_association_wins_over_historical_gsheet_rows(monkeypatch):
    monkeypatch.setattr(SD, "console", lambda *args, **kwargs: None)
    cursor = Mock()
    cursor.fetchall.return_value = [("999", 10)]
    updates = [
        (999, 3, 1, 0, 10, 7),
        (111, 3, 1, 0, 20, 7),
        (111, 3, 1, 0, 10, 7),
    ]
    inserts = [
        (7, 10, 999, 3, 1),
        (7, 20, 111, 3, 1),
        (7, 10, 111, 3, 1),
    ]

    safe_updates, safe_inserts = SD.preserve_confirmed_listing_associations(
        cursor, 7, updates, inserts
    )

    assert safe_updates == [updates[1]]
    assert safe_inserts == [inserts[1]]


class FakeConnection:
    def __init__(self, cursor=None):
        self.cursor_obj = cursor or Mock(rowcount=1)
        self.commit = Mock()
        self.rollback = Mock()
        self.close = Mock()

    def cursor(self):
        return self.cursor_obj

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def test_update_shop_listing_database_rejects_retired_sheet_source():
    with pytest.raises(SD.LegacySpreadsheetSourceDisabled):
        SD.update_shop_listing_database(
            "7", [(1, 1.2, 3, 0, 4, 7)], [(7, 4, 1, 1.2, 3)], {"REF"}
        )


def test_update_shop_products_database_rejects_retired_sheet_source():
    with pytest.raises(SD.LegacySpreadsheetSourceDisabled):
        SD.update_shop_products_database(
            "7", [(42, 99, 1, 1)], [("https://tracked.test/new", 42)], set()
        )


def test_update_shop_parameters_database_updates_row(monkeypatch):
    monkeypatch.setattr(SD, "console", lambda *args, **kwargs: None)
    monkeypatch.setattr(SD, "log_activity", Mock())
    conn = FakeConnection()
    monkeypatch.setattr(SD, "connect_database", Mock(return_value=conn))
    pricing = Mock()
    monkeypatch.setattr("projects.seller_workspace.services.ebay.listing.shop_pricing.upsert_shop_listing_pricing", pricing)

    SD.update_shop_parameters_database(
        "7",
        {"default_quantity": "3", "pending_order_max": "5"},
        {"shippingDelay": "48"},
        {"email": "shop@example.test", "currency_code": "GBP", "default_margin": "1.5"},
    )

    conn.cursor_obj.execute.assert_called_once()
    assert conn.cursor_obj.execute.call_args.args[1] == ("shop@example.test", "48", "3", "5", "7")
    assert conn.commit.called
    pricing.assert_not_called()
