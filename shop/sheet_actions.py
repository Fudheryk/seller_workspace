import os
import re
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation

import pytz
from gspread.utils import ValidationConditionType

from projects.seller_workspace.core.database import DATABASE, sqlite3
from projects.seller_workspace.core.logging import LogLevel, console
from projects.seller_workspace.providers import aliexpress as AE
from projects.seller_workspace.services.backup import delete_file
from projects.seller_workspace.services.ebay import EbayApiError, EbayConfigurationError, is_ebay_api_configured
from projects.seller_workspace.services.ebay.automatic_sync import request_automatic_sync
from projects.seller_workspace.services.ebay.service import get_shop_ebay_update_mode, update_changed_shop_listings
from projects.seller_workspace.sheets.database import update_shop_listing_database, update_shop_parameters_database, update_shop_products_database
from projects.seller_workspace.sheets.fetch import (
    fetch_shop_generate_links_sheet,
    fetch_shop_listing_sheet,
    fetch_shop_parameters_sheet,
    fetch_shop_products_sheet,
    fetch_shop_sales_sheet,
)
from projects.seller_workspace.sheets.generate_links import generate_AE_product_urls
from projects.seller_workspace.sheets.processing import process_shop_listing, process_shop_products
from projects.seller_workspace.sheets.shop_product_database import (
    get_shop_catalog_products_database,
    get_shop_products_database,
    get_shop_quantities_database,
)
from projects.seller_workspace.sheets.shop_repository import get_shop_catalog_ids
from projects.seller_workspace.shop.action_context import parse_token_args, run_shop_spreadsheet_action
from projects.seller_workspace.shop.billing import get_shop_billing_label
from projects.seller_workspace.shop.export import generate_shop_export, get_shop_update_rows, send_export
from projects.seller_workspace.shop.repository import get_shop_timezone

PAYMENTS_HEADERS = ["Année", "Mois", "Montant", "Facture", "Statut", "Date"]
PAID_STATUS = "Payé"
UNPAID_STATUS = "Impayé"
UP_TO_DATE_LABEL = "UP TO DATE"
GENERIC_INVOICE_EMAIL_PREFIXES = {"info"}
FRENCH_MONTHS = {
    1: "Janvier",
    2: "Février",
    3: "Mars",
    4: "Avril",
    5: "Mai",
    6: "Juin",
    7: "Juillet",
    8: "Août",
    9: "Septembre",
    10: "Octobre",
    11: "Novembre",
    12: "Décembre",
}


def _get_shop_opening_date(shop_id: int) -> date:
    with sqlite3.connect(DATABASE) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT created FROM shops WHERE id = ?", (shop_id,))
        row = cursor.fetchone()
    if row and row[0]:
        return datetime.fromtimestamp(int(row[0]), tz=UTC).date()
    return date.today()


def _normalize_status(status: str, paid_date: str) -> str:
    status_value = (status or "").strip().lower()
    if paid_date and paid_date.strip():
        return PAID_STATUS
    if status_value in {"payé", "paye", "paid"}:
        return PAID_STATUS
    return UNPAID_STATUS


def _month_to_number(value) -> int | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if text.isdigit():
        month = int(text)
        return month if 1 <= month <= 12 else None
    lowered = text.lower()
    normalized = (
        lowered.replace("é", "e")
        .replace("è", "e")
        .replace("ê", "e")
        .replace("à", "a")
        .replace("û", "u")
        .replace("ô", "o")
        .replace("î", "i")
        .replace("ï", "i")
    )
    for month_number, month_name in FRENCH_MONTHS.items():
        candidate = (
            month_name.lower()
            .replace("é", "e")
            .replace("è", "e")
            .replace("ê", "e")
            .replace("à", "a")
            .replace("û", "u")
            .replace("ô", "o")
            .replace("î", "i")
            .replace("ï", "i")
        )
        if normalized == candidate:
            return month_number
    return None


def _parse_amount(value) -> Decimal:
    text = str(value or "").strip()
    if not text:
        return Decimal("0")
    match = re.search(r"-?\d+(?:[.,]\d+)?", text)
    if not match:
        return Decimal("0")
    try:
        return Decimal(match.group(0).replace(",", "."))
    except InvalidOperation:
        return Decimal("0")


def _invoice_prefix_from_email(email: str) -> str:
    local_part = (email or "").split("@")[0]
    parts = [part for part in re.split(r"[^A-Za-z0-9]+", local_part) if part]
    if len(parts) > 1 and parts[0].lower() in GENERIC_INVOICE_EMAIL_PREFIXES:
        local_part = "".join(parts[1:])
    cleaned = re.sub(r"[^A-Za-z0-9]+", "", local_part).upper()
    return f"INV-{cleaned or 'SHOP'}"


