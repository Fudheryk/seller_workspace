from unittest.mock import Mock

import projects.seller_workspace.sheets.connection as SC


def test_connect_spreadsheet_returns_none_without_credentials(monkeypatch):
    monkeypatch.setattr(SC, "console", lambda *args, **kwargs: None)
    gspread_module = Mock()

    assert (
        SC.connect_spreadsheet(
            None,
            "shop-1",
            spreadsheet_id_provider=Mock(return_value="sheet-id"),
            gspread_module=gspread_module,
        )
        is None
    )
    gspread_module.authorize.assert_not_called()


def test_connect_spreadsheet_opens_sheet_with_credentials(monkeypatch):
    monkeypatch.setattr(SC, "console", lambda *args, **kwargs: None)
    client = Mock()
    client.open_by_key.return_value = "spreadsheet"
    gspread_module = Mock(authorize=Mock(return_value=client))
    spreadsheet_id_provider = Mock(return_value="sheet-id")

    result = SC.connect_spreadsheet(
        "creds",
        "shop-1",
        spreadsheet_id_provider=spreadsheet_id_provider,
        gspread_module=gspread_module,
    )

    assert result == "spreadsheet"
    spreadsheet_id_provider.assert_called_once_with("shop-1")
    gspread_module.authorize.assert_called_once_with("creds")
    client.open_by_key.assert_called_once_with("sheet-id")


def test_connect_spreadsheet_uses_default_spreadsheet_provider(monkeypatch):
    monkeypatch.setattr(SC, "console", lambda *args, **kwargs: None)
    client = Mock()
    client.open_by_key.return_value = "spreadsheet"
    gspread_module = Mock(authorize=Mock(return_value=client))

    import projects.seller_workspace.sheets.shop_repository as shop_repository

    monkeypatch.setattr(shop_repository, "get_shop_spreadsheet", Mock(return_value="sheet-id"))

    assert SC.connect_spreadsheet("creds", 7, gspread_module=gspread_module) == "spreadsheet"
    shop_repository.get_shop_spreadsheet.assert_called_once_with(7)
