from unittest.mock import Mock

import pytest

from projects.seller_workspace.providers import amazon as AM


def _mock_response(html: str):
    response = Mock()
    response.status_code = 200
    response.text = html
    return response


def _build_html(price_gbp: float | None, available: bool) -> str:
    title = "Expected Amazon Product"
    if available:
        return f"""
        <html><body>
          <span id="productTitle">{title}</span>
          <span id="glow-ingress-line2">Deliver to United Kingdom</span>
          <span class="a-price"><span class="a-offscreen">£{price_gbp:.2f}</span></span>
          <button id="add-to-cart-button">Add to Basket</button>
          <span id="availability">In stock</span>
        </body></html>
        """
    return f"""
    <html><body>
      <span id="productTitle">{title}</span>
      <span id="glow-ingress-line2">Deliver to United Kingdom</span>
      <span id="availability">Currently unavailable.</span>
    </body></html>
    """


CASES = [
    ("https://www.amazon.co.uk/dp/B0F7H4ZT2F", 99.99, 1),
    ("https://www.amazon.co.uk/dp/B0DD7TFRC6", 109.99, 1),
    ("https://www.amazon.co.uk/dp/B0GFK2G6ZM", None, 0),
    ("https://www.amazon.co.uk/dp/B0GGRD8XZ6", 179.99, 1),
    ("https://www.amazon.co.uk/dp/B0G412MF9Y", None, 0),
    ("https://www.amazon.co.uk/dp/B0GFJ7J1B2", None, 0),
    ("https://www.amazon.co.uk/dp/B0GL21N77D", 184.99, 1),
    ("https://www.amazon.co.uk/dp/B0G4LLFR1J", 149.97, 1),
    ("https://www.amazon.co.uk/dp/B0FPQTJ8GF", 169.99, 1),
    ("https://www.amazon.co.uk/dp/B0FY5R8926", 169.99, 1),
    ("https://www.amazon.co.uk/dp/B0FVY99W3L", 149.99, 1),
    ("https://www.amazon.co.uk/dp/B0G1SGDXW1", 579.99, 1),
    ("https://www.amazon.co.uk/dp/B0FLDZ671S", 169.99, 1),
    ("https://www.amazon.co.uk/dp/B0GFJSKYQT", 199.99, 1),
    ("https://www.amazon.co.uk/dp/B0FCMRZ6R1", 599.99, 1),
    ("https://www.amazon.co.uk/dp/B0F137DPNM", 162.99, 1),
    ("https://www.amazon.co.uk/dp/B0G1STP557", 239.99, 1),
    ("https://www.amazon.co.uk/dp/B0FVSSXL1D", 359.99, 1),
    ("https://www.amazon.co.uk/dp/B0FR4T6B5R", 96.66, 1),
    ("https://www.amazon.co.uk/dp/B0DCFPWSWM", 126.99, 1),
    ("https://www.amazon.co.uk/dp/B0FHJZ5J8Z", 194.99, 1),
    ("https://www.amazon.co.uk/dp/B0F47Z1RDM", 118.99, 1),
    ("https://www.amazon.co.uk/dp/B0FS1GFZQW", 96.99, 1),
    ("https://www.amazon.co.uk/dp/B0F9PCNK5B", 91.23, 1),
    ("https://www.amazon.co.uk/dp/B0GLNS6F63", 139.99, 1),
    ("https://www.amazon.co.uk/dp/B0DQ6BWYVY", 349.99, 1),
    ("https://www.amazon.co.uk/dp/B0FXGGMRB2", 179.99, 1),
    ("https://www.amazon.co.uk/dp/B0FSZVLG6C", 78.32, 1),
    ("https://www.amazon.co.uk/dp/B0FPV9TN", 189.99, 1),
    ("https://www.amazon.co.uk/dp/B0FT41RHYN", 199.99, 1),
    ("https://www.amazon.co.uk/dp/B0FZCJLT5S", 159.99, 1),
    ("https://www.amazon.co.uk/dp/B0GKG2Y7MK", 189.99, 1),
    ("https://www.amazon.co.uk/dp/B0GLXZ4M6G", 199.99, 1),
    ("https://www.amazon.co.uk/dp/B0FWK797R3", 119.99, 1),
    ("https://www.amazon.co.uk/dp/B0F3THVTRL", 99.99, 1),
    ("https://www.amazon.co.uk/dp/B0FC2H4ZS4", 199.99, 1),
    ("https://www.amazon.co.uk/dp/B0GKG5DKDZ", 198.99, 1),
    ("https://www.amazon.co.uk/dp/B0FN6WR63D", 76.99, 1),
    ("https://www.amazon.co.uk/dp/B0DZ5PD9G9", 109.99, 1),
    ("https://www.amazon.co.uk/dp/B0DC6HB8V8", 69.99, 1),
]


@pytest.mark.parametrize("url,expected_price,expected_qty", CASES)
def test_amazon_batch_expected_results(url: str, expected_price: float | None, expected_qty: int):
    html = _build_html(expected_price, available=(expected_qty == 1))
    response = _mock_response(html)

    price, quantity, online, _title = AM.scrape_amazon(response, url, 0)

    if expected_price is None:
        assert price == 0.0
    else:
        assert price == expected_price
    assert quantity == expected_qty
    assert online == 1