def _normalize_invoice_reference(invoice_value: str, invoice_prefix: str, year: int, month: int) -> str:
    invoice = str(invoice_value or "").strip()
    expected_invoice = f"{invoice_prefix}-{year}{month:02d}"
    if not invoice:
        return expected_invoice

    prefix_root = invoice_prefix.removeprefix("INV-")
    legacy_candidates = {
        f"INV-{generic_prefix.upper()}{prefix_root}-{year}{month:02d}"
        for generic_prefix in GENERIC_INVOICE_EMAIL_PREFIXES
    }
    if invoice.upper() in legacy_candidates:
        return expected_invoice
    return invoice


def _periods_between(start_date: date, end_date: date) -> list[tuple[int, int]]:
    periods: list[tuple[int, int]] = []
    y, m = start_date.year, start_date.month
    while (y < end_date.year) or (y == end_date.year and m <= end_date.month):
        periods.append((y, m))
        if m == 12:
            y += 1
            m = 1
        else:
            m += 1
    return periods


def _get_or_create_payments_worksheet(spreadsheet_access):
    try:
        worksheet = spreadsheet_access.worksheet("Paiements")
    except Exception:
        worksheet = spreadsheet_access.add_worksheet(title="Paiements", rows=200, cols=6)
    first_row = worksheet.row_values(1)
    if first_row[: len(PAYMENTS_HEADERS)] != PAYMENTS_HEADERS:
        worksheet.update(range_name="A1:F1", values=[PAYMENTS_HEADERS], value_input_option="USER_ENTERED")
    return worksheet


def _payment_rows_for_sheet(
    existing_values,
    periods: list[tuple[int, int]],
    default_amount_label: str,
    invoice_prefix: str,
):
    grouped: dict[tuple[int, int], list[list[str]]] = {}
    passthrough_rows: list[list[str]] = []

    for raw_row in (existing_values or [])[1:]:
        row = (raw_row + ["", "", "", "", "", ""])[:6]
        year_value = str(row[0]).strip()
        month_value = _month_to_number(row[1])
        if year_value.isdigit() and month_value:
            key = (int(year_value), month_value)
            normalized = [
                str(key[0]),
                FRENCH_MONTHS[key[1]],
                str(row[2]).strip(),
                _normalize_invoice_reference(str(row[3]).strip(), invoice_prefix, key[0], key[1]),
                _normalize_status(row[4], row[5]),
                str(row[5]).strip(),
            ]
            grouped.setdefault(key, []).append(normalized)
        else:
            passthrough_rows.append(row)

    final_rows: list[list[str]] = []
    for year, month in periods:
        rows = grouped.get((year, month))
        if rows:
            final_rows.extend(rows)
            continue
        final_rows.append(
            [
                str(year),
                FRENCH_MONTHS[month],
                default_amount_label,
                f"{invoice_prefix}-{year}{month:02d}",
                UNPAID_STATUS,
                "",
            ]
        )

    final_rows.extend(passthrough_rows)
    return final_rows


def amount_due_from_payment_rows(payment_rows, currency: str) -> str:
    total = Decimal("0.00")
    for row in payment_rows:
        status = _normalize_status(row[4], row[5])
        if status == UNPAID_STATUS:
            total += _parse_amount(row[2])
    if total <= Decimal("0"):
        return UP_TO_DATE_LABEL
    return f"{total.quantize(Decimal('0.01')):.2f} {currency}"


def update_shop_payments_sheet(shop_id, spreadsheet_access):
    params = fetch_shop_parameters_sheet(spreadsheet_access)
    currency = params.get("currency_code", "GBP")
    price_label = get_shop_billing_label(shop_id, currency)
    worksheet = _get_or_create_payments_worksheet(spreadsheet_access)
    existing_values = worksheet.get_all_values()
    opening_date = _get_shop_opening_date(shop_id)
    periods = _periods_between(opening_date, date.today())
    invoice_prefix = _invoice_prefix_from_email(params.get("email", ""))
    payment_rows = _payment_rows_for_sheet(existing_values, periods, price_label, invoice_prefix)

    worksheet.batch_clear(["A2:F2000"])
    if payment_rows:
        worksheet.update(f"A2:F{len(payment_rows) + 1}", payment_rows, value_input_option="USER_ENTERED")
    return payment_rows, price_label


