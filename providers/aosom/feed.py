import csv
import os

import requests

from projects.seller_workspace.core.logging import LogLevel, console
from projects.seller_workspace.core.paths import AOSOM_FEED_CACHE_PATH

AOSOM_FEED_CACHE = str(AOSOM_FEED_CACHE_PATH)
AOSOM_FEED_URL = "https://pop-eu-prod.s3.eu-central-1.amazonaws.com/390/200_feed/0/0/4e/056920.txt"
FEED_ENCODING = "utf-8"
FEED_DELIMITER = "\t"

_aosom_products_by_sku = {}
_last_load_source = "none"
HTTP_HEADERS = {"User-Agent": "Mozilla/5.0 Chrome/140.0 SupplierMonitor/1.0"}


def _parse_feed(text: str) -> dict:
    lines = str(text or "").lstrip("\ufeff").strip().splitlines()
    if not lines:
        raise ValueError("AOSOM feed is empty")
    products = {}
    reader = csv.DictReader(lines, delimiter=FEED_DELIMITER)
    if not reader.fieldnames or not any(name in reader.fieldnames for name in ("SKU", "Sku", "sku")):
        raise ValueError("AOSOM feed has no SKU column")
    for row in reader:
        sku = row.get("SKU") or row.get("Sku") or row.get("sku")
        sin = row.get("Sin")
        if sku:
            products[sku] = row
        if sin and sin != sku:
            products[sin] = row
    if not products:
        raise ValueError("AOSOM feed contains no products")
    return products


def _persist_feed(text: str) -> None:
    os.makedirs(os.path.dirname(AOSOM_FEED_CACHE), exist_ok=True)
    temporary = f"{AOSOM_FEED_CACHE}.tmp"
    with open(temporary, "w", encoding=FEED_ENCODING) as stream:
        stream.write(text)
    os.replace(temporary, AOSOM_FEED_CACHE)


def load_aosom_feed():
    """Download the current feed; use disk only when HTTP is unavailable."""
    global _last_load_source
    if _aosom_products_by_sku:
        return _aosom_products_by_sku

    try:
        console(LogLevel.INFO, "Téléchargement du flux AOSOM")
        response = requests.get(AOSOM_FEED_URL, timeout=30, headers=HTTP_HEADERS)
        response.raise_for_status()
        products = _parse_feed(response.text)
        _persist_feed(response.text)
        _aosom_products_by_sku.update(products)
        _last_load_source = "http"
        console(LogLevel.INFO, f"{len(products)} produits AOSOM chargés depuis HTTP")
    except Exception as error:
        console(LogLevel.WARN, f"Flux AOSOM HTTP indisponible, tentative du dernier fichier valide : {error}")
        try:
            with open(AOSOM_FEED_CACHE, "r", encoding=FEED_ENCODING) as stream:
                products = _parse_feed(stream.read())
            _aosom_products_by_sku.update(products)
            _last_load_source = "fallback"
            console(LogLevel.WARN, f"Fallback AOSOM utilisé ({len(products)} produits)")
        except Exception as fallback_error:
            _last_load_source = "none"
            console(LogLevel.ERROR, f"Aucun flux AOSOM valide disponible : {fallback_error}")

    return _aosom_products_by_sku


def aosom_feed_source() -> str:
    return _last_load_source


def refresh_aosom_feed():
    """Supprime le cache local pour recharger le flux distant au prochain appel."""
    global _last_load_source
    _aosom_products_by_sku.clear()
    _last_load_source = "none"
    if os.path.exists(AOSOM_FEED_CACHE):
        os.remove(AOSOM_FEED_CACHE)
        console(LogLevel.INFO, "Cache local AOSOM supprime.")
    else:
        console(LogLevel.INFO, "Aucun cache local AOSOM a supprimer.")
