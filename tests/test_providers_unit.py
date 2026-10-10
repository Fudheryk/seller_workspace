# test_providers_unit.py
#
# Tests unitaires pour tous les providers de product_scraping.py.
# Lancer avec : pytest test_providers_unit.py -v
#
# Ces tests sont 100% hors-réseau : toutes les réponses HTTP et feeds sont mockés.
#
# ─── Sémantique des 4 scénarios ────────────────────────────────────────────────
#
#   in_stock      → price > 0,  quantity == 1, online == 1
#   out_of_stock  → quantity == 0, online == 1   ← produit LISTÉ mais épuisé
#   discontinued  → online == 0, price == 0, quantity == 0  ← retiré du catalogue
#   not_found     → online == 0, price == 0, quantity == 0  ← URL/ID inexistant
#
#   ⚠️  PIÈGE : out_of_stock ≠ not_found / discontinued.
#       Un produit OOS est toujours en ligne (online=1) — il peut revenir en stock.
#       Un produit discontinued ou not_found sort du catalogue (online=0).
#
# ─── Normalisation quantity ─────────────────────────────────────────────────────
#
#   quantity est toujours 0 ou 1 (jamais la quantité réelle) pour tous les providers.
#
# ─── Deux stratégies de mock selon le type de provider ─────────────────────────
#
#   1. Providers HTML (Vevor, Amazon) :
#      → Mocker la réponse HTTP avec _mock_response(html, status_code)
#      → Appeler directement scrape_vevor(response, url, 0) / scrape_amazon(...)
#      → Tester différents HTML pour chaque scénario
#
#   2. Providers Feed (Aosom, TBTrade) :
#      → Mocker le chargement du feed avec @patch("module.load_feed", return_value=DICT)
#      → Le DICT mocké simule plusieurs produits (in_stock, oos, disabled, absent)
#      → L'URL testée détermine quel produit est sélectionné dans le dict
#      → La réponse HTTP (response=None) est ignorée par ces providers
#
#   3. Providers API (AliExpress) :
#      → Mocker le payload API brut (dict Python) sans réseau
#      → Appeler directement getProductAEInfo(payload, sku_id)
#
# ─── Ajouter un nouveau provider ────────────────────────────────────────────────
#
#   1. Créer les constantes de données mockées (HTML, feed dict, ou payload API)
#   2. Créer une classe TestNomProvider avec _scrape() appelant la fonction du module
#   3. Implémenter les 4 méthodes de test (in_stock, out_of_stock, discontinued, not_found)
#   4. Enregistrer le provider dans PROVIDERS dans product_scraping.py
#   5. Ajouter les tests d'intégration dans test_providers_integration.py

from unittest.mock import MagicMock, patch

import pytest


@pytest.fixture(autouse=True)
def confirmed_feed_sources(monkeypatch):
    monkeypatch.setattr("projects.seller_workspace.providers.aosom.service.aosom_feed_source", lambda: "http")
    monkeypatch.setattr("projects.seller_workspace.providers.tbtrade.service.tbtrade_feed_source", lambda: "http")

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _mock_response(html: str, status_code: int = 200):
    r = MagicMock()
    r.status_code = status_code
    r.text = html
    r.content = html.encode("utf-8")
    return r


# ---------------------------------------------------------------------------
# VEVOR
# ---------------------------------------------------------------------------

VEVOR_URL = "https://www.vevor.co.uk/c_11502/vevor-product-p_123456"

VEVOR_IN_STOCK_HTML = """
<html><head><title>VEVOR Hydraulic Puller | VEVOR UK</title></head><body>
<script type="application/ld+json">
{"@type":"Product","offers":{"price":56.99,"availability":"https://schema.org/InStock"}}
</script>
<script>var cfg = {"stock": 5};</script>
<h1>VEVOR Hydraulic Puller</h1>
</body></html>
"""

VEVOR_OUT_OF_STOCK_HTML = """
<html><head><title>VEVOR Hydraulic Puller | VEVOR UK</title></head><body>
<script type="application/ld+json">
{"@type":"Product","offers":{"price":56.99,"availability":"https://schema.org/OutOfStock"}}
</script>
<script>var cfg = {"stock": 0};</script>
<h1>VEVOR Hydraulic Puller</h1>
</body></html>
"""

