from __future__ import annotations
from projects.seller_workspace.core.database import connect_database

import html
import os
import re
import tempfile
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path

from projects.seller_workspace.core.database import DATABASE, sqlite3
from projects.seller_workspace.core.logging import LogLevel, console
from projects.seller_workspace.services.credentials import get_shop_credentials
from projects.seller_workspace.services.email import send_email
from projects.seller_workspace.sheets.connection import connect_spreadsheet
from projects.seller_workspace.shop.billing import VAT_RATE, _money, get_shop_plan_limit
from projects.seller_workspace.shop.invoices import (
    InvoiceDocument,
    InvoiceLine,
    InvoiceParty,
    build_subscription_invoice,
    generate_invoice_pdf,
)
from projects.seller_workspace.shop.sheet_actions import (
    amount_due_from_payment_rows,
    update_shop_listing_sheet,
    update_shop_payments_sheet,
)

PAYMENT_REMINDERS_ENABLED = False
MONTH_END_REMINDERS_ENABLED = False


@dataclass
class BillingDispatchAction:
    shop_id: int
    status: str
    detail: str


MONTH_TO_NUMBER = {
    "janvier": 1,
    "février": 2,
    "fevrier": 2,
    "mars": 3,
    "avril": 4,
    "mai": 5,
    "juin": 6,
    "juillet": 7,
    "août": 8,
    "aout": 8,
    "septembre": 9,
    "octobre": 10,
    "novembre": 11,
    "décembre": 12,
    "decembre": 12,
}
ENGLISH_MONTHS = {
    1: "January",
    2: "February",
    3: "March",
    4: "April",
    5: "May",
    6: "June",
    7: "July",
    8: "August",
    9: "September",
    10: "October",
    11: "November",
    12: "December",
}


def _is_last_day_of_month(current_date: date) -> bool:
    return (current_date + timedelta(days=1)).month != current_date.month


def _dispatch_mode(current_date: date) -> str:
    if current_date.day == 5:
        return "invoice"
    if PAYMENT_REMINDERS_ENABLED and (
        current_date.day == 15 or (MONTH_END_REMINDERS_ENABLED and _is_last_day_of_month(current_date))
    ):
        return "reminder"
    return "none"


def _dispatch_subject(mode: str, current_date: date) -> str:
    if mode == "invoice":
        return f"Monthly invoice dispatch - {current_date.isoformat()}"
    return f"Payment reminder dispatch - {current_date.isoformat()}"


def _dispatch_body(mode: str, due_label: str, current_date: date) -> str:
    if mode == "invoice":
        return (
            "<html><body>"
            f"<p>Invoice dispatch check ({current_date.isoformat()}).</p>"
            f"<p>Current amount due: <strong>{due_label}</strong></p>"
            "</body></html>"
        )
    return (
        "<html><body>"
        f"<p>Reminder dispatch check ({current_date.isoformat()}).</p>"
        f"<p>Current amount due: <strong>{due_label}</strong></p>"
        "</body></html>"
    )


def _html_list_entries(entries) -> str:
    if not entries:
        return "<p>No previous unpaid invoices.</p>"
    rows_html = "".join(
        "<li>"
        f"{html.escape(_entry_period_label(entry))} - "
        f"{html.escape(entry['amount'])} - {html.escape(entry['invoice'])}"
        "</li>"
        for entry in entries
    )
    return f"<ul>{rows_html}</ul>"


def _parse_period(year_value: str, month_value: str) -> tuple[int, int] | None:
    try:
        year = int(str(year_value).strip())
    except Exception:
        return None

    month_raw = str(month_value).strip()
    if month_raw.isdigit():
        month = int(month_raw)
    else:
        month = MONTH_TO_NUMBER.get(month_raw.lower())
    if not month or month < 1 or month > 12:
        return None
    return year, month


def _month_label_en(month_number: int, fallback: str = "") -> str:
    return ENGLISH_MONTHS.get(month_number, fallback)


def _entry_period_label(entry) -> str:
    return f"{_month_label_en(entry['month'], entry['month_label'])} {entry['year']}"


def _is_unpaid(status_value: str, paid_date_value: str) -> bool:
    if str(paid_date_value or "").strip():
        return False
    return str(status_value or "").strip().lower() not in {"payé", "paye", "paid"}


