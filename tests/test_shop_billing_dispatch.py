import projects.seller_workspace.shop.billing_dispatch as BD
from projects.seller_workspace.shop.invoices import InvoiceParty


def test_dispatch_billing_dry_run_marks_planned(monkeypatch):
    monkeypatch.setattr(BD, "_active_shop_ids", lambda: [11])
    monkeypatch.setattr(BD, "get_shop_credentials", lambda shop_id: object())
    monkeypatch.setattr(BD, "connect_spreadsheet", lambda creds, shop_id: object())

    result = BD.dispatch_billing(today=BD.date(2026, 7, 15), dry_run=True)

    assert result == [{"shop_id": 11, "status": "planned", "detail": "dispatch simulé"}]


def test_dispatch_billing_dry_run_can_send_preview_email(monkeypatch):
    previews = []
    monkeypatch.setattr(BD, "_active_shop_ids", lambda: [11])
    monkeypatch.setattr(BD, "get_shop_credentials", lambda shop_id: object())
    monkeypatch.setattr(BD, "connect_spreadsheet", lambda creds, shop_id: object())
    monkeypatch.setattr(
        BD,
        "_send_dry_run_preview",
        lambda shop_id, mode, run_date, recipient: previews.append((shop_id, mode, run_date, recipient)),
    )

    result = BD.dispatch_billing(
        today=BD.date(2026, 8, 5),
        dry_run=True,
        dry_run_notify_email="frederic.gilgarcia@gmail.com",
    )

    assert result == [{"shop_id": 11, "status": "planned", "detail": "dispatch simulé + preview invoice"}]
    assert previews == [(11, "invoice", BD.date(2026, 8, 5), "frederic.gilgarcia@gmail.com")]


def test_dispatch_billing_dry_run_can_send_real_invoice_preview(monkeypatch):
    sent = []
    monkeypatch.setattr(BD, "_active_shop_ids", lambda: [11])
    monkeypatch.setattr(BD, "get_shop_credentials", lambda shop_id: object())
    monkeypatch.setattr(BD, "update_shop_payments_sheet", lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError))

    class FakePaymentsSheet:
        def get_all_values(self):
            return [
                ["Année", "Mois", "Montant", "Facture", "Statut", "Date"],
                ["2026", "Avril", "40.20 GBP", "INV-MALANULTD-202604", "Impayé", ""],
                ["2026", "Juin", "27.60 GBP", "INV-MALANULTD-202606", "Impayé", ""],
                ["2026", "Août", "27.60 GBP", "INV-MALANULTD-202608", "Impayé", ""],
            ]

    class FakeParamSheet:
        def acell(self, _):
            class _Cell:
                value = "GBP"

            return _Cell()

    class FakeSpreadsheet:
        def worksheet(self, name):
            if name == "Paiements":
                return FakePaymentsSheet()
            if name == "Paramètres":
                return FakeParamSheet()
            raise AssertionError(name)

    monkeypatch.setattr(BD, "connect_spreadsheet", lambda creds, shop_id: FakeSpreadsheet())
    monkeypatch.setattr(
        BD,
        "_resolve_invoice_attachments",
        lambda shop_id, entries, **kwargs: [f"/tmp/{entry['invoice']}.pdf" for entry in entries],
    )
    monkeypatch.setattr(
        BD,
        "send_email",
        lambda shop_id, subject, body, attachment_path=None, callback_function=None, callback_function_parameter=None, recipient_override=None, attachment_paths=None: sent.append(
            (subject, body, recipient_override, attachment_paths)
        ),
    )

    result = BD.dispatch_billing(
        today=BD.date(2026, 8, 5),
        dry_run=True,
        dry_run_notify_email="frederic.gilgarcia@gmail.com",
        dry_run_real_invoices=True,
    )

    assert result == [
        {
            "shop_id": 11,
            "status": "planned",
            "detail": "dispatch simulé + preview invoice avec factures réelles (3 fichier(s))",
        }
    ]
    assert sent
    assert sent[0][0] == "[DRY-RUN] Monthly invoice dispatch - 2026-08-05"
    assert sent[0][2] == "frederic.gilgarcia@gmail.com"
    assert sent[0][3] == [
        "/tmp/INV-MALANULTD-202608.pdf",
        "/tmp/INV-MALANULTD-202604.pdf",
        "/tmp/INV-MALANULTD-202606.pdf",
    ]
    assert "August 2026" in sent[0][1]