VEVOR_DISCONTINUED_HTML = """
<html><head><title>VEVOR Old Product | VEVOR UK</title></head><body>
<script type="application/ld+json">
{"@type":"Product","offers":{"availability":"https://schema.org/Discontinued"}}
</script>
<script>var cfg = {"stock": 0};</script>
<h1>VEVOR Old Product</h1>
</body></html>
"""

VEVOR_NO_TITLE_H1_HTML = """
<html><head></head><body>
<script type="application/ld+json">
{"@type":"Product","offers":{"price":29.99,"availability":"https://schema.org/InStock"}}
</script>
<script>var cfg = {"stock": 3};</script>
<h1>Titre depuis H1 uniquement</h1>
</body></html>
"""

VEVOR_JSONLD_OFFER_LIST_HTML = """
<html><head></head><body>
<script type="application/ld+json">
{
  "@context": "https://schema.org",
  "@type": "Product",
  "name": "VEVOR Current JSON-LD Product",
  "offers": [
    {
      "@type": "Offer",
      "price": "74.90",
      "availability": "http://schema.org/InStock"
    }
  ]
}
</script>
</body></html>
"""

VEVOR_ESCAPED_SCRIPT_HTML = r"""
<html><head></head><body>
<script>
window.__DATA__ = {\"title\":\"Escaped VEVOR Product\",\"shopPrice\":\"28.90\",\"availability\":\"https:\/\/schema.org\/OutOfStock\",\"stock\":0};
</script>
</body></html>
"""


class TestVevor:
    def _scrape(self, html, status=200):
        from projects.seller_workspace.providers.vevor import scrape_vevor

        return scrape_vevor(_mock_response(html, status), VEVOR_URL, 0)

    def test_in_stock(self):
        price, qty, online, title = self._scrape(VEVOR_IN_STOCK_HTML)
        assert online == 1
        assert qty == 1
        assert price == 56.99
        assert "No title" not in title

    def test_out_of_stock(self):
        price, qty, online, title = self._scrape(VEVOR_OUT_OF_STOCK_HTML)
        assert online == 1
        assert qty == 0
        assert price == 0.0
        assert "No title" not in title

    def test_discontinued(self):
        price, qty, online, title = self._scrape(VEVOR_DISCONTINUED_HTML)
        assert online == 0
        assert qty == 0
        assert price == 0.0

    def test_not_found(self):
        price, qty, online, title = self._scrape("<html></html>", status=404)
        assert online == 0
        assert qty == 0
        assert price == 0.0

    def test_title_fallback_h1_when_no_title_tag(self):
        price, qty, online, title = self._scrape(VEVOR_NO_TITLE_H1_HTML)
        assert title == "Titre depuis H1 uniquement"
        assert online == 1

    def test_current_jsonld_offer_list_without_stock_field(self):
        price, qty, online, title = self._scrape(VEVOR_JSONLD_OFFER_LIST_HTML)
        assert online == 1
        assert qty == 1
        assert price == 74.90
        assert title == "VEVOR Current JSON-LD Product"

    def test_escaped_script_fallbacks(self):
        price, qty, online, title = self._scrape(VEVOR_ESCAPED_SCRIPT_HTML)
        assert online == 1
        assert qty == 0
        assert price == 0.0
        assert title == "Escaped VEVOR Product"


# ---------------------------------------------------------------------------
# ALIEXPRESS (API)
# ---------------------------------------------------------------------------

AE_SKU_ID = 12000051975469938


def _ae_payload(sku_id: int, title: str, price: str, stock: str):
    return {
        "aliexpress_ds_product_get_response": {
            "result": {
                "ae_item_base_info_dto": {"subject": title},
                "ae_item_sku_info_dtos": {
                    "ae_item_sku_info_d_t_o": [
                        {
                            "sku_id": str(sku_id),
                            "offer_sale_price": price,
                            "sku_available_stock": stock,
                        }
                    ]
                },
            }
        }
    }


