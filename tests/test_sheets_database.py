from unittest.mock import Mock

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


def test_fetch_linked_products_returns_references(monkeypatch):
    monkeypatch.setattr(SD, "console", lambda *args, **kwargs: None)
    cursor = Mock()
    cursor.fetchall.return_value = [("REF1",), ("REF2",)]

    assert SD.fetch_linked_products(cursor, {"REF1", "REF2"}) == {"REF1", "REF2"}
    cursor.execute.assert_called_once()


def test_delete_orphaned_products_deletes_trackings_and_products(monkeypatch):
    monkeypatch.setattr(SD, "console", lambda *args, **kwargs: None)
    cursor = Mock()

    SD.delete_orphaned_products(cursor, {"REF1"})

    assert cursor.execute.call_count == 2
    assert cursor.execute.call_args_list[0].args[1] == ["REF1"]
    assert cursor.execute.call_args_list[1].args[1] == ["REF1"]


def test_delete_orphaned_products_skips_empty_input(monkeypatch):
    monkeypatch.setattr(SD, "console", lambda *args, **kwargs: None)
    cursor = Mock()

    SD.delete_orphaned_products(cursor, set())

    cursor.execute.assert_not_called()


def test_process_clean_up_orphaned_products_deletes_only_unlinked(monkeypatch):
    monkeypatch.setattr(SD, "console", lambda *args, **kwargs: None)
    monkeypatch.setattr(SD, "fetch_linked_products", Mock(return_value={"REF1"}))
    monkeypatch.setattr(SD, "delete_orphaned_products", Mock())
    cursor = Mock()

    SD.process_clean_up_orphaned_products(cursor, {"REF1", "REF2"})

    SD.fetch_linked_products.assert_called_once_with(cursor, {"REF1", "REF2"})
    SD.delete_orphaned_products.assert_called_once_with(cursor, {"REF2"})


def test_process_clean_up_orphaned_products_handles_empty_and_errors(monkeypatch):
    monkeypatch.setattr(SD, "console", lambda *args, **kwargs: None)
    monkeypatch.setattr(SD, "fetch_linked_products", Mock(side_effect=RuntimeError("boom")))
    monkeypatch.setattr(SD, "delete_orphaned_products", Mock())

    SD.process_clean_up_orphaned_products(Mock(), set())
    SD.process_clean_up_orphaned_products(Mock(), {"REF1"})

    SD.delete_orphaned_products.assert_not_called()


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


def test_update_shop_listing_database_commits_operations(monkeypatch):
    monkeypatch.setattr(SD, "console", lambda *args, **kwargs: None)
    conn = FakeConnection()
    conn.cursor_obj.fetchall.return_value = []
    monkeypatch.setattr(SD.sqlite3, "connect", Mock(return_value=conn))
    monkeypatch.setattr(SD, "retry_operation", lambda operation, *args: operation(*args))
    monkeypatch.setattr(SD, "initialize_confirmed_listing_associations", Mock())
    reconcile = Mock(return_value=Mock(linked=1, untracked=0, conflicts=0))
    monkeypatch.setattr(SD, "reconcile_discovered_listing_links", reconcile)

    SD.update_shop_listing_database("7", [(1, 1.2, 3, 0, 4, 7)], [(7, 4, 1, 1.2, 3)], {"REF"})

    assert conn.commit.called
    assert conn.close.called
    assert conn.cursor_obj.executemany.call_count == 2
    assert conn.cursor_obj.execute.called
    reconcile.assert_called_once_with(7, database=SD.DATABASE)
    SD.initialize_confirmed_listing_associations.assert_called_once_with(SD.DATABASE)


def test_update_shop_listing_database_rolls_back_on_error(monkeypatch):
    monkeypatch.setattr(SD, "console", lambda *args, **kwargs: None)
    conn = FakeConnection()
    conn.cursor_obj.fetchall.return_value = []
    monkeypatch.setattr(SD.sqlite3, "connect", Mock(return_value=conn))
    monkeypatch.setattr(SD, "initialize_confirmed_listing_associations", Mock())

    def fail(operation, *args):
        raise RuntimeError("boom")

    monkeypatch.setattr(SD, "retry_operation", fail)

    try:
        SD.update_shop_listing_database("7", [], [], set())
    except RuntimeError:
        pass
    else:
        raise AssertionError("Expected RuntimeError")

    assert conn.rollback.called
    assert conn.close.called


def test_update_shop_products_database_inserts_without_deletes(monkeypatch):
    monkeypatch.setattr(SD, "console", lambda *args, **kwargs: None)
    conn = FakeConnection()
    monkeypatch.setattr(SD.sqlite3, "connect", Mock(return_value=conn))
    monkeypatch.setattr(SD.product_records, "insert_products", Mock())
    monkeypatch.setattr(SD.product_records, "insert_catalog_products", Mock())

    SD.update_shop_products_database("7", [(42, 99, 1, 1)], [("https://tracked.test/new", 42)], set())

    SD.product_records.insert_products.assert_called_once_with([("https://tracked.test/new", 42)])
    SD.product_records.insert_catalog_products.assert_called_once_with([(42, 99, 1, 1)], conn.cursor_obj)
    assert conn.commit.called
    assert conn.close.called


def test_update_shop_products_database_deletes_catalog_products(monkeypatch):
    monkeypatch.setattr(SD, "console", lambda *args, **kwargs: None)
    conn = FakeConnection()
    monkeypatch.setattr(SD.sqlite3, "connect", Mock(return_value=conn))
    monkeypatch.setattr(SD, "process_clean_up_orphaned_products", Mock())

    SD.update_shop_products_database("7", [], [], {"REF"})

    conn.cursor_obj.execute.assert_called_once()
    assert conn.cursor_obj.execute.call_args.args[1] == ["7", "7", "7", "REF"]
    SD.process_clean_up_orphaned_products.assert_called_once_with(conn.cursor_obj, {"REF"})
    assert conn.commit.called


def test_update_shop_parameters_database_updates_row(monkeypatch):
    monkeypatch.setattr(SD, "console", lambda *args, **kwargs: None)
    monkeypatch.setattr(SD, "log_activity", Mock())
    conn = FakeConnection()
    monkeypatch.setattr(SD.sqlite3, "connect", Mock(return_value=conn))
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
