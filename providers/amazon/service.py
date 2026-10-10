# =============================================================================
# amazon.py — Scraper de fiches produits Amazon
# =============================================================================
#
# ARCHITECTURE GÉNÉRALE
# ---------------------
# Ce module scrape les pages produits Amazon en HTML uniquement.
# Aucune API Amazon (PA-API, SP-API) n'est utilisée : elles nécessitent
# des credentials spécifiques (compte Associates actif, vendeur Amazon)
# incompatibles avec un usage achat-revente sans compte affilié UK.
#
# Flux d'exécution principal :
#   scrape_amazon(response, url)
#     └── _scrape_amazon_html(response, url)
#           ├── _is_captcha_page(html)              → détection blocage
#           ├── _is_seen_as_uk(html)                → détection géolocalisation
#           ├── _extract_title_html(soup)            → titre produit
#           ├── _extract_price_html(soup, html, url) → prix en devise locale
#           └── _extract_quantity_html(soup, html)   → stock (0 ou 1)
#
# ANTI-BLOCAGE
# ------------
# Amazon détecte et bloque les scrapers répétitifs via plusieurs mécanismes :
#   - Analyse du User-Agent (signature de bot connue)
#   - Détection de patterns de requêtes (fréquence, headers manquants)
#   - CAPTCHA interposé sur les IPs suspectes
#
# Contre-mesures appliquées :
#   1. Rotation aléatoire de 8 User-Agents récents Chrome/Firefox/Safari
#   2. Headers HTTP complets imitant un navigateur réel (Sec-Fetch-*, Accept, etc.)
#   3. Retry automatique x3 avec pause aléatoire 30-90s en cas de CAPTCHA détecté
#      (mots-clés : "captcha", "robot check", "automated access")
#   4. Délais aléatoires 2-5s entre requêtes en mode batch (batch_scrape)
#
# PRIX GBP (amazon.co.uk)
# -----------------------
# Objectif : obtenir le prix public GBP réel, pas le RRP (prix conseillé).
#
# Stratégie d'extraction par ordre de priorité décroissante :
#   1. Input caché "customerVisiblePrice" dans le formulaire buy-box
#      → prix exact que le client paierait, avec code devise vérifié (GBP)
#   2. Sélecteurs CSS ".priceToPay" (prix à payer affiché en page)
#      → prix promotionnel si applicable, ignorant le RRP barré
#   3. Sélecteurs CSS standards (#priceblock_ourprice, .a-price, etc.)
#      → filtrés par devise : seuls les prix contenant "£" ou "GBP" sont retenus
#   4. Balise Open Graph (meta property="product:price:amount")
#   5. JSON-LD structured data (script type="application/ld+json")
#   6. Regex sur le HTML brut cherchant le pattern £XX.XX
#
# Le cookie "i18n-prefs=GBP" est envoyé à chaque requête pour demander
# à Amazon d'afficher les prix en livres sterling.
# Des cookies de localisation UK (lc-acbuk, countryCode=GB, delivery-preference
# avec code postal EC1A1BB) sont également envoyés pour simuler un utilisateur
# basé à Londres et obtenir les prix de livraison UK corrects.
#
# STOCK UK — GÉOLOCALISATION
# --------------------------
# Problème : le serveur scrape depuis la Thaïlande (IP non-UK). Amazon peut
# afficher "currently unavailable" pour signifier "pas livrable à cette adresse"
# plutôt que "hors stock réel". Sans correction, tous ces produits seraient
# marqués quantity=0 à tort.
#
# Solution : détection de la géolocalisation vue par Amazon via _is_seen_as_uk().
# La fonction analyse la page à la recherche de signaux positifs (UK) et
# négatifs (hors UK), puis adapte l'interprétation du stock en conséquence.
#
# STOCK UK — STRATÉGIE D'EXTRACTION (4 niveaux de priorité)
# ----------------------------------------------------------
# Niveau 0 — Sélecteurs DOM ciblés (priorité maximale, les plus fiables)
#   Analyse du buybox réel, sans ambiguïté avec les autres éléments de la page.
#   - #add-to-cart-button présent ET #availability = "in stock" → IN STOCK
#   - #availability contient "cannot be dispatched/delivered"   → OUT (géo-restriction)
#   - #availability contient "in stock"                         → IN STOCK
#   - #availability contient "currently unavailable"/"out of stock" → OUT
#   Pourquoi DOM en priorité : "add to basket" apparaît 3-8x dans le HTML
#   (raccourcis clavier navigation, popups) même quand le produit est hors stock.
#   Seul #add-to-cart-button indique le bouton réel du buybox.
#
# Niveau 1 — Signaux structurés JSON
#   Patterns recherchés sous plusieurs encodages (JSON brut, escaped, HTML-encoded).
#   OUT : schema.org/outofstock, canaddtocart:false
#   IN  : schema.org/instock,    canaddtocart:true
#   NOTE : id="outofstock" EXCLU — présent dans TOUTES les pages Amazon
#   (widget "avertissez-moi" caché), même quand le produit est en stock.
#
# Niveau 2 — Signaux positifs textuels UK (fiables quelle que soit la géoloc)
#   "fulfilled by amazon", "dispatches from amazon", "left in stock"
#   (on exclut "add to basket" seul : trop ambigu, présent dans la nav)
#
# Niveau 3 — Signaux négatifs textuels avec filtre géolocalisation
#   Stricts : "out of stock", "temporarily out of stock"
#   Géo-sensibles : "currently unavailable" → ignoré si seen_as_uk=False
#
# =============================================================================