def test_dispatch_billing_does_not_send_reminder_on_day_15_while_disabled(monkeypatch):
    calls = []
    sent = []

    monkeypatch.setattr(BD, "_active_shop_ids", lambda: [11])
    monkeypatch.setattr(BD, "get_shop_credentials", lambda shop_id: object())

    class FakeParamSheet:
        def acell(self, _):
            class _Cell:
                value = "GBP"

            return _Cell()

    class FakeSpreadsheet:
        def worksheet(self, name):
            assert name == "Paramètres"
            return FakeParamSheet()

    monkeypatch.setattr(BD, "connect_spreadsheet", lambda creds, shop_id: FakeSpreadsheet())
    monkeypatch.setattr(
        BD,
        "update_shop_payments_sheet",
        lambda shop_id, sa: (
            [
                ["2026", "Juin", "27.60 GBP", "INV-MALANULTD-202606", "Impayé", ""],
                ["2026", "Juillet", "27.60 GBP", "INV-MALANULTD-202607", "Impayé", ""],
            ],
            "27.60 GBP",
        ),
    )
    monkeypatch.setattr(BD, "amount_due_from_payment_rows", lambda rows, currency: "27.60 GBP")
    monkeypatch.setattr(
        BD,
        "update_shop_listing_sheet",
        lambda shop_id, sa, amount_due_label=None, price_label=None: calls.append(
            (shop_id, amount_due_label, price_label)
        ),
    )
    monkeypatch.setattr(
        BD,
        "send_email",
        lambda shop_id, subject, body, attachment_path=None, attachment_paths=None: sent.append(subject),
    )

    result = BD.dispatch_billing(today=BD.date(2026, 7, 15), dry_run=False)

    assert result == [{"shop_id": 11, "status": "updated", "detail": "no dispatch action; J5=27.60 GBP"}]
    assert calls == [(11, "27.60 GBP", "27.60 GBP")]
    assert sent == []


def test_dispatch_billing_sends_invoice_on_day_5(monkeypatch):
    sent = []
    monkeypatch.setattr(BD, "_active_shop_ids", lambda: [11])
    monkeypatch.setattr(BD, "get_shop_credentials", lambda shop_id: object())

    class FakeParamSheet:
        def acell(self, _):
            class _Cell:
                value = "GBP"

            return _Cell()

    class FakeSpreadsheet:
        def worksheet(self, name):
            return FakeParamSheet()

    monkeypatch.setattr(BD, "connect_spreadsheet", lambda creds, shop_id: FakeSpreadsheet())
    monkeypatch.setattr(
        BD,
        "update_shop_payments_sheet",
        lambda shop_id, sa: (
            [
                ["2026", "Avril", "40.20 GBP", "INV-MALANULTD-202604", "Impayé", ""],
                ["2026", "Août", "27.60 GBP", "INV-MALANULTD-202608", "Impayé", ""],
            ],
            "27.60 GBP",
        ),
    )
    monkeypatch.setattr(BD, "amount_due_from_payment_rows", lambda rows, currency: "67.80 GBP")
    monkeypatch.setattr(BD, "update_shop_listing_sheet", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        BD,
        "_resolve_invoice_attachments",
        lambda shop_id, entries, **kwargs: [f"/tmp/{entry['invoice']}.pdf" for entry in entries],
    )
    monkeypatch.setattr(
        BD,
        "send_email",
        lambda shop_id, subject, body, attachment_path=None, callback_function=None, callback_function_parameter=None, recipient_override=None, attachment_paths=None: sent.append(
            (subject, body, attachment_paths)
        ),
    )

    result = BD.dispatch_billing(today=BD.date(2026, 8, 5), dry_run=False)

    assert result == [
        {
            "shop_id": 11,
            "status": "updated",
            "detail": "invoice sent; current=27.60 GBP; previous=40.20 GBP; total=67.80 GBP; attachments=2",
        }
    ]
    assert sent and sent[0][0] == "Monthly invoice dispatch - 2026-08-05"
    assert "Billed month: <strong>August 2026</strong>" in sent[0][1]
    assert "Current month amount: <strong>27.60 GBP</strong>" in sent[0][1]
    assert "April 2026 - 40.20 GBP - INV-MALANULTD-202604" in sent[0][1]
    assert "Previous unpaid subtotal: <strong>40.20 GBP</strong>" in sent[0][1]
    assert "Total amount due: <strong>67.80 GBP</strong>" in sent[0][1]
    assert sent[0][2] == ["/tmp/INV-MALANULTD-202608.pdf", "/tmp/INV-MALANULTD-202604.pdf"]