def _write_tabular_sheet(spreadsheet_access, sheet_name, headers, rows):
    ws = spreadsheet_access.worksheet(sheet_name)
    ws.clear()
    ws.update(values=[["Mise à jour en cours... Patientez"]], range_name="E1")
    ws.update([headers] + rows, value_input_option="USER_ENTERED")


def update_shop_products_sheet(shop_id, spreadsheet_access):
    headers, products = get_shop_products_database(shop_id)
    _write_tabular_sheet(spreadsheet_access, "Produits", headers, products)


def add_published_product_to_sheet(shop_id, spreadsheet_access, *, reference: str):
    """Insert/update one DB-backed product after the last populated URL in column E.

    The publication workflow must not clear the complete Produits sheet. The
    supplier URL is the stable row identity and writing values only preserves
    the existing sheet formatting.
    """

    database_result = get_shop_products_database(shop_id)
    if not database_result:
        raise ValueError(f"Unable to load products for shop {shop_id}")
    headers, products = database_result
    product = next((row for row in products if str(row[0]).strip() == str(reference).strip()), None)
    if product is None:
        raise ValueError(f"Product reference is not available for shop {shop_id}: {reference}")
    if len(product) < 5 or not str(product[4]).strip():
        raise ValueError(f"Product URL is missing for reference {reference}")

    ws = spreadsheet_access.worksheet("Produits")
    sheet_rows = ws.get_all_values()
    product_url = str(product[4]).strip()
    existing_row = None
    last_url_row = 1
    for row_number, row in enumerate(sheet_rows[1:], start=2):
        current_url = str(row[4]).strip() if len(row) > 4 else ""
        if current_url:
            last_url_row = row_number
        if current_url == product_url:
            existing_row = row_number
    target_row = existing_row or max(2, last_url_row + 1)
    values = list(product[: len(headers)])
    values.extend([""] * (len(headers) - len(values)))
    _ensure_sheet_grid(ws, target_row)
    ws.update(
        values=[values],
        range_name=f"A{target_row}:{_sheet_column_name(len(headers))}{target_row}",
        value_input_option="USER_ENTERED",
    )
    return target_row


def _sheet_column_name(column_number: int) -> str:
    if column_number <= 0:
        raise ValueError("Sheet column number must be positive")
    result = ""
    while column_number:
        column_number, remainder = divmod(column_number - 1, 26)
        result = chr(65 + remainder) + result
    return result


def update_shop_catalogs_sheet(shop_id, spreadsheet_access):
    if not get_shop_catalog_ids(shop_id):
        console(LogLevel.INFO, "Aucun autre catalogue trouvé pour ce shop.", False)
        return
    headers, products = get_shop_catalog_products_database(shop_id)
    _write_tabular_sheet(spreadsheet_access, "Catalogues", headers, products)


def update_shop_listing_sheet(shop_id, spreadsheet_access, amount_due_label=None, price_label=None):
    timezone = get_shop_timezone(shop_id)
    tz = pytz.timezone(timezone) if timezone else pytz.UTC
    current_time = datetime.now(tz)
    ws = spreadsheet_access.worksheet("Listing")
    billing_label = price_label if price_label is not None else get_shop_billing_label(shop_id)
    due_label = amount_due_label if amount_due_label is not None else UP_TO_DATE_LABEL
    due_cell_value = due_label
    try:
        payments_worksheet = spreadsheet_access.worksheet("Paiements")
        safe_due_label = str(due_label).replace('"', '""')
        due_cell_value = f'=HYPERLINK("#gid={payments_worksheet.id}","{safe_due_label}")'
    except Exception:
        # Fallback to a plain label if the worksheet is not accessible.
        due_cell_value = due_label
    ws.batch_update(
        [
            {"range": "I5", "values": [[billing_label]]},
            {"range": "J5", "values": [[due_cell_value]]},
            {"range": "U3", "values": [[current_time.strftime("%H:%M - %d/%m/%Y")]]},
        ],
        value_input_option="USER_ENTERED",
    )


SHEET_GRID_ROW_BUFFER = 50


def _ensure_sheet_grid(ws, min_rows: int) -> None:
    """Grow a Google Sheet grid before writing past its last provisioned row."""

    row_count = getattr(ws, "row_count", None)
    if not isinstance(row_count, int) or row_count >= min_rows:
        return
    extra = max(min_rows - row_count, SHEET_GRID_ROW_BUFFER)
    if hasattr(ws, "add_rows"):
        ws.add_rows(extra)
        return
    resize = getattr(ws, "resize", None)
    if callable(resize):
        resize(rows=row_count + extra)


