# test_amazon_unit.py
#
# Tests unitaires pour amazon.py (scraping HTML uniquement, sans PA-API).
# Lancer avec : pytest test_amazon_unit.py -v

from pathlib import Path
from unittest.mock import Mock, patch

from projects.seller_workspace.core.url_utils import clean_url
from projects.seller_workspace.providers import amazon as AM

# ---------------------------------------------------------------------------
# URL helpers
# ---------------------------------------------------------------------------


def test_clean_url_keeps_non_amazon_behavior():
    url = "https://vevor.co.uk/some-product-p_123?utm_source=test"
    assert clean_url(url) == "https://vevor.co.uk/some-product-p_123"


def test_clean_url_normalizes_amazon_url_to_dp_asin():
    url = (
        "https://www.amazon.co.uk/Revlon-RVDR5823UK1-Fast-Light-Dryer/"
        "dp/B01N5M0HTL/ref=sr_1_6?crid=abc&keywords=hair+dryer"
    )
    assert clean_url(url) == "https://www.amazon.co.uk/dp/B01N5M0HTL"


# ---------------------------------------------------------------------------
# URL validation
# ---------------------------------------------------------------------------


def test_scrape_amazon_invalid_url_returns_error():
    result = AM.scrape_amazon(None, "https://www.ebay.co.uk/itm/123456", 0)
    assert result == (0.0, 0, 0, "AMAZON_INVALID_URL")


# ---------------------------------------------------------------------------
# CAPTCHA
# ---------------------------------------------------------------------------


def test_scrape_amazon_returns_captcha_error_on_captcha_page():
    html = """
    <html><body>
      <h4>Enter the characters you see below</h4>
      <p>Sorry, we just need to make sure you're not a robot.</p>
      <img src="/captcha/01234.png" />
    </body></html>
    """
    response = Mock()
    response.status_code = 200
    response.text = html
    result = AM.scrape_amazon(response, "https://www.amazon.co.uk/dp/B01N5M0HTL", 0)
    assert result[3] == "AMAZON_CAPTCHA"
    assert result[0] == 0.0
    assert result[1] == 0


def test_scrape_amazon_detects_validatecaptcha_variant():
    html = """
    <html><body>
      <form action="/errors/validateCaptcha">
        <button>Continue shopping</button>
      </form>
    </body></html>
    """
    response = Mock()
    response.status_code = 200
    response.text = html
    result = AM.scrape_amazon(response, "https://www.amazon.co.uk/dp/B01N5M0HTL", 0)
    assert result == (0.0, 0, 0, "AMAZON_CAPTCHA")


def test_amazon_soft_404_is_unavailable_not_captcha():
    html = """
    <html><head><title>Amazon.co.uk: Looking for something?</title></head><body>
      <h1>Looking for something?</h1>
      <p>We’re sorry. The Web address you entered is not a functioning page on our site.</p>
      <a href="/ref=cs_404_link">Click here to go back to the Amazon home page</a>
      <script>const dormantRoute = '/errors/validateCaptcha';</script>
    </body></html>
    """
    response = Mock(status_code=200, text=html)

    assert AM._is_not_found_page(html) is True
    assert AM._is_captcha_page(html) is False
    assert AM.scrape_amazon(response, "https://www.amazon.co.uk/dp/B0FCFZDY9Y", 0) == (
        0.0,
        0,
        0,
        "AMAZON_NOT_FOUND",
    )


def test_scrape_amazon_returns_uk_context_required_on_marker():
    html = "<html><body>AMAZON_UK_CONTEXT_REQUIRED</body></html>"
    response = Mock()
    response.status_code = 200
    response.text = html
    result = AM.scrape_amazon(response, "https://www.amazon.co.uk/dp/B01N5M0HTL", 0)
    assert result == (0.0, 0, 0, "AMAZON_UK_CONTEXT_REQUIRED")


# ---------------------------------------------------------------------------
# Geolocation detection — _is_seen_as_uk
# ---------------------------------------------------------------------------


def test_is_seen_as_uk_returns_true_with_add_to_basket():
    html = "<html><body>Add to Basket<br/>Add to Basket</body></html>"
    assert AM._is_seen_as_uk(html) is True


def test_is_seen_as_uk_returns_true_with_amazon_co_uk_signals():
    html = """
    <html><body>
      Dispatches from Amazon.co.uk
      Sold by Amazon.co.uk
    </body></html>
    """
    assert AM._is_seen_as_uk(html) is True