def test_build_invoice_pdf_uses_invoice_layout(monkeypatch, tmp_path):
    from pypdf import PdfReader

    monkeypatch.setattr(BD, "get_shop_plan_limit", lambda shop_id: 400)
    monkeypatch.setattr(
        BD,
        "_billing_party_for_shop",
        lambda shop_id: InvoiceParty(
            "MALANU LTD",
            ("27 Old Gloucester Street, London,", "United Kingdom, WC1N 3AX"),
        ),
    )
    entry = {
        "year": 2026,
        "month": 8,
        "month_label": "Août",
        "amount": "27.60 GBP",
        "invoice": "INV-MALANULTD-202608",
    }
    output_path = tmp_path / "INV-MALANULTD-202608.pdf"

    BD._build_invoice_pdf(output_path, 11, entry, BD.date(2026, 8, 5), "95.40 GBP")

    text = "\n".join(page.extract_text() or "" for page in PdfReader(str(output_path)).pages)
    assert "INVOICE 08.2026" in text
    assert "INV-MALANULTD-202608" in text
    assert "DATE : 1 AUGUST 2026" in text
    assert "1 SEPTEMBER 2026" in text
    assert "MALANU LTD" in text
    assert "400 PRODUCTS" in text
    assert "CONVERSION FEES" in text
    assert "Invoice number:" not in text
    assert "Shop ID:" not in text


def test_dispatch_billing_sends_reminder_on_day_15_when_enabled(monkeypatch):
    sent = []
    monkeypatch.setattr(BD, "PAYMENT_REMINDERS_ENABLED", True)
    monkeypatch.setattr(BD, "_active_shop_ids", lambda: [11])
    monkeypatch.setattr(BD, "get_shop_credentials", lambda shop_id: object())

    class FakeParamSheet:
        def acell(self, _):
            class _Cell:
                value = "GBP"

            return _Cell()

    class FakeSpreadsheet:
        def worksheet(self, name):
            return FakeParamSheet()

    monkeypatch.setattr(BD, "connect_spreadsheet", lambda creds, shop_id: FakeSpreadsheet())
    monkeypatch.setattr(
        BD,
        "update_shop_payments_sheet",
        lambda shop_id, sa: (
            [
                ["2026", "Avril", "40.20 GBP", "INV-MALANULTD-202604", "Impayé", ""],
                ["2026", "Juin", "27.60 GBP", "INV-MALANULTD-202606", "Impayé", ""],
                ["2026", "Juillet", "27.60 GBP", "INV-MALANULTD-202607", "Impayé", ""],
            ],
            "27.60 GBP",
        ),
    )
    monkeypatch.setattr(BD, "amount_due_from_payment_rows", lambda rows, currency: "27.60 GBP")
    monkeypatch.setattr(BD, "update_shop_listing_sheet", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        BD,
        "send_email",
        lambda shop_id, subject, body, attachment_path=None, attachment_paths=None: sent.append(
            (subject, body, attachment_paths)
        ),
    )

    result = BD.dispatch_billing(today=BD.date(2026, 7, 15), dry_run=False)

    assert result == [
        {
            "shop_id": 11,
            "status": "updated",
            "detail": "reminder sent (INV-MALANULTD-202604,INV-MALANULTD-202606); J5=27.60 GBP",
        }
    ]
    assert sent and "Payment reminder dispatch" in sent[0][0]
    assert "April 2026" in sent[0][1]
    assert "June 2026" in sent[0][1]
    assert "July 2026" not in sent[0][1]
    assert "Reminder scope (previous unpaid): <strong>67.80 GBP</strong>" in sent[0][1]
    assert "Global amount due (including current month): <strong>27.60 GBP</strong>" in sent[0][1]


def test_dispatch_billing_does_not_send_reminder_on_month_end_while_disabled(monkeypatch):
    sent = []
    monkeypatch.setattr(BD, "_active_shop_ids", lambda: [11])
    monkeypatch.setattr(BD, "get_shop_credentials", lambda shop_id: object())

    class FakeParamSheet:
        def acell(self, _):
            class _Cell:
                value = "GBP"

            return _Cell()

    class FakeSpreadsheet:
        def worksheet(self, name):
            return FakeParamSheet()

    monkeypatch.setattr(BD, "connect_spreadsheet", lambda creds, shop_id: FakeSpreadsheet())
    monkeypatch.setattr(
        BD,
        "update_shop_payments_sheet",
        lambda shop_id, sa: (
            [["2026", "Juin", "27.60 GBP", "INV-MALANULTD-202606", "Impayé", ""]],
            "27.60 GBP",
        ),
    )
    monkeypatch.setattr(BD, "amount_due_from_payment_rows", lambda rows, currency: "27.60 GBP")
    monkeypatch.setattr(BD, "update_shop_listing_sheet", lambda *args, **kwargs: None)
    monkeypatch.setattr(BD, "send_email", lambda *args, **kwargs: sent.append(args))

    result = BD.dispatch_billing(today=BD.date(2026, 7, 31), dry_run=False)

    assert result == [{"shop_id": 11, "status": "updated", "detail": "no dispatch action; J5=27.60 GBP"}]
    assert sent == []