def add_published_listing_to_sheet(
    spreadsheet_access,
    *,
    reference: str,
    listing_id: str,
    margin: str,
    quantity_label: str = "Validation req.",
):
    """Append/update only editable Listing cells without touching sheet formulas."""

    ws = spreadsheet_access.worksheet("Listing")
    rows = ws.get_all_values()
    target_row = None
    first_empty_row = None
    for row_number, row in enumerate(rows[8:], start=9):
        current_reference = row[1].strip() if len(row) > 1 else ""
        if current_reference == reference:
            target_row = row_number
            break
        if not current_reference and first_empty_row is None:
            first_empty_row = row_number
    if target_row is None:
        target_row = first_empty_row or max(9, len(rows) + 1)
    _ensure_sheet_grid(ws, target_row)
    ws.batch_update(
        [
            {"range": f"B{target_row}", "values": [[reference]]},
            {"range": f"C{target_row}", "values": [[str(listing_id)]]},
            {"range": f"R{target_row}", "values": [[str(margin)]]},
            {"range": f"T{target_row}", "values": [[quantity_label]]},
        ],
        value_input_option="USER_ENTERED",
    )
    return target_row


def update_listing_stock_validation(shop_id: int, spreadsheet_access):
    """Expose every stock mode enabled for this shop in the Listing dropdown."""

    labels = list(get_shop_quantities_database(shop_id))
    if "Validation req." not in labels:
        raise ValueError("Validation req. is not enabled for this shop")
    ws = spreadsheet_access.worksheet("Listing")
    ws.add_validation(
        "T9:T1000",
        ValidationConditionType.one_of_list,
        labels,
        inputMessage="Choisir le mode de gestion du stock",
        strict=True,
        showCustomUi=True,
    )
    return labels


def update_shop_generate_links_sheet(spreadsheet_access, generated_urls):
    ws = spreadsheet_access.worksheet("Générer Liens")
    start_row = 6
    end_row = max(start_row, start_row + len(generated_urls) - 1)
    ws.update(values=[[""] for _ in range(end_row - start_row + 1)], range_name=f"G{start_row}:G{end_row}")
    if generated_urls:
        output_rows = []
        for generated_url in generated_urls:
            value = str(generated_url or "")
            warehouse_options = []
            if value.startswith(AE.LABEL_SELECT_WAREHOUSE):
                _, _, options_text = value.partition(AE.LABEL_SELECT_WAREHOUSE)
                warehouse_options = [option.strip() for option in options_text.split(",") if option.strip()]

            # H keeps the complete result. I:W expose at most one warehouse per
            # cell so the seller can copy the selected value back into G.
            output_rows.append(([value] + warehouse_options[:15] + [""] * 15)[:16])

        ws.update(
            values=output_rows,
            range_name=f"H{start_row}:W{end_row}",
            value_input_option="USER_ENTERED",
        )


def refresh_products(shop_id, spreadsheet_access):
    raise RuntimeError("Google Sheets refresh is retired; Seller Workspace is the source of truth")
    sheet_listing_data = fetch_shop_listing_sheet(spreadsheet_access)
    sheet_sales_data = fetch_shop_sales_sheet(spreadsheet_access)
    sheet_sales_parameters = fetch_shop_parameters_sheet(spreadsheet_access)

    update_listings, insert_listings, delete_listings = process_shop_listing(shop_id, sheet_listing_data)
    update_shop_listing_database(shop_id, update_listings, insert_listings, delete_listings)
    update_shop_parameters_database(shop_id, sheet_listing_data, sheet_sales_data, sheet_sales_parameters)

    sheet_products = fetch_shop_products_sheet(spreadsheet_access)
    insert_catalog_products, new_products, delete_catalog_products = process_shop_products(shop_id, sheet_products)
    update_shop_products_database(shop_id, insert_catalog_products, new_products, delete_catalog_products)

    payment_rows, price_label = update_shop_payments_sheet(shop_id, spreadsheet_access)
    due_label = amount_due_from_payment_rows(
        payment_rows, fetch_shop_parameters_sheet(spreadsheet_access)["currency_code"]
    )
    update_shop_products_sheet(shop_id, spreadsheet_access)
    update_shop_listing_sheet(shop_id, spreadsheet_access, amount_due_label=due_label, price_label=price_label)
    if request_automatic_sync(shop_id):
        console(LogLevel.INFO, f"Shop {shop_id}: eBay delta check requested", False)
    return 0


def refresh_catalogs(shop_id, spreadsheet_access):
    raise RuntimeError("Google Sheets refresh is retired; Seller Workspace is the source of truth")
    update_shop_catalogs_sheet(shop_id, spreadsheet_access)
    console(LogLevel.INFO, "Onglet Catalogues mis a jour", True)
    return 0


