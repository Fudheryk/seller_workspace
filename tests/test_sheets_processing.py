import projects.seller_workspace.sheets.processing as SP


def test_product_domain_normalizes_chickenkiller_subdomains():
    assert SP.product_domain("https://www.tracked.test/path") == "tracked.test"
    assert SP.product_domain("https://michevre.chickenkiller.com/product/123") == "w3line.pro"
    assert SP.product_domain("https://w3line.pro:2590/product/123") == "w3line.pro"


def test_process_shop_listing_splits_updates_inserts_and_deletes(monkeypatch):
    monkeypatch.setattr(SP, "console", lambda *args, **kwargs: None)
    dependencies = {
        "get_shop_listing_database": lambda shop_id: {"EXISTING", "REMOVE"},
        "get_products": lambda shop_id: {"EXISTING": 10, "NEW": 20},
        "get_shop_quantities_database": lambda shop_id: {"1": 100, "2": 200},
    }
    listing_sheet = {
        "listing_data": [
            {"reference": "EXISTING", "ebay_id": "111", "margin": "1.5", "quantity": "1", "stock_pending": "2"},
            {"reference": "NEW", "ebay_id": "222", "margin": "2.5", "quantity": "2", "stock_pending": "0"},
            {"reference": "MISSING", "ebay_id": "333", "margin": "3.5", "quantity": "2"},
        ]
    }

    updates, inserts, deletes = SP.process_shop_listing("7", listing_sheet, dependencies=dependencies)

    assert updates == [(111, 1.5, 100, 1, 10, 7)]
    assert inserts == [(7, 20, 222, 2.5, 200)]
    assert deletes == {"REMOVE"}


def test_process_shop_listing_ignores_malformed_rows(monkeypatch):
    messages = []
    monkeypatch.setattr(SP, "console", lambda *args, **kwargs: messages.append(args))
    dependencies = {
        "get_shop_listing_database": lambda shop_id: {"REMOVE"},
        "get_products": lambda shop_id: {},
        "get_shop_quantities_database": lambda shop_id: {},
    }

    updates, inserts, deletes = SP.process_shop_listing(
        "7",
        {"listing_data": [{"reference": "BROKEN"}]},
        dependencies=dependencies,
    )

    assert updates == []
    assert inserts == []
    assert deletes == {"REMOVE"}
    assert any("Listing en cause" in args[1] for args in messages if len(args) > 1)


def test_process_shop_products_classifies_existing_new_and_removed(monkeypatch):
    monkeypatch.setattr(SP, "console", lambda *args, **kwargs: None)
    dependencies = {
        "get_shop_products_database": lambda shop_id: (
            ["URL", "Référence"],
            [["https://example.com/old", "KEEP"], ["https://example.com/remove", "REMOVE"]],
        ),
        "time": lambda: 1234,
        "get_products": lambda: {
            "https://tracked.test/existing": "KEEP",
            "https://tracked.test/add": "ADD",
        },
        "get_tracked_platform_domains": lambda: ["tracked.test", "w3line.pro"],
        "get_shop_catalog": lambda shop_id: 42,
        "get_product_id_by_reference": lambda reference: {"ADD": 99}[reference],
        "clean_url": lambda url: url.rstrip("/"),
    }

    inserts, new_products, deletes = SP.process_shop_products(
        "7",
        [
            "https://tracked.test/existing/",
            "https://tracked.test/add/",
            "https://tracked.test/new/",
            "https://unknown.test/item/",
        ],
        dependencies=dependencies,
    )

    assert inserts == [(42, 99, 1234, 1234)]
    assert new_products == [("https://tracked.test/new", 42)]
    assert deletes == {"REMOVE"}
