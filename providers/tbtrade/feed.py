import csv
import os
from urllib.parse import urlparse, urlunparse

import requests

from projects.seller_workspace.core.logging import LogLevel, console
from projects.seller_workspace.core.paths import TBTRADE_FEED_CACHE_PATH

TBTRADE_FEED_CACHE = str(TBTRADE_FEED_CACHE_PATH)
TBTRADE_FEED_URL = "https://tbtrade.co.uk/feeds/product.csv"
FEED_ENCODING = "utf-8"
FEED_DELIMITER = ","

_tbtrade_products_by_url = {}
_last_load_source = "none"
HTTP_HEADERS = {"User-Agent": "Mozilla/5.0 Chrome/140.0 SupplierMonitor/1.0"}


def _normalize_url(url: str) -> str:
    """Normalise une URL TBTrade pour matcher la colonne `link` du CSV."""
    url = (url or "").strip()
    if not url:
        return ""

    parsed = urlparse(url)
    scheme = "https"
    netloc = parsed.netloc.lower()
    path = (parsed.path or "").rstrip("/")
    return urlunparse((scheme, netloc, path, "", "", ""))


def _parse_feed(text: str) -> dict:
    reader = csv.DictReader(str(text or "").lstrip("\ufeff").splitlines(), delimiter=FEED_DELIMITER)
    if not reader.fieldnames or "link" not in reader.fieldnames:
        raise ValueError("TBTrade feed has no link column")
    products = {}
    for row in reader:
        link = _normalize_url(row.get("link") or "")
        if link:
            products[link] = row
    if not products:
        raise ValueError("TBTrade feed contains no products")
    return products


def _persist_feed(text: str) -> None:
    os.makedirs(os.path.dirname(TBTRADE_FEED_CACHE), exist_ok=True)
    temporary = f"{TBTRADE_FEED_CACHE}.tmp"
    with open(temporary, "w", encoding=FEED_ENCODING, newline="") as stream:
        stream.write(text)
    os.replace(temporary, TBTRADE_FEED_CACHE)


def load_tbtrade_feed():
    """Download the current feed; use disk only when HTTP is unavailable."""
    global _last_load_source
    if _tbtrade_products_by_url:
        return _tbtrade_products_by_url

    try:
        console(LogLevel.INFO, "Téléchargement du flux TBTrade")
        response = requests.get(TBTRADE_FEED_URL, timeout=30, headers=HTTP_HEADERS)
        response.raise_for_status()
        products = _parse_feed(response.text)
        _persist_feed(response.text)
        _tbtrade_products_by_url.update(products)
        _last_load_source = "http"
        console(LogLevel.INFO, f"{len(products)} produits TBTrade chargés depuis HTTP")
    except Exception as error:
        console(LogLevel.WARN, f"Flux TBTrade HTTP indisponible, tentative du dernier fichier valide : {error}")
        try:
            with open(TBTRADE_FEED_CACHE, "r", encoding=FEED_ENCODING) as stream:
                products = _parse_feed(stream.read())
            _tbtrade_products_by_url.update(products)
            _last_load_source = "fallback"
            console(LogLevel.WARN, f"Fallback TBTrade utilisé ({len(products)} produits)")
        except Exception as fallback_error:
            _last_load_source = "none"
            console(LogLevel.ERROR, f"Aucun flux TBTrade valide disponible : {fallback_error}")

    return _tbtrade_products_by_url


def tbtrade_feed_source() -> str:
    return _last_load_source


def getProductTBTradeInfoFromUrl(url: str):
    """Retourne la ligne brute du CSV correspondant a l'URL normalisee."""
    products = load_tbtrade_feed()
    return products.get(_normalize_url(url))


def refresh_tbtrade_feed():
    """Supprime le cache local pour recharger le flux distant au prochain appel."""
    global _last_load_source
    _tbtrade_products_by_url.clear()
    _last_load_source = "none"
    if os.path.exists(TBTRADE_FEED_CACHE):
        os.remove(TBTRADE_FEED_CACHE)
        console(LogLevel.INFO, "Cache local TBTrade supprime.")
    else:
        console(LogLevel.INFO, "Aucun cache local TBTrade a supprimer.")
