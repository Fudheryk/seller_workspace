import projects.seller_workspace.shop.sheet_actions as actions


def test_generate_export_refreshes_configuration_without_triggering_scrape(monkeypatch):
    spreadsheet = object()
    calls = []
    monkeypatch.setattr(actions, "fetch_shop_listing_sheet", lambda value: ["listing"])
    monkeypatch.setattr(actions, "fetch_shop_sales_sheet", lambda value: ["sales"])
    monkeypatch.setattr(actions, "fetch_shop_parameters_sheet", lambda value: {"currency_code": "EUR"})
    monkeypatch.setattr(actions, "process_shop_listing", lambda shop_id, data: ([], [], []))
    monkeypatch.setattr(
        actions,
        "update_shop_listing_database",
        lambda shop_id, update, insert, delete: calls.append("listing-db"),
    )
    monkeypatch.setattr(actions, "update_shop_parameters_database", lambda *args: calls.append("parameters-db"))
    monkeypatch.setattr(actions, "update_shop_payments_sheet", lambda *args: ([], "price"))
    monkeypatch.setattr(actions, "amount_due_from_payment_rows", lambda rows, currency: "due")
    monkeypatch.setattr(actions, "update_shop_products_sheet", lambda *args: calls.append("products-sheet"))
    monkeypatch.setattr(actions, "update_shop_listing_sheet", lambda *args, **kwargs: calls.append("listing-sheet"))
    monkeypatch.setattr(actions, "send_shop_csv_export", lambda shop_id: calls.append("csv-email") or 0)

    assert actions.generate_export(11, spreadsheet) == 0
    assert calls == ["listing-db", "parameters-db", "products-sheet", "listing-sheet", "csv-email"]


def test_manual_csv_export_is_independent_from_api_mode(monkeypatch):
    calls = []
    monkeypatch.setattr(actions, "generate_shop_export", lambda shop_id: "export.csv")
    monkeypatch.setattr(actions, "send_export", lambda shop_id, path: calls.append(("email", shop_id, path)))
    monkeypatch.setattr(actions, "delete_file", lambda path: calls.append(("delete", path)))

    assert actions.send_shop_csv_export(11) == 0
    assert calls == [("email", 11, "export.csv"), ("delete", "export.csv")]