def _previous_unpaid_entries(payment_rows, run_date: date):
    unpaid = []
    current_period = (run_date.year, run_date.month)
    for row in payment_rows:
        if len(row) < 6:
            continue
        period = _parse_period(row[0], row[1])
        if not period:
            continue
        if period >= current_period:
            continue
        if not _is_unpaid(row[4], row[5]):
            continue
        unpaid.append(
            {
                "year": period[0],
                "month": period[1],
                "month_label": str(row[1]).strip(),
                "amount": str(row[2]).strip(),
                "invoice": str(row[3]).strip(),
            }
        )
    unpaid.sort(key=lambda x: (x["year"], x["month"]))
    return unpaid


def _current_unpaid_entries(payment_rows, run_date: date):
    unpaid = []
    current_period = (run_date.year, run_date.month)
    for row in payment_rows:
        if len(row) < 6:
            continue
        period = _parse_period(row[0], row[1])
        if period != current_period:
            continue
        if not _is_unpaid(row[4], row[5]):
            continue
        unpaid.append(
            {
                "year": period[0],
                "month": period[1],
                "month_label": str(row[1]).strip(),
                "amount": str(row[2]).strip(),
                "invoice": str(row[3]).strip(),
            }
        )
    return unpaid


def _invoice_attachment_candidates(shop_id: int, invoice: str):
    return [
        Path(f"projects/seller_workspace/data/invoices/{shop_id}/{invoice}.pdf"),
        Path(f"projects/seller_workspace/docs/examples/{invoice}.pdf"),
    ]


def _parse_amount_label(amount_label: str) -> tuple[Decimal, str]:
    text = str(amount_label or "").strip()
    match = re.search(r"-?\d+(?:[.,]\d+)?", text)
    currency = _currency_from_label(text)
    if not match:
        return Decimal("0.00"), currency
    try:
        return Decimal(match.group(0).replace(",", ".")).quantize(Decimal("0.01")), currency
    except InvalidOperation:
        return Decimal("0.00"), currency


def _invoice_prefix_from_reference(invoice_reference: str, year: int, month: int) -> str:
    suffix = f"-{year}{month:02d}"
    invoice = str(invoice_reference or "").strip()
    if suffix in invoice:
        return invoice.split(suffix, 1)[0]
    parts = invoice.split("-")
    return "-".join(parts[:-1]) if len(parts) > 1 else invoice


