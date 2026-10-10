import gspread

from projects.seller_workspace.core.logging import LogLevel, console


def connect_spreadsheet(creds, shop_id, spreadsheet_id_provider=None, gspread_module=gspread):
    console(LogLevel.INFO, f"Connection to the shop {shop_id}'s spreadsheet", False)
    if spreadsheet_id_provider is None:
        from projects.seller_workspace.sheets.shop_repository import get_shop_spreadsheet

        spreadsheet_id_provider = get_shop_spreadsheet

    gsheet_id = spreadsheet_id_provider(shop_id)
    console(LogLevel.INFO, f"Spreadsheet ID: {gsheet_id}", False)
    spreadsheet_access = None
    if creds:
        client = gspread_module.authorize(creds)
        spreadsheet_access = client.open_by_key(gsheet_id)
    return spreadsheet_access
