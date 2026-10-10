# test_providers_integration.py
#
# Tests d'intégration avec de vraies URLs (réseau requis).
# Lancer avec : pytest test_providers_integration.py -v -m integration
#
# Ces tests valident le comportement réel des scrapers sur des produits connus.
# Les états (stock/OOS) peuvent évoluer — à relancer si un test échoue
# suite à un changement d'état réel du produit.
#
# ─── Stabilité des URLs ─────────────────────────────────────────────────────────
#
#   ⚠️  Les URLs de test peuvent devenir obsolètes sans préavis :
#       - Un produit "out_of_stock" peut revenir en stock (faire échouer le test)
#       - Un produit "in_stock" peut être retiré (online passe à 0)
#       - Un produit AliExpress supprimé renvoie une error_response (not_found)
#   → En cas d'échec inexpliqué, vérifier manuellement l'état du produit avant
#     de modifier le code.
#
# ─── Providers avec authentification ────────────────────────────────────────────
#
#   AliExpress : nécessite un token valide ET une IP whitelistée dans
#   AliExpress Open Platform. Si l'IP locale n'est pas whitelistée,
#   les tests sont automatiquement skippés via la fixture check_token.
#   → Pour exécuter depuis le serveur VPS : lancer pytest directement sur le VPS.
#   → Pour exécuter en local : ajouter l'IP dans AliExpress Open Platform > App > IP Whitelist.
#
# ─── Ajouter un nouveau provider ────────────────────────────────────────────────
#
#   1. Créer une classe TestNomProviderIntegration avec _scrape() appelant scrape_product_info()
#   2. Ajouter les 4 scénarios avec de vraies URLs : in_stock, out_of_stock, discontinued, not_found
#   3. Si le provider nécessite un token ou une IP whitelist, copier le pattern
#      de la fixture check_token de TestAliExpressIntegration (autouse=True + pytest.skip)
#   4. Pour les providers feed (Aosom, TBTrade) : distinguer explicitement
#      "OOS dans le feed" (online=1, qty=0) et "absent du feed" (online=0)
#      car ces deux cas ont des assertions différentes.
#
# ─── Points d'amélioration connus ───────────────────────────────────────────────
#
#   - AliExpress : pas de test "discontinued" (SKU unsaleable rsp_code 604).
#     Le seul produit identifié (1005009841452647) est maintenant supprimé (404).
#     Si un nouveau cas rsp_code 604 est identifié, l'ajouter comme test_discontinued.
#   - Aosom / Amazon : pas de test "discontinued" car ces providers ne distinguent
#     pas discontinued de not_found (même comportement : online=0).

import pytest

from projects.seller_workspace.product.scraping import scrape_product_info

pytestmark = pytest.mark.integration


# ---------------------------------------------------------------------------
# VEVOR
# ---------------------------------------------------------------------------