def publish_ebay_updates(shop_id):
    mode = get_shop_ebay_update_mode(shop_id) or os.getenv("EBAY_UPDATE_MODE", "auto").strip().lower()
    if mode not in {"auto", "api", "csv", "both"}:
        console(LogLevel.ERROR, f"Unsupported EBAY_UPDATE_MODE: {mode}")
        return 1
    use_api = mode in {"api", "both"} or (mode == "auto" and is_ebay_api_configured(shop_id))
    use_csv = mode in {"csv", "both"} or (mode == "auto" and not use_api)

    if use_api:
        try:
            result = update_changed_shop_listings(shop_id, get_shop_update_rows(shop_id))
            console(
                LogLevel.INFO,
                f"eBay API updated {result.updated_count} changed listings in {result.calls} calls",
            )
            for warning in result.warnings:
                console(LogLevel.WARN, f"eBay API warning: {warning}")
        except (EbayApiError, EbayConfigurationError, ValueError) as exc:
            console(LogLevel.ERROR, f"Could not update eBay listings through the API: {exc}")
            return 1

    if use_csv:
        file_export = generate_shop_export(shop_id)
        if not file_export:
            console(LogLevel.ERROR, "Could not generate the shop's export")
            return 1
        send_export(shop_id, file_export)
        delete_file(file_export)
    return 0


def send_shop_csv_export(shop_id):
    """Generate and email the historical CSV, independently of the shop API mode."""

    file_export = generate_shop_export(shop_id)
    if not file_export:
        console(LogLevel.ERROR, "Could not generate the shop's export")
        return 1
    try:
        send_export(shop_id, file_export)
    finally:
        delete_file(file_export)
    return 0


def generate_export(shop_id, spreadsheet_access, is_test_mode=False):
    raise RuntimeError("Google Sheets export workflow is retired; use Seller Workspace synchronization")
    # Refresh the shop's listing configuration, then export the latest persisted
    # product observations. Scraping is intentionally owned by the scheduler.
    sheet_listing_data = fetch_shop_listing_sheet(spreadsheet_access)
    sheet_sales_data = fetch_shop_sales_sheet(spreadsheet_access)
    sheet_sales_parameters = fetch_shop_parameters_sheet(spreadsheet_access)
    update_listings, insert_listings, delete_listings = process_shop_listing(shop_id, sheet_listing_data)
    update_shop_listing_database(shop_id, update_listings, insert_listings, delete_listings)
    update_shop_parameters_database(shop_id, sheet_listing_data, sheet_sales_data, sheet_sales_parameters)

    payment_rows, price_label = update_shop_payments_sheet(shop_id, spreadsheet_access)
    due_label = amount_due_from_payment_rows(
        payment_rows, fetch_shop_parameters_sheet(spreadsheet_access)["currency_code"]
    )
    update_shop_products_sheet(shop_id, spreadsheet_access)
    update_shop_listing_sheet(shop_id, spreadsheet_access, amount_due_label=due_label, price_label=price_label)

    return send_shop_csv_export(shop_id)


def generate_links(shop_id, spreadsheet_access):
    raise RuntimeError("Google Sheets link generation is retired")
    AE.ACCESS_TOKEN, AE.REFRESH_TOKEN = AE.load_tokens()
    rows = fetch_shop_generate_links_sheet(spreadsheet_access)
    params = fetch_shop_parameters_sheet(spreadsheet_access)
    urls = generate_AE_product_urls(
        rows,
        params["currency_code"],
        params["shipping_country"],
        params["aliexpress_lang"],
    )
    update_shop_generate_links_sheet(spreadsheet_access, urls)
    return 0


def main_refresh_products(argv=None):
    args = parse_token_args("Check a shop's products and update its products sheet.", argv)
    return run_shop_spreadsheet_action(args.token, refresh_products)


def main_refresh_catalogs(argv=None):
    args = parse_token_args("Refresh the shop catalogs sheet.", argv)
    return run_shop_spreadsheet_action(args.token, refresh_catalogs)


def main_generate_export(argv=None):
    args = parse_token_args("Generate an export file of a shop and send it to the shop owner.", argv)
    return run_shop_spreadsheet_action(args.token, lambda sid, sa: generate_export(sid, sa, args.test))


def main_generate_links(argv=None):
    args = parse_token_args("Generate links and update the shop Google Sheet.", argv)
    return run_shop_spreadsheet_action(args.token, generate_links)
