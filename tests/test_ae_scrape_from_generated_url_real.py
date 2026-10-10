import os

import pytest

from projects.seller_workspace.providers import aliexpress as AE

GENERATED_URL = (
    "https://w3line.pro:2590/productId/1005010327946224/" "skuId/12000051975469938/currency/GBP/shipTo/UK"
)

EXPECTED = {
    "product_id": 1005010327946224,
    "sku_id": 12000051975469938,
    "currency": "GBP",
    "ship_to": "UK",
}


@pytest.mark.integration
def test_parse_and_scrape_title_price_quantity_real_api():
    """
    Vérifie:
    1) Parsing URL interne -> product_id, sku_id, currency, ship_to
    2) Appel AE.getProductAE(...) avec ces valeurs
    3) Extraction title + price + quantity via AE.getProductAEInfo(...)
    """

    # --- 1) Parsing URL ---
    product_id, sku_id, currency, ship_to = AE.getProductAEInfoFromUrl(GENERATED_URL)

    assert product_id == EXPECTED["product_id"]
    assert sku_id == EXPECTED["sku_id"]
    assert currency == EXPECTED["currency"]
    assert ship_to == EXPECTED["ship_to"]

    # --- 2) Token ---
    # Priorité à une variable d'env pour CI / exécutions propres
    access_token = os.getenv("AE_ACCESS_TOKEN") or getattr(AE, "ACCESS_TOKEN", None)
    if not access_token:
        pytest.skip("Pas de token: définir AE_ACCESS_TOKEN ou fournir AE.ACCESS_TOKEN.")

    # --- 3) Appel API ---
    product_infos = AE.getProductAE(
        accessToken=access_token,
        productId=product_id,
        currency=currency,
        countryToShip=ship_to,
        lang="en",
    )

    assert product_infos is not None, "API: product_infos=None (token invalide? rate limit? produit HS?)"

    # --- 4) Extraction SKU info ---
    price, quantity, online, title = AE.getProductAEInfo(product_infos, sku_id)

    # On veut titre + prix + quantité
    assert isinstance(title, str) and title.strip(), "Titre vide ou invalide"
    assert isinstance(price, float), f"Prix pas float: {price!r}"
    assert price >= 0.0, f"Prix négatif: {price}"
    assert isinstance(quantity, int), f"Quantité pas int: {quantity!r}"
    assert quantity >= 0, f"Quantité négative: {quantity}"
    assert online in (0, 1), f"online inattendu: {online}"

    # Debug utile (visible si -s)
    print({"title": title, "price": price, "quantity": quantity, "online": online})
