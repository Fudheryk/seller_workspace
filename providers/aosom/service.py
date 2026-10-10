import re

from projects.seller_workspace.core.logging import LogLevel, console
from projects.seller_workspace.providers.aosom.feed import aosom_feed_source, load_aosom_feed

AOSOM_FEED_FALLBACK = "AOSOM_FEED_FALLBACK"
AOSOM_FEED_PRODUCT_NOT_FOUND = "AOSOM_FEED_PRODUCT_NOT_FOUND"


def isProductAosom(url):
    """Verifie si l'URL est une URL AOSOM valide."""
    return re.match(r"https?://(www\.)?aosom\.(co\.uk|de|fr|it|es)/item/.+\.html$", url) is not None


def getProductAOSOMInfoFromUrl(url):
    """Extrait le SKU depuis une URL AOSOM."""
    match = re.search(r"~([A-Za-z0-9\-]+)\.html$", url)
    if match:
        return match.group(1)

    match = re.search(r"-([A-Za-z0-9\-]+)\.html$", url)
    if match:
        return match.group(1)

    return None


def extract_title_from_url(url):
    """Extrait un titre lisible depuis une URL AOSOM."""
    try:
        slug = re.search(r"/item/([^~]+)~", url).group(1)
        return slug.replace("-", " ").strip()
    except Exception:
        return None


def getProductAOSOMInfo(sku, url):
    """Retourne les infos produit depuis le cache AOSOM, a partir du SKU."""
    products = load_aosom_feed()
    if aosom_feed_source() == "fallback":
        return 0.0, 0, 1, AOSOM_FEED_FALLBACK
    product = products.get(sku)

    if not product:
        return 0.0, 0, 1, AOSOM_FEED_PRODUCT_NOT_FOUND

    try:
        raw_price = (
            product.get("2B Product Price") or product.get("WholeSale Price") or "0"
        ).replace(" GBP", "").strip()
        shipping = str(product.get("shiping_fee") or "0").replace(" GBP", "").strip()
        price = float(raw_price) + float(shipping)

        stock_raw = product.get("Stock", "").strip().lower()
        if stock_raw == "in stock":
            quantity = 1
            online = 1
        elif stock_raw.isdigit() and int(stock_raw) > 0:
            quantity = 1
            online = 1
        else:
            quantity = 0
            online = 1

        if quantity == 0:
            price = 0.0

        title = extract_title_from_url(url) or f"AOSOM {sku}"
        return price, quantity, online, title

    except Exception as e:
        console(LogLevel.ERROR, f"Erreur parsing produit AOSOM {sku}: {e}")
        return 0.0, 0, 0, f"AOSOM {sku} error"


def scrape_aosom(response, url, unavailableDays):
    """Point d'entree provider; response est ignore car les donnees viennent du feed."""
    price = 0.0
    quantity = 0
    online = 0
    title = "AOSOM_TITLE_NOT_FOUND"

    if isProductAosom(url):
        sku = getProductAOSOMInfoFromUrl(url)
        if sku:
            price, quantity, online, title = getProductAOSOMInfo(sku, url)
        else:
            console(LogLevel.WARN, f"Impossible d'extraire le SKU depuis l'URL : {url}")
    else:
        console(LogLevel.WARN, f"URL AOSOM invalide : {url}")

    return price, quantity, online, title


def getAosomProductPresence(url):
    """Retourne 1 si le produit AOSOM est present dans le feed, sinon None."""
    try:
        sku = getProductAOSOMInfoFromUrl(url)
        if not sku:
            return None
        products = load_aosom_feed()
        return 1 if sku in products else None
    except Exception:
        return None