class TestVevorIntegration:
    def _scrape(self, url):
        return scrape_product_info(url, 1, 0)

    # --- In stock ---
    @pytest.mark.parametrize(
        "url",
        [
            "https://www.vevor.co.uk/trampolines-c_12434/vevor-51-foldable-mini-fitness-trampoline-adults-exercise-rebounder-with-handle-p_010985836122",
        ],
    )
    def test_in_stock(self, url):
        r = self._scrape(url)
        assert r["online"] == 1, f"online attendu=1, obtenu={r['online']}"
        assert r["quantity"] == 1, f"quantity attendu=1, obtenu={r['quantity']}"
        assert r["price"] > 0, f"price attendu>0, obtenu={r['price']}"
        assert r.get("title") and "No title" not in r["title"]

    # --- Out of stock (produit listé, épuisé) ---
    @pytest.mark.parametrize(
        "url",
        [
            "https://www.vevor.co.uk/hand-trucks-c_12275/vevor-4-in-1-hand-truck-1000-lbs-load-capacity-for-4-wheel-mode-convertible-hand-truck-dolly-with-non-slip-handle-wheels-aluminum-alloy-portable-trolley-dolly-for-moving-home-office-warehouse-p_010149505779",
            "https://www.vevor.co.uk/table-saw-c_11019/vevor-precision-miter-gauge-standard-slot-3-4-x-3-8-aluminum-alloy-table-saw-miter-gauge-with-15-angle-stops-adjustable-spring-loaded-plunger-and-removable-disc-for-woodworking-tool-table-saw-p_010899413833",
            "https://www.vevor.co.uk/decorative-fences-c_12231/vevor-7-feet-fence-post-10-pack-t-post-heavy-duty-metal-fence-posts-green-p_010276207616",
            "https://www.vevor.co.uk/jigsaw-puzzle-c_12506/vevor-1500-piece-puzzle-board-with-drawer-cover-portable-wooden-jigsaw-86x63cm-p_010606649485",
            "https://www.vevor.co.uk/dog-grooming-tub-c_10952/vevor-pet-dog-grooming-bath-tub-dog-wash-tub-50-l-stainless-steel-shower-salon-p_010372855269",
            "https://www.vevor.co.uk/plate-heat-exchanger-c_10378/vevor-heat-exchanger-5-x-12-50-plates-brazed-plate-heat-exchanger-copper-316l-stainless-steel-water-to-water-heat-exchanger-for-floor-heating-water-heating-snow-melting-beer-cooling-p_010739676371",
            "https://www.vevor.co.uk/medical-teaching-model-c_11072/vevor-iv-practice-kit-phlebotomy-venipuncture-practice-arm-for-students-nurses-p_010850075631",
            "https://www.vevor.co.uk/spice-racks-c_13725/vevor-spice-rack-organizer-for-cabinet-kitchen-seasoning-organizer-23x16-in-p_010511290343",
        ],
    )
    def test_out_of_stock(self, url):
        r = self._scrape(url)
        assert r["online"] == 1, f"online attendu=1, obtenu={r['online']}"
        assert r["quantity"] == 0, f"quantity attendu=0, obtenu={r['quantity']}"
        assert r["price"] == 0.0, f"price attendu=0, obtenu={r['price']}"

    # --- Discontinued (schema.org/Discontinued → online=0, price=0) ---
    @pytest.mark.parametrize(
        "url",
        [
            "https://www.vevor.co.uk/strut-spring-compressor-c_10324/workshops-1-ton-hydraulic-strut-coil-spring-compressor-car-repair-tool-kit-p_010677024311",
            "https://www.vevor.co.uk/electric-winch-c_11304/vevor-12v-13500lbs-electric-winch-wireless-remote-heavy-duty-steel-cable-4x4-car-p_010141277723",
        ],
    )
    def test_discontinued(self, url):
        r = self._scrape(url)
        assert r["online"] == 0, f"online attendu=0, obtenu={r['online']}"
        assert r["quantity"] == 0, f"quantity attendu=0, obtenu={r['quantity']}"
        assert r["price"] == 0.0, f"price attendu=0, obtenu={r['price']}"

    # --- Page inexistante (URL morte) ---
    @pytest.mark.parametrize(
        "url",
        [
            "https://www.vevor.co.uk/c_99999/vevor-product-not-found-p_XXXXXXXXX",
        ],
    )
    def test_not_found(self, url):
        r = self._scrape(url)
        assert r["online"] == 0, f"online attendu=0, obtenu={r['online']}"
        assert r["quantity"] == 0, f"quantity attendu=0, obtenu={r['quantity']}"
        assert r["price"] == 0.0, f"price attendu=0, obtenu={r['price']}"


# ---------------------------------------------------------------------------
# TBTRADE
# ---------------------------------------------------------------------------


class TestTBTradeIntegration:
    def _scrape(self, url):
        return scrape_product_info(url, 1, 0)

    # --- In stock ---
    @pytest.mark.parametrize(
        "url",
        [
            "https://tbtrade.co.uk/bicycle-folding-floor-stand.html",
            "https://tbtrade.co.uk/komodo-bike-floor-stand-storage-rack.html",
            "https://tbtrade.co.uk/garden-dump-trolley.html",
            "https://tbtrade.co.uk/platform-trolley-300kg.html",
            "https://tbtrade.co.uk/aerobic-weighted-exercise-bar-full-set.html",
            "https://tbtrade.co.uk/large-mailbox-curved.html",
            "https://tbtrade.co.uk/2x-black-glass-speaker-stands.html",
        ],
    )
    def test_in_stock(self, url):
        r = self._scrape(url)
        assert r["online"] == 1, f"online attendu=1, obtenu={r['online']}"
        assert r["quantity"] == 1, f"quantity attendu=1, obtenu={r['quantity']}"
        assert r["price"] > 0, f"price attendu>0, obtenu={r['price']}"

    # --- Out of stock ---
    @pytest.mark.parametrize(
        "url",
        [
            "https://tbtrade.co.uk/bicycle-garden-storage-tent.html",
        ],
    )
    def test_out_of_stock(self, url):
        r = self._scrape(url)
        assert r["quantity"] == 0, f"quantity attendu=0, obtenu={r['quantity']}"
        assert r["price"] == 0.0, f"price attendu=0, obtenu={r['price']}"

    # --- URL absente du feed ---
    @pytest.mark.parametrize(
        "url",
        [
            "https://tbtrade.co.uk/product-that-does-not-exist-anywhere.html",
        ],
    )
    def test_not_found(self, url):
        r = self._scrape(url)
        assert r["online"] == 0, f"online attendu=0, obtenu={r['online']}"
        assert r["quantity"] == 0, f"quantity attendu=0, obtenu={r['quantity']}"
        assert r["price"] == 0.0, f"price attendu=0, obtenu={r['price']}"


