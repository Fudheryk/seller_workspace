#!/usr/bin/env python3
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
os.chdir(PROJECT_ROOT)

"""
check_amazon.py — Vérifie prix, stock et géolocalisation d'un produit Amazon UK.

Usage:
    python check_amazon.py <url>
    python check_amazon.py https://www.amazon.co.uk/dp/B01N5M0HTL
"""

import sys

from projects.seller_workspace.providers import amazon as AM


def main():
    if len(sys.argv) < 2:
        print("Usage: python check_amazon.py <url>")
        print("Ex:    python check_amazon.py https://www.amazon.co.uk/dp/B01N5M0HTL")
        sys.exit(1)

    url = sys.argv[1]

    if not AM.isProductAmazon(url):
        print(f"❌ URL non reconnue comme Amazon : {url}")
        sys.exit(1)

    print(f"🔍 Scraping : {url}")
    response = AM.fetch_with_retry(url)
    html = getattr(response, "text", "") or ""

    # Géolocalisation
    seen_as_uk = AM._is_seen_as_uk(html)

    price, quantity, online, title = AM.scrape_amazon(response, url, 0)

    print()
    print(f"  Titre      : {title}")
    print(f"  Prix       : £{price:.2f}" if price > 0 else "  Prix       : ❓ Non trouvé")
    print(f"  Stock      : {'✅ En stock' if quantity == 1 else '❌ Hors stock'}")
    print(f"  Géoloc UK  : {'✅ Vu comme UK' if seen_as_uk else '⚠️  Vu hors UK (IP Thaïlande détectée)'}")
    print()

    if not seen_as_uk:
        print("  ⚠️  Attention : Amazon nous voit hors UK.")
        print("     Le stock affiché peut être inexact (livraison non dispo ≠ hors stock).")
        print("     Les signaux 'Add to Basket' / 'Fulfilled by Amazon' restent fiables.")
        print()

    sys.exit(0 if quantity == 1 and price > 0 else 1)


if __name__ == "__main__":
    main()