class TestAliExpress:
    def _extract(self, payload):
        from projects.seller_workspace.providers import aliexpress as AE

        return AE.getProductAEInfo(payload, AE_SKU_ID)

    def test_in_stock(self):
        payload = _ae_payload(AE_SKU_ID, "Produit AE en stock", "12.34", "1")
        price, qty, online, title = self._extract(payload)
        assert online == 1
        assert qty == 1
        assert price == 12.34
        assert title == "Produit AE en stock"

    def test_out_of_stock(self):
        payload = _ae_payload(AE_SKU_ID, "Produit AE epuise", "12.34", "0")
        price, qty, online, title = self._extract(payload)
        assert online == 1
        assert qty == 0
        assert price == 0.0

    def test_sku_not_found(self):
        """SKU absent de la liste → online=0."""
        payload = _ae_payload(99999999, "Autre produit", "10.00", "5")
        price, qty, online, title = self._extract(payload)
        assert online == 0
        assert qty == 0
        assert price == 0.0

    def test_api_error(self):
        """Payload None → valeurs par defaut."""
        from projects.seller_workspace.providers import aliexpress as AE

        price, qty, online, title = AE.getProductAEInfo(None, AE_SKU_ID)
        assert online == 0
        assert qty == 0
        assert price == 0.0


# ---------------------------------------------------------------------------
# AOSOM (feed TXT)
# ---------------------------------------------------------------------------

AOSOM_URL_IN_STOCK = "https://www.aosom.co.uk/item/outsunny-product~SKU001.html"
AOSOM_URL_OOS = "https://www.aosom.co.uk/item/outsunny-oos-product~SKU002.html"
AOSOM_URL_MISSING = "https://www.aosom.co.uk/item/outsunny-gone-product~SKU999.html"

AOSOM_FEED_MOCK = {
    "SKU001": {"WholeSale Price": "89.99 GBP", "Stock": "In Stock", "Sin": "SKU001"},
    "SKU002": {"WholeSale Price": "45.00 GBP", "Stock": "Out of Stock", "Sin": "SKU002"},
}


class TestAosom:
    @patch("projects.seller_workspace.providers.aosom.service.load_aosom_feed", return_value=AOSOM_FEED_MOCK)
    def test_in_stock(self, _):
        from projects.seller_workspace.providers import aosom as AO

        price, qty, online, title = AO.scrape_aosom(None, AOSOM_URL_IN_STOCK, 0)
        assert online == 1
        assert qty == 1
        assert price == 89.99

    @patch("projects.seller_workspace.providers.aosom.service.load_aosom_feed", return_value=AOSOM_FEED_MOCK)
    def test_out_of_stock(self, _):
        from projects.seller_workspace.providers import aosom as AO

        price, qty, online, title = AO.scrape_aosom(None, AOSOM_URL_OOS, 0)
        assert online == 1
        assert qty == 0
        assert price == 0.0

    @patch("projects.seller_workspace.providers.aosom.service.load_aosom_feed", return_value=AOSOM_FEED_MOCK)
    def test_not_found(self, _):
        """SKU absent du feed → état non confirmé, données à préserver."""
        from projects.seller_workspace.providers import aosom as AO

        price, qty, online, title = AO.scrape_aosom(None, AOSOM_URL_MISSING, 0)
        assert online == 1
        assert qty == 0
        assert price == 0.0
        assert title == "AOSOM_FEED_PRODUCT_NOT_FOUND"


# ---------------------------------------------------------------------------
# TBTRADE (feed CSV)
# ---------------------------------------------------------------------------

TBTRADE_URL_IN_STOCK = "https://tbtrade.co.uk/komodo-neoprene-case-size-f.html"
TBTRADE_URL_OOS = "https://tbtrade.co.uk/some-out-of-stock-product.html"
TBTRADE_URL_DISABLED = "https://tbtrade.co.uk/disabled-product.html"
TBTRADE_URL_MISSING = "https://tbtrade.co.uk/product-not-in-feed.html"

TBTRADE_FEED_MOCK = {
    "https://tbtrade.co.uk/komodo-neoprene-case-size-f.html": {
        "price": "3.120000 GBP",
        "stock_level": "10",
        "status": "enabled",
        "stock_availaiblity": "In Stock",
        "title": "Komodo Neoprene Case",
        "sku": "KSKNF",
    },
    "https://tbtrade.co.uk/some-out-of-stock-product.html": {
        "price": "15.00 GBP",
        "stock_level": "0",
        "status": "enabled",
        "stock_availaiblity": "Out of Stock",
        "title": "Out of Stock Product",
        "sku": "OOS001",
    },
    "https://tbtrade.co.uk/disabled-product.html": {
        "price": "9.99 GBP",
        "stock_level": "5",
        "status": "disabled",
        "stock_availaiblity": "In Stock",
        "title": "Disabled Product",
        "sku": "DIS001",
    },
}