# ---------------------------------------------------------------------------
# AOSOM
# ---------------------------------------------------------------------------


class TestAosomIntegration:
    def _scrape(self, url):
        return scrape_product_info(url, 1, 0)

    # --- In stock ---
    @pytest.mark.parametrize(
        "url",
        [
            "https://www.aosom.co.uk/item/homcom-93l-drinks-fridge-115-can-freestanding-beer-fridge-with-glass-door-adjustable-shelves-led-light-for-beer-soda~23G4M92SPVG01.html",
            "https://www.aosom.co.uk/item/pawhut-cat-tree-130-cm-cat-tree-for-indoor-cats-multi-level-plush-cat-climbing-tower-with-5-scratching-posts-2-perches~1HQHOT8Q2L801.html",
            "https://www.aosom.co.uk/item/pawhut-chicken-run-with-roof-walk-in-chicken-coop-for-10-12-chickens-hen-house-duck-pen-outdoor-380x280x195-cm~1EKUPDN70CO00.html",
        ],
    )
    def test_in_stock(self, url):
        r = self._scrape(url)
        assert r["online"] == 1, f"online attendu=1, obtenu={r['online']}"
        assert r["quantity"] == 1, f"quantity attendu=1, obtenu={r['quantity']}"
        assert r["price"] > 0, f"price attendu>0, obtenu={r['price']}"

    # --- Out of stock (dans le feed, épuisé) ---
    @pytest.mark.parametrize(
        "url",
        [
            "https://www.aosom.co.uk/item/homcom-set-of-2-cd-media-display-shelf-unit-tower-rack-w-adjustable-shelves-black~833-872BK.html",
        ],
    )
    def test_out_of_stock(self, url):
        r = self._scrape(url)
        assert r["online"] == 1, f"online attendu=1, obtenu={r['online']}"
        assert r["quantity"] == 0, f"quantity attendu=0, obtenu={r['quantity']}"
        assert r["price"] == 0.0, f"price attendu=0, obtenu={r['price']}"

    # --- Hors feed (retiré du catalogue Aosom) ---
    @pytest.mark.parametrize(
        "url",
        [
            "https://www.aosom.co.uk/item/homcom-20l-day-dehumidifier-with-continuous-drainage-2-5l-water-tank-24h-timer-on-off-digital-humidity-display-air~1Q3PRMEV9O800.html",
        ],
    )
    def test_not_in_feed(self, url):
        r = self._scrape(url)
        assert r["online"] == 0, f"online attendu=0, obtenu={r['online']}"
        assert r["quantity"] == 0, f"quantity attendu=0, obtenu={r['quantity']}"


# ---------------------------------------------------------------------------
# AMAZON
# ---------------------------------------------------------------------------


