import os

import pytest

from projects.seller_workspace.providers import aliexpress as AE

GENERATED_URL = (
    "https://w3line.pro:2590/productId/1005010327946224/" "skuId/12000051975469938/currency/GBP/shipTo/UK"
)


@pytest.mark.integration
def test_scrape_title_price_quantity_from_generated_url():
    """
    Test d'intégration :
    - Parse l'URL interne
    - Appelle AliExpress API
    - Extrait title + price + quantity pour le SKU
    """
    # On évite d'appeler le réseau si le runner n'est pas configuré
    access_token = os.getenv("AE_ACCESS_TOKEN") or getattr(AE, "ACCESS_TOKEN", None)
    if not access_token:
        pytest.skip("AE_ACCESS_TOKEN non défini (ou AE.ACCESS_TOKEN absent).")

    product_id, sku_id, currency, ship_to = AE.getProductAEInfoFromUrl(GENERATED_URL)

    assert product_id == 1005010327946224
    assert sku_id == 12000051975469938
    assert currency == "GBP"
    assert ship_to == "UK"

    product_infos = AE.getProductAE(
        access_token=access_token,
        productId=product_id,
        currency=currency,
        countryToShip=ship_to,
        lang="en",
    )
    assert product_infos is not None, "L'API n'a rien renvoyé (token? rate limit? produit HS?)."

    price, quantity, online, title = AE.getProductAEInfo(product_infos, sku_id)

    # ---- Assertions “métier” : titre + prix + quantité ----
    assert isinstance(title, str) and title.strip(), "Titre vide"
    assert isinstance(price, float) and price >= 0.0, f"Prix invalide: {price}"
    assert isinstance(quantity, int) and quantity >= 0, f"Quantité invalide: {quantity}"

    # Optionnel : selon ton choix métier
    # Si tu considères qu'un SKU peut être hors ligne -> online peut être 0.
    assert online in (0, 1)

    # Affichage pratique en cas d'exécution locale
    print({"title": title, "price": price, "quantity": quantity, "online": online})
