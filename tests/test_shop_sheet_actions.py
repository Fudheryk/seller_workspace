import pytest

import projects.seller_workspace.shop.sheet_actions as SA
from projects.seller_workspace.providers import aliexpress as AE
from projects.seller_workspace.services.ebay.client import EbayApiError, EbayUpdateResult


class GenerateLinksWorksheet:
    def __init__(self):
        self.updates = []

    def update(self, values, range_name, **kwargs):
        self.updates.append((range_name, values, kwargs))


class GenerateLinksSpreadsheet:
    def __init__(self, worksheet):
        self._worksheet = worksheet

    def worksheet(self, name):
        assert name == "Générer Liens"
        return self._worksheet


def test_generate_links_sheet_keeps_label_and_splits_warehouses_across_i_to_w():
    worksheet = GenerateLinksWorksheet()
    message = (
        f"{AE.LABEL_SELECT_WAREHOUSE} Germany, spain, Poland, United Kingdom, "
        "CZECH REPUBLIC, United States, france"
    )

    SA.update_shop_generate_links_sheet(
        GenerateLinksSpreadsheet(worksheet),
        [message, "https://w3line.pro:2590/productId/1/skuId/2/currency/GBP/shipTo/UK"],
    )

    assert worksheet.updates[0] == ("G6:G7", [[""], [""]], {})
    output_range, output_rows, options = worksheet.updates[1]
    assert output_range == "H6:W7"
    assert options == {"value_input_option": "USER_ENTERED"}
    assert output_rows[0][:8] == [
        message,
        "Germany",
        "spain",
        "Poland",
        "United Kingdom",
        "CZECH REPUBLIC",
        "United States",
        "france",
    ]
    assert len(output_rows[0]) == 16
    assert output_rows[1][0].startswith("https://w3line.pro:2590/")
    assert output_rows[1][1:] == [""] * 15


def test_generate_links_sheet_limits_warehouse_cells_to_i_through_w():
    worksheet = GenerateLinksWorksheet()
    warehouses = [f"Warehouse {index}" for index in range(1, 18)]
    message = f"{AE.LABEL_SELECT_WAREHOUSE} {', '.join(warehouses)}"

    SA.update_shop_generate_links_sheet(GenerateLinksSpreadsheet(worksheet), [message])

    _, output_rows, _ = worksheet.updates[1]
    assert output_rows[0][0] == message
    assert output_rows[0][1:] == warehouses[:15]
    assert len(output_rows[0]) == 16


def test_invoice_prefix_ignores_generic_info_mailbox_when_domain_name_follows():
    assert SA._invoice_prefix_from_email("info.malanultd@gmail.com") == "INV-MALANULTD"


def test_invoice_prefix_preserves_plain_shop_mailbox():
    assert SA._invoice_prefix_from_email("malanultd@gmail.com") == "INV-MALANULTD"


def test_invoice_prefix_keeps_single_generic_mailbox():
    assert SA._invoice_prefix_from_email("info@gmail.com") == "INV-INFO"


def test_payment_rows_normalize_legacy_info_invoice_prefix():
    rows = SA._payment_rows_for_sheet(
        [
            SA.PAYMENTS_HEADERS,
            ["2026", "Août", "27.60 GBP", "INV-INFOMALANULTD-202608", "Impayé", ""],
        ],
        [(2026, 8)],
        "27.60 GBP",
        "INV-MALANULTD",
    )

    assert rows[0][3] == "INV-MALANULTD-202608"


def test_payment_rows_preserve_custom_invoice_reference():
    rows = SA._payment_rows_for_sheet(
        [
            SA.PAYMENTS_HEADERS,
            ["2026", "Août", "27.60 GBP", "CUSTOM-202608", "Impayé", ""],
        ],
        [(2026, 8)],
        "27.60 GBP",
        "INV-MALANULTD",
    )

    assert rows[0][3] == "CUSTOM-202608"


def test_publish_ebay_updates_auto_uses_api_when_configured(monkeypatch):
    calls = []
    monkeypatch.delenv("EBAY_UPDATE_MODE", raising=False)
    monkeypatch.setattr(SA, "get_shop_ebay_update_mode", lambda shop_id: "")
    monkeypatch.setattr(SA, "is_ebay_api_configured", lambda shop_id: True)
    monkeypatch.setattr(SA, "get_shop_update_rows", lambda shop_id: [("Revise", "123", 1, 9.99)])
    monkeypatch.setattr(
        SA,
        "update_changed_shop_listings",
        lambda shop_id, rows: calls.append((shop_id, rows)) or EbayUpdateResult(["123"], [], 1),
    )
    monkeypatch.setattr(SA, "generate_shop_export", lambda shop_id: pytest.fail("CSV should not be generated"))

    assert SA.publish_ebay_updates(11) == 0
    assert calls == [(11, [("Revise", "123", 1, 9.99)])]


def test_publish_ebay_updates_auto_keeps_csv_fallback(monkeypatch):
    sent = []
    monkeypatch.delenv("EBAY_UPDATE_MODE", raising=False)
    monkeypatch.setattr(SA, "get_shop_ebay_update_mode", lambda shop_id: "")
    monkeypatch.setattr(SA, "is_ebay_api_configured", lambda shop_id: False)
    monkeypatch.setattr(SA, "generate_shop_export", lambda shop_id: "export.csv")
    monkeypatch.setattr(SA, "send_export", lambda shop_id, path: sent.append((shop_id, path)))
    monkeypatch.setattr(SA, "delete_file", lambda path: sent.append(("deleted", path)))

    assert SA.publish_ebay_updates(11) == 0
    assert sent == [(11, "export.csv"), ("deleted", "export.csv")]


def test_publish_ebay_updates_api_failure_is_reported_without_csv_fallback(monkeypatch):
    monkeypatch.setenv("EBAY_UPDATE_MODE", "api")
    monkeypatch.setattr(SA, "get_shop_ebay_update_mode", lambda shop_id: "")
    monkeypatch.setattr(SA, "get_shop_update_rows", lambda shop_id: [])
    monkeypatch.setattr(
        SA,
        "update_changed_shop_listings",
        lambda shop_id, rows: (_ for _ in ()).throw(EbayApiError("failure")),
    )
    monkeypatch.setattr(SA, "generate_shop_export", lambda shop_id: pytest.fail("CSV fallback hides API errors"))

    assert SA.publish_ebay_updates(11) == 1


def test_publish_ebay_updates_rejects_unknown_mode(monkeypatch):
    monkeypatch.setenv("EBAY_UPDATE_MODE", "invalid")
    monkeypatch.setattr(SA, "get_shop_ebay_update_mode", lambda shop_id: "")

    assert SA.publish_ebay_updates(11) == 1


def test_publish_ebay_updates_uses_per_shop_api_mode(monkeypatch):
    calls = []
    monkeypatch.setenv("EBAY_UPDATE_MODE", "csv")
    monkeypatch.setattr(SA, "get_shop_ebay_update_mode", lambda shop_id: "api")
    monkeypatch.setattr(SA, "get_shop_update_rows", lambda shop_id: [("Revise", "123", 0, 9.99)])
    monkeypatch.setattr(
        SA,
        "update_changed_shop_listings",
        lambda shop_id, rows: calls.append((shop_id, rows)) or EbayUpdateResult(["123"], [], 1),
    )
    monkeypatch.setattr(SA, "generate_shop_export", lambda shop_id: pytest.fail("CSV should not be generated"))

    assert SA.publish_ebay_updates(11) == 0
    assert calls == [(11, [("Revise", "123", 0, 9.99)])]
