from projects.seller_workspace.services.ebay.source_currency import infer_source_currency


def test_regional_supplier_domains_define_the_stored_price_currency():
    assert infer_source_currency("https://www.vevor.com/item", "EUR") == "USD"
    assert infer_source_currency("https://www.vevor.de/item", "USD") == "EUR"
    assert infer_source_currency("https://www.amazon.co.uk/dp/ABC", "EUR") == "GBP"


def test_explicit_generated_url_currency_has_priority_and_unknown_hosts_fall_back():
    assert infer_source_currency(
        "https://w3line.pro:2590/productId/1/currency/USD/shipTo/US", "EUR"
    ) == "USD"
    assert infer_source_currency("https://supplier.example/item", "EUR") == "EUR"