def _billing_party_for_shop(shop_id: int) -> InvoiceParty:
    with connect_database(DATABASE) as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT billingName, billingAddress
            FROM shopBillingSettings
            WHERE shopId = ?
            """,
            (shop_id,),
        )
        row = cursor.fetchone()
    if row:
        address_lines = tuple(line.strip() for line in str(row[1] or "").splitlines() if line.strip())
        return InvoiceParty(str(row[0] or f"SHOP #{shop_id}"), address_lines)
    return InvoiceParty(f"SHOP #{shop_id}", ())


def _fallback_invoice_document(shop_id: int, entry) -> InvoiceDocument:
    gross_amount, currency = _parse_amount_label(entry["amount"])
    net_amount = _money(gross_amount / (Decimal("1") + VAT_RATE))
    vat_amount = _money(gross_amount - net_amount)
    year = int(entry["year"])
    month = int(entry["month"])
    return InvoiceDocument(
        invoice_number=entry["invoice"],
        period_year=year,
        period_month=month,
        invoice_date=date(year, month, 1),
        due_date=date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1),
        amount_due=gross_amount,
        total_net=net_amount,
        vat_amount=vat_amount,
        currency=currency,
        customer=_billing_party_for_shop(shop_id),
        lines=(
            InvoiceLine(
                label="MONTHLY SERVICE",
                description="MONTHLY SUBSCRIPTION SERVICE DELIVERY",
                vat_label="20%",
                quantity=1,
                unit_price_ht=net_amount,
            ),
        ),
    )


def _invoice_document_for_entry(shop_id: int, entry) -> InvoiceDocument:
    gross_amount, currency = _parse_amount_label(entry["amount"])
    year = int(entry["year"])
    month = int(entry["month"])
    invoice_prefix = _invoice_prefix_from_reference(entry["invoice"], year, month)
    plan_limit = get_shop_plan_limit(shop_id)
    if plan_limit:
        invoice = build_subscription_invoice(
            year,
            month,
            plan_limit,
            invoice_prefix,
            _billing_party_for_shop(shop_id),
            currency=currency,
            sequence=None,
        )
        if invoice.amount_due == gross_amount:
            return invoice
    return _fallback_invoice_document(shop_id, entry)


def _build_invoice_pdf(path: Path, shop_id: int, entry, run_date: date, total_due_label: str):
    generate_invoice_pdf(_invoice_document_for_entry(shop_id, entry), path)


def _invoice_attachment_path(shop_id: int, entry, run_date: date, total_due_label: str, generate_missing: bool):
    invoice = entry["invoice"]
    if not invoice:
        return None
    candidates = _invoice_attachment_candidates(shop_id, invoice)
    for candidate in candidates:
        if candidate.exists():
            return str(candidate)
    if not generate_missing:
        return None
    target = candidates[0]
    _build_invoice_pdf(target, shop_id, entry, run_date, total_due_label)
    return str(target)


def _resolve_invoice_attachments(
    shop_id: int,
    unpaid_entries,
    run_date: date | None = None,
    total_due_label: str = "",
    generate_missing: bool = False,
):
    attachments = []
    seen = set()
    fallback_date = run_date or date.today()
    for entry in unpaid_entries:
        path = _invoice_attachment_path(shop_id, entry, fallback_date, total_due_label, generate_missing)
        if path and path not in seen:
            seen.add(path)
            attachments.append(path)
    return attachments


def _read_currency(spreadsheet_access) -> str:
    try:
        return spreadsheet_access.worksheet("Paramètres").acell("B5").value or "GBP"
    except Exception:
        return "GBP"


def _read_existing_payment_rows(spreadsheet_access):
    try:
        values = spreadsheet_access.worksheet("Paiements").get_all_values()
    except Exception:
        return []
    return [(row + ["", "", "", "", "", ""])[:6] for row in (values or [])[1:]]


def _currency_from_label(label: str, default: str = "GBP") -> str:
    parts = str(label or "").strip().split()
    return parts[-1] if len(parts) >= 2 else default


def _sum_unpaid_entries(unpaid_entries, default_currency: str = "GBP") -> str:
    total = 0.0
    currency = default_currency
    for entry in unpaid_entries:
        amount_text = str(entry.get("amount", "")).strip()
        if amount_text:
            parts = amount_text.split()
            if len(parts) >= 2:
                currency = parts[-1]
            try:
                total += float(parts[0].replace(",", "."))
            except Exception:
                pass
    return f"{total:.2f} {currency}"


def _period_label(entries, fallback_date: date) -> str:
    if entries:
        labels = [_entry_period_label(entry) for entry in entries]
        return ", ".join(labels)
    return f"{_month_label_en(fallback_date.month)} {fallback_date.year}"


def _build_invoice_body(run_date: date, current_entries, previous_unpaid, total_due_label: str) -> str:
    billed_period = _period_label(current_entries, run_date)
    currency = _currency_from_label(total_due_label)
    current_month_due = _sum_unpaid_entries(current_entries, currency)
    previous_unpaid_due = _sum_unpaid_entries(previous_unpaid, currency)
    current_invoice_refs = ", ".join([entry["invoice"] for entry in current_entries if entry.get("invoice")]) or "N/A"
    return (
        "<html><body>"
        f"<h2>Billed month: <strong>{html.escape(billed_period)}</strong></h2>"
        f"<p>Invoice dispatch date: {run_date.isoformat()}</p>"
        f"<p>Current month invoice: <strong>{html.escape(current_invoice_refs)}</strong></p>"
        f"<p>Current month amount: <strong>{html.escape(current_month_due)}</strong></p>"
        "<p>Previous unpaid invoices:</p>"
        f"{_html_list_entries(previous_unpaid)}"
        f"<p>Previous unpaid subtotal: <strong>{html.escape(previous_unpaid_due)}</strong></p>"
        f"<p>Total amount due: <strong>{html.escape(total_due_label)}</strong></p>"
        "</body></html>"
    )


def _build_reminder_body(run_date: date, unpaid_entries, due_label: str) -> str:
    reminder_scope_due = _sum_unpaid_entries(unpaid_entries)
    return (
        "<html><body>"
        f"<p>Payment reminder dispatch ({run_date.isoformat()}).</p>"
        "<p>Previous unpaid invoices:</p>"
        f"{_html_list_entries(unpaid_entries)}"
        f"<p>Reminder scope (previous unpaid): <strong>{html.escape(reminder_scope_due)}</strong></p>"
        f"<p>Global amount due (including current month): <strong>{due_label}</strong></p>"
        "</body></html>"
    )


def _active_shop_ids() -> list[int]:
    with connect_database(DATABASE) as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT DISTINCT sp.shopId
            FROM shopParameters sp
            JOIN shopFeatures sf ON sf.shopId = sp.shopId
            JOIN features f ON f.id = sf.featureId
            WHERE f.functionName = 'access'
              AND sf.start <= strftime('%s', 'now')
              AND sf.end >= strftime('%s', 'now')
              AND sp.gsheetId IS NOT NULL
              AND TRIM(sp.gsheetId) <> ''
            ORDER BY sp.shopId
            """)
        return [int(row[0]) for row in cursor.fetchall()]


