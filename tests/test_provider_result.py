import pytest

from projects.seller_workspace.providers.result import ProductScrapeResult


def test_product_scrape_result_converts_tuple_to_named_fields_and_dict():
    result = ProductScrapeResult.from_tuple((12.5, 1, 1, "Product"))

    assert result.price == 12.5
    assert result.quantity == 1
    assert result.online == 1
    assert result.title == "Product"
    assert result.as_dict() == {
        "price": 12.5,
        "quantity": 1,
        "title": "Product",
        "online": 1,
    }


def test_product_scrape_result_rejects_invalid_tuple_shape():
    with pytest.raises(ValueError):
        ProductScrapeResult.from_tuple((1.0, 1, 1))
