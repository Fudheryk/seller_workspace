from projects.seller_workspace.services.ebay.listing_table_sort import sort_listing_payloads


def test_numeric_columns_are_sorted_as_numbers_and_keep_missing_values_last():
    listings = [
        {"ebayId": "111", "availableQuantity": 111},
        {"ebayId": "9", "availableQuantity": None},
        {"ebayId": "2", "availableQuantity": 2},
    ]

    ascending = sort_listing_payloads(listings, sort_by="stock", direction="asc")
    descending = sort_listing_payloads(listings, sort_by="stock", direction="desc")

    assert [row["ebayId"] for row in ascending] == ["2", "111", "9"]
    assert [row["ebayId"] for row in descending] == ["111", "2", "9"]


def test_product_sort_uses_natural_numeric_order():
    listings = [
        {"ebayId": "3", "title": "Product 111"},
        {"ebayId": "1", "title": "Product 2"},
        {"ebayId": "2", "title": "Product 10"},
    ]

    result = sort_listing_payloads(listings, sort_by="product", direction="asc")

    assert [row["title"] for row in result] == ["Product 2", "Product 10", "Product 111"]


def test_price_and_profit_sort_use_decimal_values():
    listings = [
        {"ebayId": "1", "targetPrice": "111.00", "profitEstimate": {"available": True, "value": "8.5"}},
        {"ebayId": "2", "targetPrice": "2.00", "profitEstimate": {"available": True, "value": "11.0"}},
    ]

    by_price = sort_listing_payloads(listings, sort_by="price", direction="asc")
    by_profit = sort_listing_payloads(listings, sort_by="profit", direction="desc")

    assert [row["ebayId"] for row in by_price] == ["2", "1"]
    assert [row["ebayId"] for row in by_profit] == ["2", "1"]


def test_ads_sort_uses_effective_rate_and_keeps_missing_values_last():
    listings = [
        {"ebayId": "1", "advertising": {"mode": "managed", "rate": "2.0"}},
        {"ebayId": "2", "advertising": {"mode": "custom", "rate": "3.5"}},
        {"ebayId": "3", "advertising": {"rate": None}},
    ]

    ascending = sort_listing_payloads(listings, sort_by="ads", direction="asc")
    descending = sort_listing_payloads(listings, sort_by="ads", direction="desc")

    assert [row["ebayId"] for row in ascending] == ["1", "2", "3"]
    assert [row["ebayId"] for row in descending] == ["2", "1", "3"]


def test_available_duration_sort_is_numeric_and_keeps_inactive_rows_last():
    listings = [
        {"ebayId": "1", "availableDays": 11},
        {"ebayId": "2", "availableDays": 2},
        {"ebayId": "3", "availableDays": None},
    ]

    result = sort_listing_payloads(listings, sort_by="available", direction="asc")

    assert [row["ebayId"] for row in result] == ["2", "1", "3"]
