import json
import os

import gspread
import pytest
from google.oauth2.service_account import Credentials as ServiceAccountCredentials

from projects.seller_workspace.services.credentials import SCOPES, get_shop_credentials
from projects.seller_workspace.sheets.fetch import (
    fetch_shop_listing_sheet,
    fetch_shop_parameters_sheet,
    fetch_shop_products_sheet,
    fetch_shop_sales_sheet,
)

pytestmark = [pytest.mark.integration, pytest.mark.gsheet]

DEFAULT_SPREADSHEET_ID = "1wxSzgw9GXXune3RuLuIAu1TXLJ_jBx6NW9HxU_XS4ns"
REQUIRED_WORKSHEETS = {"Produits", "Listing", "Ventes", "Paramètres", "Paiements"}
PAYMENTS_HEADERS = ["Année", "Mois", "Montant", "Facture", "Statut", "Date"]


def _e2e_enabled():
    return os.getenv("GSHEET_E2E", "").lower() in {"1", "true", "yes"}


def _service_account_credentials_from_env():
    raw_json = os.getenv("GSHEET_E2E_SERVICE_ACCOUNT_JSON")
    if raw_json:
        return ServiceAccountCredentials.from_service_account_info(json.loads(raw_json), scopes=SCOPES)

    json_path = os.getenv("GSHEET_E2E_SERVICE_ACCOUNT_FILE")
    if json_path:
        return ServiceAccountCredentials.from_service_account_file(json_path, scopes=SCOPES)

    shop_id = os.getenv("GSHEET_E2E_SHOP_ID")
    if shop_id:
        creds = get_shop_credentials(shop_id)
        if creds:
            return creds

    pytest.skip(
        "Google Sheet E2E credentials missing. Set GSHEET_E2E_SERVICE_ACCOUNT_JSON, "
        "GSHEET_E2E_SERVICE_ACCOUNT_FILE, or GSHEET_E2E_SHOP_ID."
    )


@pytest.fixture(scope="module")
def spreadsheet():
    if not _e2e_enabled():
        pytest.skip("Set GSHEET_E2E=1 to run Google Sheet E2E tests.")

    spreadsheet_id = os.getenv("GSHEET_E2E_SPREADSHEET_ID", DEFAULT_SPREADSHEET_ID)
    creds = _service_account_credentials_from_env()
    return gspread.authorize(creds).open_by_key(spreadsheet_id)


def test_gsheet_e2e_opens_expected_workbook(spreadsheet):
    worksheet_titles = {worksheet.title for worksheet in spreadsheet.worksheets()}

    assert spreadsheet.id == os.getenv("GSHEET_E2E_SPREADSHEET_ID", DEFAULT_SPREADSHEET_ID)
    assert REQUIRED_WORKSHEETS <= worksheet_titles


def test_gsheet_e2e_current_layout_is_readable(spreadsheet):
    parameters = fetch_shop_parameters_sheet(spreadsheet)
    sales = fetch_shop_sales_sheet(spreadsheet)
    listing = fetch_shop_listing_sheet(spreadsheet)
    product_urls = fetch_shop_products_sheet(spreadsheet)
    payments = spreadsheet.worksheet("Paiements")
    payment_headers = payments.row_values(1)
    payment_first_row = payments.row_values(2)

    assert {"email", "currency_code", "shipping_country", "aliexpress_lang"} <= parameters.keys()
    assert parameters["currency_code"]
    assert parameters["shipping_country"]
    assert "shippingDelay" in sales
    assert {"default_quantity", "pending_order_max", "listing_data"} <= listing.keys()
    assert isinstance(listing["listing_data"], list)
    assert isinstance(product_urls, list)
    assert payment_headers[: len(PAYMENTS_HEADERS)] == PAYMENTS_HEADERS
    assert len(payment_first_row) == len(PAYMENTS_HEADERS)
    assert payment_first_row[4] in {"Payé", "Impayé"}
