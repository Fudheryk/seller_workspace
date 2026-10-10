from urllib.parse import urlparse

from projects.seller_workspace.core.logging import LogLevel, console
from projects.seller_workspace.providers.tbtrade.feed import _normalize_url, load_tbtrade_feed, tbtrade_feed_source

TBTRADE_FEED_FALLBACK = "TBTRADE_FEED_FALLBACK"
TBTRADE_FEED_PRODUCT_NOT_FOUND = "TBTRADE_FEED_PRODUCT_NOT_FOUND"


def isProductTbtrade(url: str) -> bool:
    """Verifie si l'URL est une URL TBTrade."""
    try:
        domain = urlparse(url).netloc.lower()
        return "tbtrade.co.uk" in domain
    except Exception:
        return False


def getProductTBTradeInfoFromUrl(url: str):
    """Retourne la ligne brute du CSV correspondant a l'URL normalisee."""
    products = load_tbtrade_feed()
    return products.get(_normalize_url(url))


def getProductTBTradeInfo(url: str):
    """Retourne (price, quantity, online, title) pour un produit TBTrade."""
    product = getProductTBTradeInfoFromUrl(url)
    if tbtrade_feed_source() == "fallback":
        return 0.0, 0, 1, TBTRADE_FEED_FALLBACK

    if not product:
        return 0.0, 0, 1, TBTRADE_FEED_PRODUCT_NOT_FOUND

    try:
        raw_price = (product.get("price") or "0").replace("GBP", "").replace("gbp", "").strip()
        raw_price = raw_price.split()[0]
        price = float(raw_price)

        stock_level_str = (product.get("stock_level") or "0").strip()
        stock_level = 0
        if stock_level_str:
            try:
                stock_level = int(float(stock_level_str))
            except ValueError:
                stock_level = 0

        status = (product.get("status") or "").strip().lower()
        stock_avail = (product.get("stock_availaiblity") or "").strip().lower()

        online = 1 if status == "enabled" else 0
        if online == 0:
            quantity = 0
        else:
            quantity = 1 if stock_level > 0 else 0
            if "out of stock" in stock_avail:
                quantity = 0

        if quantity == 0:
            price = 0.0

        title = (product.get("title") or "").strip() or f"TBTrade {product.get('sku') or ''}".strip()
        return price, quantity, online, title

    except Exception as e:
        sku = product.get("sku")
        console(LogLevel.ERROR, f"Erreur parsing produit TBTrade {sku}: {e}")
        return 0.0, 0, 0, f"TBTrade {sku} error"


def scrape_tbtrade(response, url, unavailableDays):
    """Point d'entree provider; response est ignore car les donnees viennent du feed."""
    return getProductTBTradeInfo(url)


def getTbtradeProductPresence(url: str):
    """Retourne 1 si le produit TBTrade est present dans le CSV, sinon None."""
    try:
        products = load_tbtrade_feed()
        norm = _normalize_url(url)
        return 1 if norm in products else None
    except Exception:
        return None
