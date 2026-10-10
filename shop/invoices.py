from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas

from projects.seller_workspace.shop.billing import VAT_RATE, BillableService, _money

EN_MONTHS = {
    1: "JANUARY",
    2: "FEBRUARY",
    3: "MARCH",
    4: "APRIL",
    5: "MAY",
    6: "JUNE",
    7: "JULY",
    8: "AUGUST",
    9: "SEPTEMBER",
    10: "OCTOBER",
    11: "NOVEMBER",
    12: "DECEMBER",
}
DEFAULT_ISSUER_ID = "48191307700030"
DEFAULT_ISSUER_VAT = "FR27481913077"
DEFAULT_ISSUER_EMAIL = "remote.system@gmail.com"


@dataclass(frozen=True)
class InvoiceParty:
    name: str
    address_lines: tuple[str, ...]


@dataclass(frozen=True)
class InvoiceLine:
    label: str
    description: str
    vat_label: str
    quantity: int
    unit_price_ht: Decimal

    @property
    def net_amount(self):
        return _money(self.unit_price_ht * self.quantity)


@dataclass(frozen=True)
class InvoiceDocument:
    invoice_number: str
    period_year: int
    period_month: int
    invoice_date: date
    due_date: date
    amount_due: Decimal
    total_net: Decimal
    vat_amount: Decimal
    currency: str
    customer: InvoiceParty
    lines: tuple[InvoiceLine, ...]
    issuer_id: str = DEFAULT_ISSUER_ID
    issuer_vat: str = DEFAULT_ISSUER_VAT
    issuer_email: str = DEFAULT_ISSUER_EMAIL


def first_day_next_month(period_year: int, period_month: int) -> date:
    if period_month == 12:
        return date(period_year + 1, 1, 1)
    return date(period_year, period_month + 1, 1)


def invoice_number(invoice_prefix: str, period_year: int, period_month: int, sequence: int | None = None) -> str:
    base = f"{invoice_prefix}-{period_year}{period_month:02d}"
    if sequence is None:
        return base
    return f"{base}-{int(sequence):02d}"


def _format_decimal(value: Decimal, force_decimals=True) -> str:
    amount = _money(value)
    if not force_decimals and amount == amount.to_integral():
        return str(int(amount))
    return f"{amount:.2f}".replace(".", ",")


def format_money(value: Decimal, currency: str) -> str:
    return f"{_format_decimal(value)} {currency}"


def _invoice_from_lines(
    period_year: int,
    period_month: int,
    invoice_prefix: str,
    customer: InvoiceParty,
    currency: str,
    lines: list[InvoiceLine],
    sequence: int | None = 1,
) -> InvoiceDocument:
    total_net = _money(sum(line.net_amount for line in lines))
    vat_amount = _money(total_net * VAT_RATE)
    amount_due = _money(total_net + vat_amount)
    return InvoiceDocument(
        invoice_number=invoice_number(invoice_prefix, period_year, period_month, sequence),
        period_year=period_year,
        period_month=period_month,
        invoice_date=date(period_year, period_month, 1),
        due_date=first_day_next_month(period_year, period_month),
        amount_due=amount_due,
        total_net=total_net,
        vat_amount=vat_amount,
        currency=currency,
        customer=customer,
        lines=tuple(lines),
    )


def build_service_invoice(
    period_year: int,
    period_month: int,
    service: BillableService,
    invoice_prefix: str,
    customer: InvoiceParty,
    sequence: int = 1,
) -> InvoiceDocument:
    lines = [
        InvoiceLine(
            label=service.label,
            description="MONTHLY SUBSCRIPTION SERVICE DELIVERY",
            vat_label="20%",
            quantity=1,
            unit_price_ht=service.subscription_ht,
        )
    ]
    if service.conversion_fee_ht:
        lines.append(
            InvoiceLine(
                label="CONVERSION FEES",
                description="SERVICE DELIVERY",
                vat_label="20%",
                quantity=1,
                unit_price_ht=service.conversion_fee_ht,
            )
        )
    return _invoice_from_lines(
        period_year,
        period_month,
        invoice_prefix,
        customer,
        service.currency,
        lines,
        sequence=sequence,
    )


def build_subscription_invoice(
    period_year: int,
    period_month: int,
    plan_limit: int,
    invoice_prefix: str,
    customer: InvoiceParty,
    currency: str = "GBP",
    sequence: int | None = 1,
) -> InvoiceDocument:
    from projects.seller_workspace.shop.billing import access_subscription_ht, conversion_fee_for_currency

    subscription_ht = access_subscription_ht(plan_limit, currency)
    lines = [
        InvoiceLine(
            label=f"{int(plan_limit)} PRODUCTS",
            description="MONTHLY SUBSCRIPTION SERVICE DELIVERY",
            vat_label="20%",
            quantity=1,
            unit_price_ht=subscription_ht,
        )
    ]
    conversion_fee_ht = conversion_fee_for_currency(currency)
    if conversion_fee_ht:
        lines.append(
            InvoiceLine(
                label="CONVERSION FEES",
                description="SERVICE DELIVERY",
                vat_label="20%",
                quantity=1,
                unit_price_ht=conversion_fee_ht,
            )
        )
    return _invoice_from_lines(
        period_year,
        period_month,
        invoice_prefix,
        customer,
        str(currency).upper(),
        lines,
        sequence=sequence,
    )


def _draw_text(pdf, x, y, text, size=10, bold=False):
    pdf.setFont("Helvetica-Bold" if bold else "Helvetica", size)
    pdf.drawString(x, y, str(text))