import os
import random
import time

from projects.seller_workspace.providers.amazon.marketplace import (
    _is_captcha_page,
    _is_not_found_page,
    _is_seen_as_uk,
    _marketplace_suffix,
    isProductAmazon,
)
from projects.seller_workspace.providers.amazon.parser import (
    _extract_price_html,
    _extract_quantity_html,
    _extract_title_html,
)


def _load_dotenv():
    """Charge les variables du fichier .env sans écraser les vars déjà définies."""
    env_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "infra", ".env")
    if not os.path.exists(env_path):
        return
    with open(env_path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            key = key.strip()
            if key and key not in os.environ:
                os.environ[key] = value.strip()


from bs4 import BeautifulSoup

_load_dotenv()
from projects.seller_workspace.providers.amazon import client as http

AMAZON_HTML_TIMEOUT_S = http.AMAZON_HTML_TIMEOUT_S
AMAZON_MIN_REQUEST_GAP_S = http.AMAZON_MIN_REQUEST_GAP_S
AMAZON_CAPTCHA_BASE_BACKOFF_S = http.AMAZON_CAPTCHA_BASE_BACKOFF_S
AMAZON_CAPTCHA_MAX_BACKOFF_S = http.AMAZON_CAPTCHA_MAX_BACKOFF_S
AMAZON_STRICT_UK_CONTEXT = http.AMAZON_STRICT_UK_CONTEXT
UK_POSTCODE = http.UK_POSTCODE
USER_AGENTS = http.USER_AGENTS
_SimpleResponse = http.SimpleResponse

fetch_amazon_html_response = http.fetch_amazon_html_response
_create_http_session = http.create_http_session
_resolved_uk_proxy_url = http.resolved_uk_proxy_url
_create_http_session_uk_proxy = http.create_http_session_uk_proxy
_get_http_session = http.get_http_session
_enforce_request_gap = http.enforce_request_gap
_captcha_backoff = http.captcha_backoff
_warmup_amazon_home = http.warmup_amazon_home
_force_uk_delivery_context = http.force_uk_delivery_context
_is_uk_delivery_context = http.is_uk_delivery_context
_uk_context_error_response = http.uk_context_error_response
fetch_with_retry = http.fetch_with_retry


# ---------------------------------------------------------------------------
# Main scrape function
# ---------------------------------------------------------------------------


def _scrape_amazon_html(response, url: str):
    """
    Orchestre l'extraction prix/stock/titre depuis une réponse HTTP Amazon.

    Retourne (price, quantity, online, title) :
      - AMAZON_HTTP_ERROR  si status HTTP hors 2xx
      - AMAZON_CAPTCHA     si page CAPTCHA détectée
      - Sinon : extraction normale avec géolocalisation UK adaptée
    """
    status = getattr(response, "status_code", 0) or 0
    html = getattr(response, "text", "") or ""
    if _is_not_found_page(html):
        return 0.0, 0, 0, "AMAZON_NOT_FOUND"
    if status < 200 or status >= 300:
        return 0.0, 0, 0, "AMAZON_HTTP_ERROR"

    if "amazon_uk_context_required" in html.lower():
        return 0.0, 0, 0, "AMAZON_UK_CONTEXT_REQUIRED"

    if _is_captcha_page(html):
        return 0.0, 0, 0, "AMAZON_CAPTCHA"

    soup = BeautifulSoup(html, "html.parser")

    # Géolocalisation : uniquement pertinent pour amazon.co.uk.
    # Les autres marketplaces (amazon.fr, amazon.de...) sont servis depuis l'UE.
    seen_as_uk = _is_seen_as_uk(html) if _marketplace_suffix(url) == "co.uk" else True

    title = _extract_title_html(soup)
    price = _extract_price_html(soup, html, url)
    quantity = _extract_quantity_html(soup, html, seen_as_uk=seen_as_uk)
    online = 1

    # Règle métier : produit hors stock → prix = 0
    # (évite de retourner des prix de carrousels/produits similaires
    # qui restent dans le HTML même sans buy-box actif)
    if quantity == 0:
        price = 0.0

    return price, quantity, online, title


def scrape_amazon(response, url: str, unavailableDays=0):
    """
    Point d'entrée principal du module.

    Args:
        response:        requests.Response pré-fetché, ou None pour auto-fetch.
                         Si None, fetch_with_retry() est appelé automatiquement.
        url:             URL produit Amazon (tous marketplaces supportés)
        unavailableDays: inutilisé par Amazon; conserve la signature provider commune

    Returns:
        tuple (price: float, quantity: int, online: int, title: str)
    """
    if not isProductAmazon(url):
        return 0.0, 0, 0, "AMAZON_INVALID_URL"

    if response is None:
        try:
            response = fetch_with_retry(url)
        except Exception:
            return 0.0, 0, 0, "AMAZON_HTTP_ERROR"

    return _scrape_amazon_html(response, url)


# ---------------------------------------------------------------------------
# Batch helper
# ---------------------------------------------------------------------------


def batch_scrape(urls: list, delay_min: float = 2.0, delay_max: float = 5.0) -> list:
    """
    Scrape une liste d'URLs Amazon avec délais aléatoires entre chaque requête.

    Les délais (2-5s par défaut) limitent le risque de blocage IP pour des
    volumes de 100-500 URLs/jour sans proxy. Au-delà de 500/jour, envisager
    des proxies résidentiels UK.

    Returns:
        list de dicts : {url, price, quantity, online, title, seen_as_uk, scraped_at}
        seen_as_uk est exposé pour debugging (détection géoloc par URL).
    """
    import datetime

    results = []
    for i, url in enumerate(urls):
        response = fetch_with_retry(url)
        price, qty, online, title = scrape_amazon(response, url)
        html = getattr(response, "text", "") or ""
        seen_as_uk = _is_seen_as_uk(html) if _marketplace_suffix(url) == "co.uk" else True
        results.append(
            {
                "url": url,
                "price": price,
                "quantity": qty,
                "online": online,
                "title": title,
                "seen_as_uk": seen_as_uk,
                "scraped_at": datetime.datetime.utcnow().isoformat(),
            }
        )
        if i < len(urls) - 1:
            time.sleep(random.uniform(delay_min, delay_max))
    return results