class TestTBTrade:
    @patch("projects.seller_workspace.providers.tbtrade.service.load_tbtrade_feed", return_value=TBTRADE_FEED_MOCK)
    def test_in_stock(self, _):
        from projects.seller_workspace.providers import tbtrade as TB

        price, qty, online, title = TB.scrape_tbtrade(None, TBTRADE_URL_IN_STOCK, 0)
        assert online == 1
        assert qty == 1
        assert price == 3.12
        assert title == "Komodo Neoprene Case"

    @patch("projects.seller_workspace.providers.tbtrade.service.load_tbtrade_feed", return_value=TBTRADE_FEED_MOCK)
    def test_out_of_stock(self, _):
        from projects.seller_workspace.providers import tbtrade as TB

        price, qty, online, title = TB.scrape_tbtrade(None, TBTRADE_URL_OOS, 0)
        assert qty == 0
        assert price == 0.0

    @patch("projects.seller_workspace.providers.tbtrade.service.load_tbtrade_feed", return_value=TBTRADE_FEED_MOCK)
    def test_disabled(self, _):
        """Produit desactive → online=0, qty=0, price=0."""
        from projects.seller_workspace.providers import tbtrade as TB

        price, qty, online, title = TB.scrape_tbtrade(None, TBTRADE_URL_DISABLED, 0)
        assert online == 0
        assert qty == 0
        assert price == 0.0

    @patch("projects.seller_workspace.providers.tbtrade.service.load_tbtrade_feed", return_value=TBTRADE_FEED_MOCK)
    def test_not_found(self, _):
        """URL absente du feed → état non confirmé, données à préserver."""
        from projects.seller_workspace.providers import tbtrade as TB

        price, qty, online, title = TB.scrape_tbtrade(None, TBTRADE_URL_MISSING, 0)
        assert online == 1
        assert qty == 0
        assert price == 0.0
        assert title == "TBTRADE_FEED_PRODUCT_NOT_FOUND"


# ---------------------------------------------------------------------------
# AMAZON
# ---------------------------------------------------------------------------

AMAZON_URL = "https://www.amazon.co.uk/dp/B01N5M0HTL"

AMAZON_IN_STOCK_HTML = """
<html><body>
  <span id="productTitle">Revlon Hair Dryer</span>
  <span id="corePriceDisplay_desktop_feature_div">
    <span class="a-price"><span class="a-offscreen">£39.99</span></span>
  </span>
  <button id="add-to-cart-button">Add to Basket</button>
  <span id="availability">In stock</span>
</body></html>
"""

AMAZON_OUT_OF_STOCK_HTML = """
<html><body>
  <span id="productTitle">Produit epuise Amazon</span>
  <span id="availability">Currently unavailable.</span>
</body></html>
"""


class TestAmazon:
    def _scrape(self, html, status=200):
        from projects.seller_workspace.providers import amazon as AM

        r = MagicMock()
        r.status_code = status
        r.text = html
        return AM.scrape_amazon(r, AMAZON_URL, 0)

    def test_in_stock(self):
        price, qty, online, title = self._scrape(AMAZON_IN_STOCK_HTML)
        assert online == 1
        assert qty == 1
        assert price == 39.99
        assert title == "Revlon Hair Dryer"

    def test_out_of_stock(self):
        price, qty, online, title = self._scrape(AMAZON_OUT_OF_STOCK_HTML)
        assert online == 1
        assert qty == 0
        assert price == 0.0

    def test_not_found(self):
        """HTTP 404 → online=0."""
        price, qty, online, title = self._scrape("", status=404)
        assert online == 0
        assert qty == 0
        assert price == 0.0

    def test_captcha(self):
        html = """<html><body>
          <h4>Enter the characters you see below</h4>
          <p>Sorry, we just need to make sure you're not a robot.</p>
        </body></html>"""
        price, qty, online, title = self._scrape(html)
        assert price == 0.0
        assert qty == 0