def _draw_right(pdf, x, y, text, size=10, bold=False):
    pdf.setFont("Helvetica-Bold" if bold else "Helvetica", size)
    pdf.drawRightString(x, y, str(text))


def _wrap_text(text, font_name, font_size, max_width):
    from reportlab.pdfbase.pdfmetrics import stringWidth

    words = str(text).split()
    if not words:
        return [""]
    lines = []
    current = words[0]
    for word in words[1:]:
        candidate = f"{current} {word}"
        if stringWidth(candidate, font_name, font_size) <= max_width:
            current = candidate
        else:
            lines.append(current)
            current = word
    lines.append(current)
    return lines


def generate_invoice_pdf(invoice: InvoiceDocument, output_path) -> Path:
    """Render a one-page invoice matching projects/seller_workspace/docs/examples layout labels."""
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    pdf = canvas.Canvas(str(output_path), pagesize=A4)
    width, height = A4

    left = 22 * mm
    right = width - 22 * mm
    # Fixed column anchors (no overlap between LABEL / DESCRIPTION / numeric cols).
    x_desc = left + 48 * mm
    x_vat = left + 118 * mm
    x_qt = left + 132 * mm
    x_price = left + 145 * mm
    x_amount = right
    desc_max_width = x_vat - x_desc - 2 * mm
    y = height - 28 * mm

    # Header title + invoice number (left), like the historical examples.
    _draw_text(pdf, left, y, f"INVOICE {invoice.period_month:02d}.{invoice.period_year}", 18, True)
    y -= 9 * mm
    _draw_text(pdf, left, y, invoice.invoice_number, 12, True)

    issuer_top = y - 14 * mm
    _draw_text(pdf, left, issuer_top, "FROM", 9, True)
    _draw_text(pdf, left, issuer_top - 6 * mm, f"ID : {invoice.issuer_id}", 9)
    _draw_text(
        pdf,
        left,
        issuer_top - 12 * mm,
        f"DATE : {invoice.invoice_date.day} {EN_MONTHS[invoice.invoice_date.month]} {invoice.invoice_date.year}",
        9,
    )
    _draw_text(pdf, left, issuer_top - 18 * mm, f"VAT : {invoice.issuer_vat}", 9)
    _draw_text(pdf, left, issuer_top - 24 * mm, invoice.issuer_email, 9)

    _draw_right(pdf, right, issuer_top, "DUE DATE", 9, True)
    _draw_right(
        pdf,
        right,
        issuer_top - 7 * mm,
        f"{invoice.due_date.day} {EN_MONTHS[invoice.due_date.month]} {invoice.due_date.year}",
        12,
        True,
    )
    _draw_right(pdf, right, issuer_top - 18 * mm, "AMOUNT DUE", 9, True)
    _draw_right(pdf, right, issuer_top - 26 * mm, format_money(invoice.amount_due, invoice.currency), 16, True)

    y = issuer_top - 48 * mm
    _draw_text(pdf, left, y, "BILLING ADDRESS", 9, True)
    y -= 8 * mm
    _draw_text(pdf, left, y, invoice.customer.name, 11, True)
    for address_line in invoice.customer.address_lines:
        y -= 6 * mm
        _draw_text(pdf, left, y, address_line, 10)

    y -= 14 * mm
    pdf.setStrokeColor(colors.black)
    pdf.setLineWidth(0.6)
    pdf.line(left, y + 4 * mm, right, y + 4 * mm)
    _draw_text(pdf, left, y, "LABEL", 8, True)
    _draw_text(pdf, x_desc, y, "DESCRIPTION", 8, True)
    _draw_text(pdf, x_vat, y, "VAT", 8, True)
    _draw_right(pdf, x_qt, y, "QT", 8, True)
    _draw_right(pdf, x_price, y, "PRICE", 8, True)
    _draw_right(pdf, x_amount, y, "NET AMOUNT", 8, True)
    pdf.line(left, y - 3 * mm, right, y - 3 * mm)

    y -= 11 * mm
    for line in invoice.lines:
        # LABEL on its own line so long labels never overlap DESCRIPTION.
        _draw_text(pdf, left, y, line.label, 9, True)
        y -= 5.5 * mm
        desc_lines = _wrap_text(line.description, "Helvetica", 8, desc_max_width)
        _draw_text(pdf, x_desc, y, desc_lines[0], 8)
        _draw_text(pdf, x_vat, y, line.vat_label, 9)
        _draw_right(pdf, x_qt, y, line.quantity, 9)
        _draw_right(pdf, x_price, y, _format_decimal(line.unit_price_ht, force_decimals=False), 9)
        _draw_right(pdf, x_amount, y, _format_decimal(line.net_amount, force_decimals=False), 9)
        for wrapped in desc_lines[1:]:
            y -= 4.5 * mm
            _draw_text(pdf, x_desc, y, wrapped, 8)
        y -= 10 * mm

    # Footer labels aligned with historical examples (TTC shown as AMOUNT DUE (VAT)).
    y = 48 * mm
    pdf.line(left, y + 10 * mm, right, y + 10 * mm)
    _draw_right(pdf, right - 38 * mm, y, "TOTAL (NET)", 10, True)
    _draw_right(pdf, right, y, format_money(invoice.total_net, invoice.currency), 10, True)
    y -= 8 * mm
    _draw_right(pdf, right - 38 * mm, y, "AMOUNT DUE (VAT)", 10, True)
    _draw_right(pdf, right, y, format_money(invoice.amount_due, invoice.currency), 10, True)

    pdf.showPage()
    pdf.save()
    return output_path
