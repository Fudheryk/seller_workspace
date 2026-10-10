from projects.seller_workspace.providers.amazon import marketplace as MP


def test_amazon_url_and_marketplace_helpers():
    assert MP.isProductAmazon("https://www.amazon.fr/dp/B000000000") is True
    assert MP.isProductAmazon(None) is False
    assert MP._marketplace_suffix("https://www.amazon.de/dp/B000000000") == "de"
    assert MP._expected_currency("https://www.amazon.co.uk/dp/B000000000") == (
        "GBP",
        ("GBP", "£"),
        "en-GB,en;q=0.9",
    )
    assert MP._expected_currency("https://www.amazon.fr/dp/B000000000")[0] == "EUR"
    assert MP._expected_currency("https://www.amazon.com/dp/B000000000")[0] == "USD"
    assert MP._expected_currency("https://www.amazon.com.au/dp/B000000000")[0] is None


def test_seen_as_uk_and_captcha_detection():
    assert MP._is_seen_as_uk("Add to Basket<br>Dispatches from Amazon.co.uk") is True
    assert MP._is_seen_as_uk("This item cannot be delivered to your selected location") is False
    assert MP._is_seen_as_uk("Some product page") is True
    assert MP._is_captcha_page("Enter the characters you see below") is True
    assert MP._is_captcha_page("regular product page") is False


def test_product_page_with_dormant_captcha_assets_is_not_a_captcha():
    html = """
    <html><head><script src="/assets/captcha.js"></script></head><body>
      <a href="/continue-shopping">Continue shopping</a>
      <h1>Product title</h1>
      <div id="availability">Currently unavailable.</div>
    </body></html>
    """

    assert MP._is_captcha_page(html) is False
