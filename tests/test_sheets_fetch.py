from unittest.mock import Mock

import projects.seller_workspace.sheets.fetch as SF


class FakeSpreadsheet:
    def __init__(self, sheets):
        self.sheets = sheets

    def worksheet(self, name):
        worksheet = Mock()
        worksheet.get_all_values.return_value = self.sheets[name]
        return worksheet


def test_fetch_shop_products_sheet(monkeypatch):
    monkeypatch.setattr(SF, "console", lambda *args, **kwargs: None)
    spreadsheet = FakeSpreadsheet({"Produits": [["h"], ["a", "b", "c", "d", "url-1"], ["short"]]})

    assert SF.fetch_shop_products_sheet(spreadsheet) == ["url-1"]


def test_fetch_shop_listing_sheet(monkeypatch):
    monkeypatch.setattr(SF, "console", lambda *args, **kwargs: None)
    rows = [[""] * 20 for _ in range(9)]
    rows[3][15] = "12"
    rows[4][15] = "4"
    rows[8][1] = "REF"
    rows[8][2] = "EBAY"
    rows[8][17] = "1.2"
    rows[8][19] = "3"
    rows[8][14] = "yes"

    result = SF.fetch_shop_listing_sheet(FakeSpreadsheet({"Listing": rows}))

    assert result["default_quantity"] == "12"
    assert result["pending_order_max"] == "4"
    assert result["listing_data"] == [
        {
            "reference": "REF",
            "ebay_id": "EBAY",
            "margin": "1.2",
            "quantity": "3",
            "stock_pending": "yes",
        }
    ]


def test_fetch_shop_sales_and_parameters_sheets(monkeypatch):
    monkeypatch.setattr(SF, "console", lambda *args, **kwargs: None)
    sales = [[""] * 9 for _ in range(2)]
    sales[1][8] = "48"
    params = [[""] * 2 for _ in range(8)]
    params[2][1] = "shop@example.com"
    params[4][1] = "GBP"
    params[5][1] = "UK"
    params[6][1] = "en"
    params[7][1] = "1.5"
    spreadsheet = FakeSpreadsheet({"Ventes": sales, "Paramètres": params})

    assert SF.fetch_shop_sales_sheet(spreadsheet) == {"shippingDelay": "48"}
    assert SF.fetch_shop_parameters_sheet(spreadsheet) == {
        "email": "shop@example.com",
        "currency_code": "GBP",
        "shipping_country": "UK",
        "aliexpress_lang": "en",
        "default_margin": "1.5",
    }


def test_fetch_shop_generate_links_sheet(monkeypatch):
    monkeypatch.setattr(SF, "console", lambda *args, **kwargs: None)
    rows = [[""] * 8 for _ in range(6)]
    rows[5] = ["", "123", "Color", "Blue", "Size", "M", "China", "url"]

    assert SF.fetch_shop_generate_links_sheet(FakeSpreadsheet({"Générer Liens": rows})) == [
        {
            "product_id": "123",
            "variant_1_label": "Color",
            "variant_1_value": "Blue",
            "variant_2_label": "Size",
            "variant_2_value": "M",
            "shipped_from": "China",
            "url": "url",
        }
    ]
