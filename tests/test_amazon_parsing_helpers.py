from bs4 import BeautifulSoup

from projects.seller_workspace.providers import amazon as AM


def _soup(html: str):
    return BeautifulSoup(html, "html.parser")


def _price(html: str, url: str = "https://www.amazon.co.uk/dp/B01N5M0HTL") -> float:
    return AM._extract_price_html(_soup(html), html, url)


def _qty(html: str, seen_as_uk: bool = True) -> int:
    return AM._extract_quantity_html(_soup(html), html, seen_as_uk=seen_as_uk)


def test_simple_response_and_marketplace_helpers():
    response = AM._SimpleResponse(202, "body", "https://example.test")

    assert response.status_code == 202
    assert response.text == "body"
    assert response.url == "https://example.test"
    assert AM.isProductAmazon("https://www.amazon.fr/dp/B000000000") is True
    assert AM.isProductAmazon(None) is False
    assert AM._marketplace_suffix("https://www.amazon.de/dp/B000000000") == "de"
    assert AM._expected_currency("https://www.amazon.com/dp/B000000000")[0] == "USD"
    assert AM._expected_currency("https://www.amazon.com.au/dp/B000000000")[0] is None


def test_parse_price_handles_common_number_formats():
    assert AM._parse_price(None) is None
    assert AM._parse_price("") is None
    assert AM._parse_price("GBP") is None
    assert AM._parse_price("£1,234.56") == 1234.56
    assert AM._parse_price("€1.234,56") == 1234.56
    assert AM._parse_price("12,50") == 12.50


def test_title_extraction_falls_back_to_title_tag_and_default():
    assert AM._extract_title_html(_soup("<title> Browser Title </title>")) == "Browser Title"
    assert AM._extract_title_html(_soup("<html><body></body></html>")) == "AMAZON_TITLE_NOT_FOUND"


def test_price_extraction_uses_hidden_buybox_price_and_skips_mismatched_currency():
    html = """
    <html><body>
      <input name="items[0.base][customerVisiblePrice][amount]" value="" />
      <input name="items[1.base][customerVisiblePrice][amount]" value="9.99" />
      <input name="items[1.base][customerVisiblePrice][currencyCode]" value="USD" />
      <input name="items[2.base][customerVisiblePrice][amount]" value="13.49" />
      <input name="items[2.base][customerVisiblePrice][currencyCode]" value="GBP" />
    </body></html>
    """

    assert _price(html) == 13.49


def test_price_extraction_uses_price_to_pay_and_standard_selectors():
    price_to_pay = """
    <div id="corePriceDisplay_desktop_feature_div">
      <span class="priceToPay"><span class="a-offscreen">£22.10</span></span>
    </div>
    """
    standard = '<span id="priceblock_dealprice">£17.25</span>'

    assert _price(price_to_pay) == 22.10
    assert _price(standard) == 17.25


def test_price_extraction_uses_meta_jsonld_and_regex_fallbacks():
    meta = '<meta property="product:price:amount" content="31.99" />'
    json_ld_dict = """
    <script type="application/ld+json">
    {"@type":"Product","offers":{"price":"44.90"}}
    </script>
    """
    json_ld_list = """
    <script type="application/ld+json">
    [{"@type":"Product","offers":[{"price":"54.90"}]}]
    </script>
    """
    invalid_json_then_regex = """
    <script type="application/ld+json">{bad json</script>
    <div>Current price: £ 1,234.56</div>
    """

    assert _price(meta) == 31.99
    assert _price(json_ld_dict) == 44.90
    assert _price(json_ld_list) == 54.90
    assert _price(invalid_json_then_regex) == 1234.56
    assert _price("<html></html>") == 0.0


def test_quantity_extraction_covers_dom_metadata_and_text_fallbacks():
    assert _qty('<script>{"availability":{"status":"OUT_OF_STOCK"}}</script>') == 0
    assert _qty('<script>{"availability":{"status":"IN_STOCK"}}</script>') == 1
    assert _qty('<span id="availability">This item cannot be delivered here</span>') == 0
    assert _qty('<span id="availability">In stock</span>') == 1
    assert _qty('<button id="add-to-cart-button">Add to Basket</button>') == 1
    assert _qty("<p>Dispatches from Amazon</p>") == 1
    assert _qty("<p>Temporarily out of stock.</p>") == 0
    assert _qty("<p>Currently unavailable.</p>", seen_as_uk=True) == 0
    assert _qty("<p>No useful signal.</p>") == 0