def _build_fake_pdf(shop_id: int, mode: str, run_date: date) -> Path:
    fd, path = tempfile.mkstemp(prefix=f"billing-{shop_id}-{mode}-", suffix=".pdf")
    os.close(fd)
    temp_path = Path(path)
    try:
        from reportlab.lib.pagesizes import A4
        from reportlab.pdfgen import canvas

        c = canvas.Canvas(str(temp_path), pagesize=A4)
        c.setTitle("Fictive Billing Preview")
        c.drawString(72, 800, "FICTIVE BILLING PREVIEW")
        c.drawString(72, 780, f"Shop ID: {shop_id}")
        c.drawString(72, 760, f"Mode: {mode}")
        c.drawString(72, 740, f"Date: {run_date.isoformat()}")
        c.drawString(72, 720, "This PDF is generated for dry-run validation only.")
        c.showPage()
        c.save()
    except Exception:
        with temp_path.open("wb") as fallback:
            fallback.write(
                (b"%PDF-1.4\n" b"% Fictive preview fallback\n" b"1 0 obj<<>>endobj\n" b"trailer<<>>\n" b"%%EOF\n")
            )
    return temp_path


def _send_dry_run_preview(shop_id: int, mode: str, run_date: date, recipient: str):
    attachment = _build_fake_pdf(shop_id, mode, run_date)
    subject = f"[DRY-RUN] {mode.title()} preview - {run_date.isoformat()}"
    body = (
        "<html><body>"
        f"<p>Dry-run {mode} preview for shop #{shop_id}.</p>"
        f"<p>Date: {run_date.isoformat()}</p>"
        "<p>Attached: fictive PDF preview.</p>"
        "</body></html>"
    )
    try:
        send_email(shop_id, subject, body, str(attachment), recipient_override=recipient)
    finally:
        attachment.unlink(missing_ok=True)


def _send_dry_run_real_invoice_preview(shop_id: int, mode: str, run_date: date, spreadsheet_access, recipient: str):
    payment_rows = _read_existing_payment_rows(spreadsheet_access)
    due_label = amount_due_from_payment_rows(payment_rows, _read_currency(spreadsheet_access))

    if mode == "reminder":
        invoice_entries = _previous_unpaid_entries(payment_rows, run_date)
        body = (
            _build_reminder_body(run_date, invoice_entries, due_label)
            if invoice_entries
            else _dispatch_body(mode, due_label, run_date)
        )
    elif mode == "invoice":
        current_entries = _current_unpaid_entries(payment_rows, run_date)
        previous_unpaid = _previous_unpaid_entries(payment_rows, run_date)
        invoice_entries = current_entries + previous_unpaid
        body = _build_invoice_body(run_date, current_entries, previous_unpaid, due_label)
    else:
        invoice_entries = []
        body = _dispatch_body(mode, due_label, run_date)

    attachments = _resolve_invoice_attachments(
        shop_id,
        invoice_entries,
        run_date=run_date,
        total_due_label=due_label,
        generate_missing=True,
    )
    attached_invoices = {Path(path).stem for path in attachments}
    missing_invoices = [
        entry["invoice"]
        for entry in invoice_entries
        if entry.get("invoice") and entry["invoice"] not in attached_invoices
    ]
    subject = f"[DRY-RUN] {_dispatch_subject(mode, run_date)}"
    body_content = body.removeprefix("<html><body>").removesuffix("</body></html>")
    body = (
        "<html><body>"
        "<p><strong>DRY-RUN: email envoye uniquement au destinataire de test.</strong></p>"
        f"<p>Shop #{shop_id}</p>"
        f"{body_content}"
        "</body></html>"
    )
    send_email(shop_id, subject, body, recipient_override=recipient, attachment_paths=attachments)

    detail = f"dispatch simulé + preview {mode} avec factures réelles ({len(attachments)} fichier(s))"
    if missing_invoices:
        detail += f"; factures introuvables: {','.join(missing_invoices)}"
    return detail


