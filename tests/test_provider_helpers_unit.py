from unittest.mock import MagicMock, patch

import pytest

from projects.seller_workspace.providers import aosom as AO
from projects.seller_workspace.providers import tbtrade as TB
from projects.seller_workspace.providers import vevor as VV


@pytest.fixture(autouse=True)
def confirmed_feed_sources(monkeypatch):
    monkeypatch.setattr(AO.service, "aosom_feed_source", lambda: "http")
    monkeypatch.setattr(TB.service, "tbtrade_feed_source", lambda: "http")


def _response(html: str, status: int = 200):
    response = MagicMock()
    response.status_code = status
    response.text = html
    response.content = html.encode("utf-8")
    return response


def test_aosom_url_sku_title_and_error_paths(monkeypatch):
    assert AO.isProductAosom("https://www.aosom.co.uk/item/product~SKU123.html") is True
    assert AO.isProductAosom("https://example.com/item/product~SKU123.html") is False
    assert AO.getProductAOSOMInfoFromUrl("https://www.aosom.co.uk/item/name~SKU123.html") == "SKU123"
    assert AO.getProductAOSOMInfoFromUrl("https://www.aosom.co.uk/item/name-SKU456.html") == "SKU456"
    assert AO.getProductAOSOMInfoFromUrl("https://www.aosom.co.uk/item/name.html") is None
    assert AO.extract_title_from_url("https://www.aosom.co.uk/item/nice-product~SKU123.html") == "nice product"
    assert AO.extract_title_from_url("https://www.aosom.co.uk/item/name.html") is None

    monkeypatch.setattr(AO.service, "console", lambda *args, **kwargs: None)
    with patch(
        "projects.seller_workspace.providers.aosom.service.load_aosom_feed", return_value={"SKU": {"WholeSale Price": "bad", "Stock": "In Stock"}}
    ):
        assert AO.getProductAOSOMInfo("SKU", "https://www.aosom.co.uk/item/name~SKU.html") == (
            0.0,
            0,
            0,
            "AOSOM SKU error",
        )

    assert AO.scrape_aosom(None, "https://example.com/not-aosom.html", 0) == (
        0.0,
        0,
        0,
        "AOSOM_TITLE_NOT_FOUND",
    )
    assert AO.scrape_aosom(None, "https://www.aosom.co.uk/item/name.html", 0) == (
        0.0,
        0,
        0,
        "AOSOM_TITLE_NOT_FOUND",
    )


def test_aosom_numeric_stock_is_in_stock():
    with patch(
        "projects.seller_workspace.providers.aosom.service.load_aosom_feed",
        return_value={"SKU": {"WholeSale Price": "19.99 GBP", "Stock": "3"}},
    ):
        assert AO.getProductAOSOMInfo("SKU", "https://www.aosom.co.uk/item/name~SKU.html")[:3] == (
            19.99,
            1,
            1,
        )


def test_aosom_current_feed_price_includes_shipping():
    with patch(
        "projects.seller_workspace.providers.aosom.service.load_aosom_feed",
        return_value={
            "SKU": {
                "2B Product Price": "19.99 GBP",
                "shiping_fee": "3.01",
                "Stock": "In Stock",
            }
        },
    ):
        assert AO.getProductAOSOMInfo(
            "SKU", "https://www.aosom.co.uk/item/name~SKU.html"
        )[:3] == (23.0, 1, 1)


def test_tbtrade_url_helpers_and_error_paths(monkeypatch):
    assert TB._normalize_url(" HTTP://TBTRADE.CO.UK/product.html/ ") == "https://tbtrade.co.uk/product.html"
    assert TB._normalize_url("") == ""
    assert TB.isProductTbtrade("https://tbtrade.co.uk/product.html") is True
    assert TB.isProductTbtrade(None) is False

    monkeypatch.setattr(TB.service, "console", lambda *args, **kwargs: None)
    with patch(
        "projects.seller_workspace.providers.tbtrade.service.getProductTBTradeInfoFromUrl",
        return_value={"price": "bad", "stock_level": "1", "status": "enabled", "sku": "SKU"},
    ):
        assert TB.getProductTBTradeInfo("https://tbtrade.co.uk/product.html") == (
            0.0,
            0,
            0,
            "TBTrade SKU error",
        )


