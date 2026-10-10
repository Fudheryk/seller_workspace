import argparse

import projects.seller_workspace.core.lock_watch as LLW
from projects.seller_workspace.core.logging import LogLevel, console
from projects.seller_workspace.providers import aliexpress as AE
from projects.seller_workspace.services.credentials import get_shop_credentials
from projects.seller_workspace.sheets.connection import connect_spreadsheet
from projects.seller_workspace.sheets.fetch import fetch_shop_generate_links_sheet, fetch_shop_parameters_sheet
from projects.seller_workspace.sheets.generate_links import generate_AE_product_urls
from projects.seller_workspace.shop.repository import get_shop_from_token, is_active_shop, is_valid_token_shop
from projects.seller_workspace.shop.sheet_actions import update_shop_generate_links_sheet


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Generate links and update the shop Google Sheet.")
    parser.add_argument("--token", type=str, help="Shop token")
    parser.add_argument("--test", action="store_true", help="Enable test mode")
    parser.add_argument("-v", "--verbose", action="store_false", help="Enable verbose mode")
    return parser.parse_args(argv)


def load_aliexpress_tokens():
    AE.ACCESS_TOKEN, AE.REFRESH_TOKEN = AE.load_tokens()
    console(LogLevel.INFO, "Tokens AliExpress charges avec succes", False)


def run_generate_links(token, is_test_mode=False):
    if not is_valid_token_shop(token):
        console(LogLevel.ERROR, "Token shop invalide", True)
        return 1

    shop_id = get_shop_from_token(token)
    if not shop_id:
        console(LogLevel.ERROR, "Impossible de determiner le shop_id", True)
        return 1

    if LLW.check_existing_lock(LLW.LOCK_SHOP_GENERATE_LINKS, shop_id) or not LLW.create_lock(
        LLW.LOCK_SHOP_GENERATE_LINKS, "start", shop_id
    ):
        console(LogLevel.WARN, f"Lock deja present pour le shop {shop_id}, abandon.", False)
        return 0

    try:
        if not is_active_shop(shop_id):
            console(LogLevel.WARN, f"Shop {shop_id} inactif", False)
            return 0

        creds = get_shop_credentials(shop_id)
        spreadsheet_access = connect_spreadsheet(creds, shop_id)
        if not spreadsheet_access:
            console(LogLevel.ERROR, "Impossible de se connecter a la Google Sheet du shop", True)
            return 1

        generate_links_data = fetch_shop_generate_links_sheet(spreadsheet_access)
        sheet_sales_parameters = fetch_shop_parameters_sheet(spreadsheet_access)
        generated_urls = generate_AE_product_urls(
            generate_links_data,
            sheet_sales_parameters["currency_code"],
            sheet_sales_parameters["shipping_country"],
            sheet_sales_parameters["aliexpress_lang"],
        )
        update_shop_generate_links_sheet(spreadsheet_access, generated_urls)
        return 0
    finally:
        LLW.remove_lock(LLW.LOCK_SHOP_GENERATE_LINKS, shop_id)


def main(argv=None):
    args = parse_args(argv)
    try:
        load_aliexpress_tokens()
    except Exception as e:
        console(LogLevel.ERROR, f"Impossible de charger les tokens AliExpress : {e}", True)
        return 1
    return run_generate_links(args.token, args.test)