def _dispatch_one_shop(
    shop_id: int,
    dry_run: bool,
    run_date: date,
    dry_run_notify_email: str | None = None,
    dry_run_real_invoices: bool = False,
) -> BillingDispatchAction:
    creds = get_shop_credentials(shop_id)
    if not creds:
        return BillingDispatchAction(shop_id=shop_id, status="skipped", detail="credentials manquants")

    spreadsheet_access = connect_spreadsheet(creds, shop_id)
    if not spreadsheet_access:
        return BillingDispatchAction(shop_id=shop_id, status="failed", detail="connexion gsheet impossible")

    if dry_run:
        mode = _dispatch_mode(run_date)
        if dry_run_notify_email and mode in {"invoice", "reminder"}:
            if dry_run_real_invoices:
                detail = _send_dry_run_real_invoice_preview(
                    shop_id,
                    mode,
                    run_date,
                    spreadsheet_access,
                    dry_run_notify_email,
                )
                return BillingDispatchAction(shop_id=shop_id, status="planned", detail=detail)
            _send_dry_run_preview(shop_id, mode, run_date, dry_run_notify_email)
            return BillingDispatchAction(shop_id=shop_id, status="planned", detail=f"dispatch simulé + preview {mode}")
        return BillingDispatchAction(shop_id=shop_id, status="planned", detail="dispatch simulé")

    payment_rows, price_label = update_shop_payments_sheet(shop_id, spreadsheet_access)
    currency = _read_currency(spreadsheet_access)
    due_label = amount_due_from_payment_rows(payment_rows, currency)
    update_shop_listing_sheet(shop_id, spreadsheet_access, amount_due_label=due_label, price_label=price_label)
    mode = _dispatch_mode(run_date)

    if mode == "invoice":
        current_entries = _current_unpaid_entries(payment_rows, run_date)
        previous_unpaid = _previous_unpaid_entries(payment_rows, run_date)
        invoice_entries = current_entries + previous_unpaid
        attachments = _resolve_invoice_attachments(
            shop_id,
            invoice_entries,
            run_date=run_date,
            total_due_label=due_label,
            generate_missing=True,
        )
        send_email(
            shop_id,
            _dispatch_subject(mode, run_date),
            _build_invoice_body(run_date, current_entries, previous_unpaid, due_label),
            attachment_paths=attachments,
        )
        return BillingDispatchAction(
            shop_id=shop_id,
            status="updated",
            detail=f"invoice sent; current={_sum_unpaid_entries(current_entries, _currency_from_label(due_label))}; "
            f"previous={_sum_unpaid_entries(previous_unpaid, _currency_from_label(due_label))}; "
            f"total={due_label}; attachments={len(attachments)}",
        )

    if mode == "reminder":
        previous_unpaid = _previous_unpaid_entries(payment_rows, run_date)
        if not previous_unpaid:
            return BillingDispatchAction(
                shop_id=shop_id, status="updated", detail=f"no reminder needed; J5={due_label}"
            )
        attachments = _resolve_invoice_attachments(shop_id, previous_unpaid)
        send_email(
            shop_id,
            _dispatch_subject(mode, run_date),
            _build_reminder_body(run_date, previous_unpaid, due_label),
            attachment_paths=attachments,
        )
        invoices = ",".join([entry["invoice"] for entry in previous_unpaid if entry["invoice"]])
        return BillingDispatchAction(
            shop_id=shop_id, status="updated", detail=f"reminder sent ({invoices}); J5={due_label}"
        )

    return BillingDispatchAction(shop_id=shop_id, status="updated", detail=f"no dispatch action; J5={due_label}")


def dispatch_billing(
    today: date | None = None,
    dry_run: bool = False,
    dry_run_notify_email: str | None = None,
    dry_run_real_invoices: bool = False,
):
    run_date = today or date.today()
    console(LogLevel.INFO, f"dispatch_billing start ({run_date}, dry_run={dry_run})", False)

    actions: list[BillingDispatchAction] = []
    for shop_id in _active_shop_ids():
        try:
            actions.append(_dispatch_one_shop(shop_id, dry_run, run_date, dry_run_notify_email, dry_run_real_invoices))
        except Exception as exc:
            actions.append(BillingDispatchAction(shop_id=shop_id, status="failed", detail=str(exc)))

    payload = [{"shop_id": a.shop_id, "status": a.status, "detail": a.detail} for a in actions]
    console(LogLevel.INFO, f"dispatch_billing done: {payload}", False)
    return payload
