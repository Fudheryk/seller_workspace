import argparse

import projects.seller_workspace.core.lock_watch as LLW
from projects.seller_workspace.core.logging import LogLevel, console
from projects.seller_workspace.services.credentials import get_shop_credentials
from projects.seller_workspace.sheets.connection import connect_spreadsheet
from projects.seller_workspace.shop.repository import get_shop_from_token, is_active_shop, is_valid_token_shop


def parse_token_args(description, argv=None):
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--token", type=str, help="Shop token")
    parser.add_argument("--test", action="store_true", help="Enable test mode")
    parser.add_argument("-v", "--verbose", action="store_false", help="Enable verbose mode")
    return parser.parse_args(argv)


def run_shop_spreadsheet_action(token, action, lock=LLW.LOCK_SHOP_SCRAP):
    if not is_valid_token_shop(token):
        console(LogLevel.ERROR, "Token shop invalide", True)
        return 1

    shop_id = get_shop_from_token(token)
    if not shop_id:
        console(LogLevel.ERROR, "Impossible de determiner le shop_id", True)
        return 1

    if LLW.check_existing_lock(lock, shop_id) or not LLW.create_lock(lock, "start", shop_id):
        console(LogLevel.WARN, f"Lock deja present pour le shop {shop_id}", True)
        return 0

    try:
        if not is_active_shop(shop_id):
            console(LogLevel.WARN, f"Shop {shop_id} inactif", True)
            return 0

        creds = get_shop_credentials(shop_id)
        spreadsheet_access = connect_spreadsheet(creds, shop_id)
        if not spreadsheet_access:
            console(LogLevel.ERROR, "Impossible de se connecter a la Google Sheet", True)
            return 1

        console(LogLevel.INFO, "Connected to the shop's spreadsheet", False)
        return action(shop_id, spreadsheet_access)
    finally:
        LLW.remove_lock(lock, shop_id)
