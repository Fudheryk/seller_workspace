#!/usr/bin/env python3
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
os.chdir(PROJECT_ROOT)

"""
debug_geolock.py — Analyse détaillée de la géolocalisation Amazon UK.

Affiche tous les signaux détectés dans la page pour comprendre
pourquoi Amazon nous voit (ou non) comme UK.

Usage:
    python debug_geolock.py <url>
    python debug_geolock.py https://www.amazon.co.uk/dp/B01N5M0HTL
"""

import sys

from projects.seller_workspace.providers import amazon as AM

UK_SIGNALS = [
    "deliver to united kingdom",
    "delivering to united kingdom",
    "deliver to uk",
    "change delivery country",
    "dispatches from amazon.co.uk",
    "sold by amazon.co.uk",
    "amazon.co.uk: low prices",
    "add to basket",
    "add to trolley",
]

NON_UK_SIGNALS = [
    "this item cannot be delivered to your selected location",
    "this item does not ship to",
    "unavailable for your location",
    "not available in your country",
    "item not available in your region",
    "we don't deliver to your selected location",
]

STOCK_IN_SIGNALS = [
    "add to basket",
    "add to trolley",
    "dispatches from amazon",
    "fulfilled by amazon",
    "in stock",
    "left in stock",
    "schema.org/instock",
    '"canaddtocart":true',
]

STOCK_OUT_SIGNALS = [
    "out of stock",
    "temporarily out of stock",
    "currently unavailable",
    "schema.org/outofstock",
    '"canaddtocart":false',
]


def main():
    if len(sys.argv) < 2:
        print("Usage: python debug_geolock.py <url>")
        sys.exit(1)

    url = sys.argv[1]

    if not AM.isProductAmazon(url):
        print(f"❌ URL non Amazon : {url}")
        sys.exit(1)

    print(f"🔍 Fetch : {url}")
    response = AM.fetch_with_retry(url)
    html = getattr(response, "text", "") or ""
    low = html.lower()

    print(f"   Status HTTP : {response.status_code}")
    print(f"   Taille HTML : {len(html):,} caractères")
    print()

    # --- Géolocalisation ---
    print("=" * 55)
    print("  GÉOLOCALISATION")
    print("=" * 55)

    found_uk = [s for s in UK_SIGNALS if s in low]
    found_non_uk = [s for s in NON_UK_SIGNALS if s in low]
    seen_as_uk = AM._is_seen_as_uk(html)

    print(f"  Résultat : {'✅ Vu comme UK' if seen_as_uk else '⚠️  Vu HORS UK'}")
    print()
    print(f"  Signaux UK trouvés ({len(found_uk)}) :")
    for s in found_uk:
        print(f"    ✅  '{s}'")
    if not found_uk:
        print("    (aucun)")

    print(f"  Signaux hors-UK trouvés ({len(found_non_uk)}) :")
    for s in found_non_uk:
        print(f"    ❌  '{s}'")
    if not found_non_uk:
        print("    (aucun)")

    # --- Stock ---
    print()
    print("=" * 55)
    print("  STOCK")
    print("=" * 55)

    found_in = [s for s in STOCK_IN_SIGNALS if s in low]
    found_out = [s for s in STOCK_OUT_SIGNALS if s in low]
    quantity = AM._extract_quantity_html(html, seen_as_uk=seen_as_uk)

    print(f"  Résultat : {'✅ En stock (1)' if quantity == 1 else '❌ Hors stock (0)'}")
    print(f"  seen_as_uk utilisé : {seen_as_uk}")
    print()
    print(f"  Signaux IN trouvés ({len(found_in)}) :")
    for s in found_in:
        print(f"    ✅  '{s}'")
    if not found_in:
        print("    (aucun)")

    print(f"  Signaux OUT trouvés ({len(found_out)}) :")
    for s in found_out:
        geo = " [ignoré car hors UK]" if not seen_as_uk and s == "currently unavailable" else ""
        print(f"    ❌  '{s}'{geo}")
    if not found_out:
        print("    (aucun)")

    # --- Prix & titre ---
    print()
    print("=" * 55)
    print("  RÉSULTAT FINAL")
    print("=" * 55)
    price, qty, online, title = AM.scrape_amazon(response, url, 0)
    print(f"  Titre  : {title}")
    print(f"  Prix   : £{price:.2f}" if price > 0 else "  Prix   : ❓ Non trouvé")
    print(f"  Stock  : {'✅ 1' if qty == 1 else '❌ 0'}")
    print(f"  Online : {online}")
    print()


if __name__ == "__main__":
    main()