def test_tbtrade_invalid_stock_falls_back_to_out_of_stock():
    row = {
        "price": "12.00 gbp",
        "stock_level": "not-a-number",
        "status": "enabled",
        "stock_availaiblity": "In Stock",
        "title": "",
        "sku": "SKU123",
    }
    with patch("projects.seller_workspace.providers.tbtrade.service.getProductTBTradeInfoFromUrl", return_value=row):
        assert TB.getProductTBTradeInfo("https://tbtrade.co.uk/product.html") == (
            0.0,
            0,
            1,
            "TBTrade SKU123",
        )


def test_vevor_low_level_parsers_and_fallbacks():
    assert list(VV._regex_variants(r"{\"availability\":\"https:\/\/schema.org\/InStock\"}"))[-1] == (
        '{"availability":"https://schema.org/InStock"}'
    )
    assert VV._clean_text(" A\\u002FB&nbsp;  C ") == "A/B C"
    assert VV._parse_price(None) is None
    assert VV._parse_price("GBP") is None
    assert VV._parse_price("12,50") == 12.50
    assert VV._status_from_value(None) is None
    assert VV._status_from_value("Available") == "instock"
    assert VV._status_from_value("https://schema.org/SoldOut") == "soldout"
    assert VV._is_product_node({"@type": ["Thing", "Product"]}) is True


def test_vevor_jsonld_and_html_title_variants():
    nested = """
    <script type="application/ld+json">
    {"@graph":[{"@type":"Product","name":"Nested Product","offers":{"lowPrice":"15.99","availability":"InStock"}}]}
    </script>
    """
    invalid = '<script type="application/ld+json">{bad json</script>'
    meta_title = '<meta property="og:title" content="Meta Product" />'

    assert VV._extract_json_ld_product(nested) == {
        "title": "Nested Product",
        "price": 15.99,
        "availability": "instock",
    }
    assert VV._extract_json_ld_product(invalid) == {}
    assert VV.get_html_title(_response("", status=500)) == "No title found"
    assert VV.get_html_title(_response(meta_title)) == "Meta Product"


def test_vevor_regex_extractors_and_unknown_availability():
    html = r"""
    <html><body>
      <script>{\"productName\":\"Regex Product\",\"shopPrice\":\"33.20\",\"inventory\":0}</script>
    </body></html>
    """

    assert VV._extract_regex_price(html) == 33.20
    assert VV._extract_regex_stock(html) == 0
    assert VV._extract_regex_availability(html) is None
    assert VV._extract_regex_title(html) == "Regex Product"

    price, quantity, online, title = VV.scrape_vevor(_response(html), "https://www.vevor.co.uk/p_123", 0)
    assert price == 0.0
    assert quantity == 0
    assert online == 1
    assert title == "Regex Product"


def test_vevor_unknown_or_contradictory_availability_is_unconfirmed():
    unknown = '<html><head><title>VEVOR Product</title></head><body></body></html>'
    mixed = """
    <html><head><title>VEVOR Product</title></head><body>
      <script>{"availability":"https://schema.org/InStock"}</script>
      <script>{"availability":"https://schema.org/OutOfStock"}</script>
    </body></html>
    """

    assert VV._extract_regex_availability(mixed) is None
    for html in (unknown, mixed):
        price, quantity, online, title = VV.scrape_vevor(
            _response(html), "https://www.vevor.co.uk/p_123", 0
        )
        assert (price, quantity, online, title) == (
            0.0,
            0,
            1,
            "VEVOR_UNCONFIRMED",
        )