class TestAmazonIntegration:
    def _scrape(self, url):
        return scrape_product_info(url, 1, 0)

    # --- In stock ---
    @pytest.mark.parametrize(
        "url",
        [
            "https://www.amazon.co.uk/dp/B0F9PCNK5B",
            "https://www.amazon.co.uk/dp/B0GLNS6F63",
            "https://www.amazon.co.uk/dp/B0FXGGMRB2",
            "https://www.amazon.co.uk/dp/B0FSZVLG6C",
            "https://www.amazon.co.uk/dp/B0FT41RHYN",
            "https://www.amazon.co.uk/dp/B0GKG2Y7MK",
            "https://www.amazon.co.uk/dp/B0GLXZ4M6G",
        ],
    )
    def test_in_stock(self, url):
        r = self._scrape(url)
        assert r["online"] == 1, f"online attendu=1, obtenu={r['online']}"
        assert r["quantity"] == 1, f"quantity attendu=1, obtenu={r['quantity']}"
        assert r["price"] > 0, f"price attendu>0, obtenu={r['price']}"
        assert r["title"] not in ("AMAZON_CAPTCHA", "AMAZON_TITLE_NOT_FOUND", "AMAZON_HTTP_ERROR")

    # --- Out of stock ---
    @pytest.mark.parametrize(
        "url",
        [
            "https://www.amazon.co.uk/dp/B0FZCJLT5S",
        ],
    )
    def test_out_of_stock(self, url):
        r = self._scrape(url)
        assert r["online"] == 1, f"online attendu=1, obtenu={r['online']}"
        assert r["quantity"] == 0, f"quantity attendu=0, obtenu={r['quantity']}"
        assert r["price"] == 0.0, f"price attendu=0, obtenu={r['price']}"

    # --- ASIN invalide / page inexistante ---
    @pytest.mark.parametrize(
        "url",
        [
            "https://www.amazon.co.uk/dp/B000000ZZZZ",
        ],
    )
    def test_not_found(self, url):
        r = self._scrape(url)
        assert r["online"] == 0, f"online attendu=0, obtenu={r['online']}"
        assert r["quantity"] == 0, f"quantity attendu=0, obtenu={r['quantity']}"
        assert r["price"] == 0.0, f"price attendu=0, obtenu={r['price']}"


# ---------------------------------------------------------------------------
# ALIEXPRESS — nécessite token API valide
# ---------------------------------------------------------------------------


class TestAliExpressIntegration:
    """
    Tests AliExpress via API (token requis).
    Skippés si le token n'est pas disponible.
    """

    @pytest.fixture(autouse=True)
    def check_token(self):
        from projects.seller_workspace.providers import aliexpress as AE

        try:
            token, _ = AE.load_tokens()
            if not token:
                pytest.skip("Token AliExpress non disponible")
            # Vérifie que l'IP est whitelistée (l'API ne fonctionne que depuis le serveur)
            test = AE.getProductAE(token, 1005010327946224, "GBP", "UK", "en")
            if test and isinstance(test, dict):
                err = test.get("error_response", {})
                if err.get("code") == "AppWhiteIpLimit":
                    pytest.skip("IP non whitelistée — à exécuter depuis le serveur VPS")
        except Exception:
            pytest.skip("Token AliExpress non disponible")

    @pytest.mark.parametrize(
        "url",
        [
            "https://w3line.pro:2590/productId/1005008728295569/skuId/12000046421018468/currency/GBP/shipTo/UK",
            "https://w3line.pro:2590/productId/1005010327946224/skuId/12000051975469938/currency/GBP/shipTo/UK",
            "https://w3line.pro:2590/productId/1005009974181995/skuId/12000050733309206/currency/GBP/shipTo/UK",
        ],
    )
    def test_in_stock(self, url):
        from projects.seller_workspace.product.scraping import scrape_product_info

        r = scrape_product_info(url, 1, 0)
        assert r["online"] == 1
        assert r["quantity"] == 1
        assert r["price"] > 0

    # --- SKU en stock=0, produit actif → out_of_stock ---
    @pytest.mark.parametrize(
        "url",
        [
            "https://w3line.pro:2590/productId/1005009655568360/skuId/12000049783353226/currency/GBP/shipTo/UK",
        ],
    )
    def test_out_of_stock(self, url):
        from projects.seller_workspace.product.scraping import scrape_product_info

        r = scrape_product_info(url, 1, 0)
        assert r["online"] == 1
        assert r["quantity"] == 0
        assert r["price"] == 0.0

    # --- Produit supprimé sur AliExpress (404 → error_response API → online=0) ---
    @pytest.mark.parametrize(
        "url",
        [
            "https://w3line.pro:2590/productId/1005009841452647/skuId/12000050333741627/currency/GBP/shipTo/UK",
        ],
    )
    def test_not_found(self, url):
        from projects.seller_workspace.product.scraping import scrape_product_info

        r = scrape_product_info(url, 1, 0)
        assert r["online"] == 0
        assert r["quantity"] == 0
        assert r["price"] == 0.0