def test_is_seen_as_uk_returns_false_with_location_unavailable():
    html = """
    <html><body>
      <p>This item cannot be delivered to your selected location.</p>
    </body></html>
    """
    assert AM._is_seen_as_uk(html) is False


def test_is_seen_as_uk_returns_false_with_does_not_ship():
    html = """
    <html><body>
      <p>This item does not ship to Thailand.</p>
    </body></html>
    """
    assert AM._is_seen_as_uk(html) is False


def test_is_seen_as_uk_returns_true_when_ambiguous():
    """Sans signal clair dans un sens ou l'autre, on suppose UK."""
    html = "<html><body><p>Some product page</p></body></html>"
    assert AM._is_seen_as_uk(html) is True


def test_is_seen_as_uk_returns_true_when_non_uk_but_strong_uk_signals():
    """Si la page a un signal négatif MAIS aussi 2+ signaux UK, on reste UK."""
    html = """
    <html><body>
      Add to Basket
      Dispatches from Amazon.co.uk
      This item does not ship to your location.
    </body></html>
    """
    assert AM._is_seen_as_uk(html) is True


# ---------------------------------------------------------------------------
# Stock extraction — _qty helper
# ---------------------------------------------------------------------------


def _qty(html: str, seen_as_uk: bool = True) -> int:
    """Helper : crée soup et appelle _extract_quantity_html avec la bonne signature."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    return AM._extract_quantity_html(soup, html, seen_as_uk=seen_as_uk)


def test_extract_quantity_currently_unavailable_seen_as_uk_returns_0():
    """Vu comme UK : 'currently unavailable' sans bouton = hors stock."""
    html = "<html><body><span id='availability'>Currently unavailable.</span></body></html>"
    assert _qty(html, seen_as_uk=True) == 0


def test_extract_quantity_currently_unavailable_not_seen_as_uk_returns_0():
    """Vu hors UK : 'currently unavailable' ignoré → 0 par défaut (pas d'autre signal)."""
    html = "<html><body><span id='availability'>Currently unavailable.</span></body></html>"
    assert _qty(html, seen_as_uk=False) == 0


def test_extract_quantity_add_to_basket_not_seen_as_uk_returns_1():
    """Bouton #add-to-cart-button présent = en stock même si vu hors UK."""
    html = "<html><body><button id='add-to-cart-button'>Add to Basket</button><span id='availability'>In stock</span></body></html>"
    assert _qty(html, seen_as_uk=False) == 1


def test_extract_quantity_out_of_stock_strict_always_returns_0():
    """'out of stock' est toujours hors stock quelle que soit la géoloc."""
    html = "<html><body><span id='availability'>Out of Stock.</span></body></html>"
    assert _qty(html, seen_as_uk=True) == 0
    assert _qty(html, seen_as_uk=False) == 0


def test_extract_quantity_canaddtocart_true_returns_1():
    html = '<html><body><script>{"canaddtocart":true}</script></body></html>'
    assert _qty(html, seen_as_uk=True) == 1
    assert _qty(html, seen_as_uk=False) == 1


def test_extract_quantity_canaddtocart_false_returns_0():
    html = '<html><body><script>{"canaddtocart":false}</script></body></html>'
    assert _qty(html, seen_as_uk=True) == 0
    assert _qty(html, seen_as_uk=False) == 0


# ---------------------------------------------------------------------------
# Full scrape — UK product
# Les HTML de test incluent #add-to-cart-button et #availability
# pour simuler la vraie structure du buybox Amazon.
# ---------------------------------------------------------------------------


def test_scrape_amazon_basic_uk_product():
    html = """
    <html><body>
      <span id="productTitle">Revlon Hair Dryer</span>
      <span class="a-price"><span class="a-offscreen">£39.99</span></span>
      <button id="add-to-cart-button">Add to Basket</button>
      <span id="availability">In stock</span>
    </body></html>
    """
    response = Mock()
    response.status_code = 200
    response.text = html
    price, quantity, online, title = AM.scrape_amazon(response, "https://www.amazon.co.uk/dp/B01N5M0HTL", 0)
    assert title == "Revlon Hair Dryer"
    assert price == 39.99
    assert quantity == 1
    assert online == 1


def test_scrape_amazon_out_of_stock_uk():
    html = """
    <html><body>
      <span id="productTitle">Unavailable Product</span>
      <span class="a-price"><span class="a-offscreen">£25.00</span></span>
      <span id="availability">Currently unavailable.</span>
    </body></html>
    """
    response = Mock()
    response.status_code = 200
    response.text = html
    price, quantity, online, title = AM.scrape_amazon(response, "https://www.amazon.co.uk/dp/B01N5M0HTL", 0)
    assert quantity == 0
    assert price == 0.0


def test_scrape_amazon_hors_uk_currently_unavailable_with_basket():
    """
    Simule une IP hors UK : page contient 'currently unavailable' (livraison impossible)
    mais aussi le bouton #add-to-cart-button + #availability=In stock.
    Le produit est en stock, juste pas livrable depuis TH → quantity=1.
    """
    html = """
    <html><body>
      <span id="productTitle">UK Product</span>
      <span class="a-price"><span class="a-offscreen">£15.00</span></span>
      <p>This item cannot be delivered to your selected location.</p>
      <p>Currently unavailable.</p>
      <button id="add-to-cart-button">Add to Basket</button>
      <span id="availability">In stock</span>
    </body></html>
    """
    response = Mock()
    response.status_code = 200
    response.text = html
    price, quantity, online, title = AM.scrape_amazon(response, "https://www.amazon.co.uk/dp/B01N5M0HTL", 0)
    assert quantity == 1
    assert price == 15.0


def test_scrape_amazon_hors_uk_no_basket_signal():
    """
    IP hors UK, page dit 'cannot be dispatched', pas de bouton add-to-cart.
    Résultat attendu : quantity=0 (on ne peut pas confirmer le stock réel).
    """
    html = """
    <html><body>
      <span id="productTitle">UK Product</span>
      <span class="a-price"><span class="a-offscreen">£15.00</span></span>
      <span id="availability">This item cannot be dispatched to your selected delivery location.</span>
    </body></html>
    """
    response = Mock()
    response.status_code = 200
    response.text = html
    price, quantity, online, title = AM.scrape_amazon(response, "https://www.amazon.co.uk/dp/B01N5M0HTL", 0)
    assert quantity == 0


# ---------------------------------------------------------------------------
# Currency preference
# ---------------------------------------------------------------------------


def test_scrape_amazon_prefers_marketplace_currency_gbp():
    html = """
    <html><body>
      <span id="productTitle">Mixed Currency Product</span>
      <span class="a-price"><span class="a-offscreen">THB 551.44</span></span>
      <span class="a-price"><span class="a-offscreen">£19.99</span></span>
      <button id="add-to-cart-button">Add to Basket</button>
      <span id="availability">In stock</span>
    </body></html>
    """
    response = Mock()
    response.status_code = 200
    response.text = html
    price, quantity, online, title = AM.scrape_amazon(response, "https://www.amazon.co.uk/dp/B01N5M0HTL", 0)
    assert price == 19.99
    assert quantity == 1


def test_scrape_amazon_prefers_marketplace_currency_eur():
    html = """
    <html><body>
      <span id="productTitle">Euro Product</span>
      <span class="a-price"><span class="a-offscreen">THB 551.44</span></span>
      <span class="a-price"><span class="a-offscreen">€44,90</span></span>
      <button id="add-to-cart-button">Add to Basket</button>
      <span id="availability">In stock</span>
    </body></html>
    """
    response = Mock()
    response.status_code = 200
    response.text = html
    price, quantity, online, title = AM.scrape_amazon(response, "https://www.amazon.fr/dp/B0FT83F1WX", 0)
    assert price == 44.90
    assert quantity == 1


# ---------------------------------------------------------------------------
# Price to pay vs RRP
# ---------------------------------------------------------------------------


def test_scrape_amazon_prefers_price_to_pay_over_rrp():
    html = """
    <html><body>
      <input type="hidden" name="items[0.base][customerVisiblePrice][amount]" value="13.31" />
      <input type="hidden" name="items[0.base][customerVisiblePrice][currencyCode]" value="GBP" />
      <span class="a-price"><span class="a-offscreen">£13.31</span></span>
      <span class="basisPrice">RRP: <span class="a-price"><span class="a-offscreen">£16.38</span></span></span>
      <span id="productTitle">Revlon RVDR5823 Fast and Light Hair Dryer, 2000W</span>
      <button id="add-to-cart-button">Add to Basket</button>
      <span id="availability">In stock</span>
    </body></html>
    """
    response = Mock()
    response.status_code = 200
    response.text = html
    price, quantity, online, title = AM.scrape_amazon(response, "https://www.amazon.co.uk/dp/B01N5M0HTL", 0)
    assert price == 13.31
    assert quantity == 1


# ---------------------------------------------------------------------------
# UK-specific signals
# ---------------------------------------------------------------------------


def test_scrape_amazon_detects_add_to_basket_as_in_stock():
    html = """
    <html><body>
      <span id="productTitle">UK Basket Product</span>
      <span class="a-price"><span class="a-offscreen">£15.00</span></span>
      <button id="add-to-cart-button">Add to Basket</button>
      <span id="availability">In stock</span>
    </body></html>
    """
    response = Mock()
    response.status_code = 200
    response.text = html
    price, quantity, online, title = AM.scrape_amazon(response, "https://www.amazon.co.uk/dp/B01N5M0HTL", 0)
    assert quantity == 1
    assert price == 15.0


# ---------------------------------------------------------------------------
# Metadata signals
# ---------------------------------------------------------------------------


def test_scrape_amazon_prefers_metadata_in_stock_over_text():
    html = """
    <html><body>
      <span id="productTitle">Metadata In Stock Product</span>
      <span id="priceblock_ourprice">£10.00</span>
      <script type="application/json">{"availability":{"status":"IN_STOCK"}}</script>
    </body></html>
    """
    response = Mock()
    response.status_code = 200
    response.text = html
    price, quantity, online, title = AM.scrape_amazon(response, "https://www.amazon.co.uk/dp/B01N5M0HTL", 0)
    assert quantity == 1
    assert price == 10.0


def test_scrape_amazon_prefers_metadata_out_of_stock_over_text():
    html = """
    <html><body>
      <span id="productTitle">Metadata Out Of Stock Product</span>
      <span id="priceblock_ourprice">£10.00</span>
      <script type="application/json">{"availability":{"status":"OUT_OF_STOCK"}}</script>
      <button id="add-to-cart-button">Add to Basket</button>
      <span id="availability">In stock</span>
    </body></html>
    """
    response = Mock()
    response.status_code = 200
    response.text = html
    price, quantity, online, title = AM.scrape_amazon(response, "https://www.amazon.co.uk/dp/B01N5M0HTL", 0)
    assert quantity == 0
    assert price == 0.0


# ---------------------------------------------------------------------------
# HTTP errors
# ---------------------------------------------------------------------------


def test_scrape_amazon_http_error_returns_error():
    response = Mock()
    response.status_code = 503
    response.text = ""
    result = AM.scrape_amazon(response, "https://www.amazon.co.uk/dp/B01N5M0HTL", 0)
    assert result == (0.0, 0, 0, "AMAZON_HTTP_ERROR")


# ---------------------------------------------------------------------------
# Auto-fetch (response=None)
# ---------------------------------------------------------------------------


def test_scrape_amazon_auto_fetches_when_no_response():
    html = """
    <html><body>
      <span id="productTitle">Auto Fetched Product</span>
      <span class="a-price"><span class="a-offscreen">£29.99</span></span>
      <button id="add-to-cart-button">Add to Basket</button>
      <span id="availability">In stock</span>
    </body></html>
    """
    mock_response = Mock()
    mock_response.status_code = 200
    mock_response.text = html
    with patch.object(AM.service, "fetch_with_retry", return_value=mock_response):
        price, quantity, online, title = AM.scrape_amazon(None, "https://www.amazon.co.uk/dp/B01N5M0HTL", 0)
    assert title == "Auto Fetched Product"
    assert price == 29.99
    assert quantity == 1


def test_scrape_amazon_auto_fetch_network_error_returns_http_error():
    with patch.object(AM.service, "fetch_with_retry", side_effect=Exception("network down")):
        result = AM.scrape_amazon(None, "https://www.amazon.co.uk/dp/B01N5M0HTL", 0)
    assert result == (0.0, 0, 0, "AMAZON_HTTP_ERROR")


# ---------------------------------------------------------------------------
# Real HTML file
# ---------------------------------------------------------------------------


def test_scrape_amazon_out_of_stock_from_real_html_source():
    html_path = Path("projects/seller_workspace/tests/fixtures/amazon-source-web-nok.txt")
    if not html_path.exists():
        import pytest

        pytest.skip("Fichier tests/fixtures/amazon-source-web-nok.txt absent.")

    html = html_path.read_text(encoding="utf-8", errors="ignore")
    response = Mock()
    response.status_code = 200
    response.text = html
    price, quantity, online, title = AM.scrape_amazon(response, "https://www.amazon.co.uk/dp/B0N6J6MD9Q", 0)
    assert online == 1
    assert title != "AMAZON_TITLE_NOT_FOUND"
    assert price == 0.0
    assert quantity == 0
