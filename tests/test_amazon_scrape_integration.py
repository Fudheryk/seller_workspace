# test_amazon_integration.py
#
# Test d'intégration : scrape une vraie page Amazon sans PA-API.
# Lancer avec : AMAZON_TEST_URL="https://www.amazon.co.uk/dp/XXXXXX" pytest test_amazon_integration.py -v -m integration

import os

import pytest

from projects.seller_workspace.providers import amazon as AM


@pytest.mark.integration
def test_amazon_scrape_from_real_page_without_api():
    """
    Test d'intégration scraping Amazon (sans API).
    Active le test en définissant la variable d'environnement AMAZON_TEST_URL.

    Exemple :
        AMAZON_TEST_URL="https://www.amazon.co.uk/dp/B01N5M0HTL" pytest test_amazon_integration.py -v -m integration
    """
    test_url = os.getenv("AMAZON_TEST_URL")
    if not test_url:
        pytest.skip("AMAZON_TEST_URL non défini.")

    response = AM.fetch_with_retry(test_url)

    price, quantity, online, title = AM.scrape_amazon(response, test_url, 0)

    print("\n--- Résultat scraping ---")
    print(f"  URL      : {test_url}")
    print(f"  Titre    : {title}")
    print(f"  Prix     : £{price}")
    print(f"  Stock    : {'En stock' if quantity else 'Rupture'}")
    print(f"  Online   : {online}")

    assert isinstance(title, str) and title.strip()
    assert title != "AMAZON_TITLE_NOT_FOUND", "Titre non trouvé dans la page"
    assert title != "AMAZON_CAPTCHA", "Page CAPTCHA détectée — réessaie plus tard"
    assert isinstance(price, float) and price >= 0.0
    assert quantity in (0, 1)
    assert online in (0, 1)
