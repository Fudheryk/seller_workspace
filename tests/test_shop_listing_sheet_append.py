from projects.seller_workspace.shop.sheet_actions import (
    add_published_listing_to_sheet,
    add_published_product_to_sheet,
    update_listing_stock_validation,
)


class Worksheet:
    def __init__(self, rows):
        self.rows = rows
        self.updates = []
        self.validations = []

    def get_all_values(self):
        return self.rows

    def batch_update(self, updates, value_input_option):
        self.updates.append((updates, value_input_option))

    def add_validation(self, *args, **kwargs):
        self.validations.append((args, kwargs))

    def update(self, *, values, range_name, value_input_option):
        self.updates.append((range_name, values, value_input_option))


class Spreadsheet:
    def __init__(self, worksheet, name="Listing"):
        self.value = worksheet
        self.name = name

    def worksheet(self, name):
        assert name == self.name
        return self.value


def test_append_listing_updates_only_user_editable_cells():
    worksheet = Worksheet([[""]] * 8)
    row = add_published_listing_to_sheet(
        Spreadsheet(worksheet),
        reference="MF8",
        listing_id="395678371750",
        margin="1.50",
    )
    assert row == 9
    assert worksheet.updates == [
        ([
            {"range": "B9", "values": [["MF8"]]},
            {"range": "C9", "values": [["395678371750"]]},
            {"range": "R9", "values": [["1.50"]]},
            {"range": "T9", "values": [["Validation req."]]},
        ], "USER_ENTERED")
    ]


def test_append_listing_reuses_existing_reference_row():
    rows = [[""]] * 8 + [["", "MF8"], ["", "OTHER"]]
    worksheet = Worksheet(rows)
    row = add_published_listing_to_sheet(
        Spreadsheet(worksheet), reference="MF8", listing_id="123", margin="1.4"
    )
    assert row == 9


def test_append_listing_uses_first_provisioned_row_with_empty_reference():
    rows = (
        [[""]] * 8
        + [["1", "EXISTING", "123"]]
        + [["2", "", "", "formula", "", "", "", "", "", "", "", "", "", "", "", "", "", "3", "0", "Suiveur"]]
        + [["3", "", "", "formula", "", "", "", "", "", "", "", "", "", "", "", "", "", "3", "0", "Suiveur"]]
    )
    worksheet = Worksheet(rows)

    row = add_published_listing_to_sheet(
        Spreadsheet(worksheet), reference="NEW", listing_id="456", margin="1.5"
    )

    assert row == 10
    updates, _ = worksheet.updates[0]
    assert [entry["range"] for entry in updates] == ["B10", "C10", "R10", "T10"]


def test_append_listing_grows_sheet_grid_before_writing_past_last_row():
    worksheet = Worksheet([[""]] * 8 + [["", f"REF{index}"] for index in range(96)])
    worksheet.row_count = 104
    worksheet.added_rows = 0

    def add_rows(count):
        worksheet.added_rows += count
        worksheet.row_count += count

    worksheet.add_rows = add_rows
    row = add_published_listing_to_sheet(
        Spreadsheet(worksheet), reference="NEW", listing_id="456", margin="1.5"
    )

    assert row == 105
    assert worksheet.added_rows >= 1
    assert worksheet.row_count >= 105


def test_stock_dropdown_includes_validation_required_for_active_shop(monkeypatch):
    monkeypatch.setattr(
        "projects.seller_workspace.shop.sheet_actions.get_shop_quantities_database",
        lambda shop_id: {"Suiveur": 1, "Toujours": 2, "Auto": 3, "Validation req.": 4},
    )
    worksheet = Worksheet([])
    labels = update_listing_stock_validation(1, Spreadsheet(worksheet))
    assert labels == ["Suiveur", "Toujours", "Auto", "Validation req."]
    args, kwargs = worksheet.validations[0]
    assert args[0] == "T9:T1000"
    assert args[2] == labels
    assert kwargs["strict"] is True


def test_published_product_is_appended_after_last_url_in_column_e(monkeypatch):
    products = (
        ["Référence", "Titre", "En ligne", "Listé", "Lien", "Catalogue"],
        [("NEW", "New product", "Oui", 1, "https://supplier.test/new", "PERSO")],
    )
    monkeypatch.setattr("projects.seller_workspace.shop.sheet_actions.get_shop_products_database", lambda shop_id: products)
    rows = [
        ["Référence", "Titre", "En ligne", "Listé", "Lien", "Catalogue"],
        ["OLD", "Old", "Oui", "1", "https://supplier.test/old", "PERSO"],
        ["", "provisioned formula", "", "", "", ""],
        ["OLDER", "Older", "Oui", "1", "https://supplier.test/older", "PERSO"],
        ["", "another provisioned row", "", "", "", ""],
    ]
    worksheet = Worksheet(rows)

    row = add_published_product_to_sheet(1, Spreadsheet(worksheet, "Produits"), reference="NEW")

    assert row == 5
    assert worksheet.updates == [
        (
            "A5:F5",
            [["NEW", "New product", "Oui", 1, "https://supplier.test/new", "PERSO"]],
            "USER_ENTERED",
        )
    ]


def test_published_product_reuses_existing_supplier_url_row(monkeypatch):
    products = (
        ["Référence", "Titre", "En ligne", "Listé", "Lien"],
        [("NEW", "Updated", "Oui", 1, "https://supplier.test/new")],
    )
    monkeypatch.setattr("projects.seller_workspace.shop.sheet_actions.get_shop_products_database", lambda shop_id: products)
    worksheet = Worksheet(
        [
            ["Référence", "Titre", "En ligne", "Listé", "Lien"],
            ["NEW", "Old", "Non", "0", "https://supplier.test/new"],
        ]
    )

    row = add_published_product_to_sheet(1, Spreadsheet(worksheet, "Produits"), reference="NEW")

    assert row == 2
    assert worksheet.updates[0][0] == "A2:E2"
