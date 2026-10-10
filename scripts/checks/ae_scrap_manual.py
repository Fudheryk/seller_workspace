#!/usr/bin/env python3
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
os.chdir(PROJECT_ROOT)

"""
CLI de test du scrap AliExpress

Usage :
    python test_ae_scrap.py "https://www.aliexpress.com/item/1005010016246834.html"

Prérequis :
- projects/seller_workspace/data/aliexpress_tokens.json présent
- virtualenv activé
"""

import re
import sys
from pathlib import Path

from projects.seller_workspace.providers import aliexpress as AE


# ------------------------------------------------------------------
# Utils
# ------------------------------------------------------------------
def extract_product_id_from_url(url: str) -> str | None:
    """
    Extrait l'ID produit depuis une URL AliExpress
    """
    m = re.search(r"/item/(\d+)\.html", url)
    return m.group(1) if m else None


def die(msg: str):
    print(f"❌ {msg}")
    sys.exit(1)


# ------------------------------------------------------------------
# Entrée CLI
# ------------------------------------------------------------------
if len(sys.argv) != 2:
    print("Usage: python test_ae_scrap.py <aliexpress_product_url>")
    sys.exit(1)

url = sys.argv[1]
product_id = extract_product_id_from_url(url)

if not product_id:
    die("Impossible d'extraire le productId depuis l'URL")

print(f"🔎 Product ID détecté : {product_id}")


# ------------------------------------------------------------------
# Chargement des tokens
# ------------------------------------------------------------------
try:
    access_token, refresh_token = AE.load_tokens()
except Exception as e:
    die(f"Impossible de charger les tokens : {e}")

print("✅ Tokens chargés")


# ------------------------------------------------------------------
# Paramètres de test
# ------------------------------------------------------------------
CURRENCY = "GBP"
COUNTRY = "GB"
LANG = "en"

print(f"📦 Paramètres API : " f"currency={CURRENCY}, country={COUNTRY}, lang={LANG}")


# ------------------------------------------------------------------
# Appel API AliExpress
# ------------------------------------------------------------------
product = AE.getProductAE(
    accessToken=access_token, productId=product_id, currency=CURRENCY, countryToShip=COUNTRY, lang=LANG
)

if not product:
    die("Aucune réponse retournée par l'API")

resp = product.get("aliexpress_ds_product_get_response", {})

# ------------------------------------------------------------------
# Validation API
# ------------------------------------------------------------------
rsp_code = resp.get("rsp_code")
rsp_msg = resp.get("rsp_msg")

if rsp_code not in (None, 0, "0"):
    die(f"Erreur AliExpress : {rsp_msg} (code={rsp_code})")

print("✅ Réponse API valide")


# ------------------------------------------------------------------
# Extraction des infos utiles
# ------------------------------------------------------------------
try:
    result = resp["result"]
    base = result["ae_item_base_info_dto"]

    title = base.get("subject", "N/A")

    price_info = result.get("ae_item_sku_info_dtos", {}).get("ae_item_sku_info_d_t_o", [])
    price = price_info[0]["sku_price"] if price_info else "N/A"

    stock = price_info[0].get("sku_available_stock") if price_info else "N/A"

except Exception as e:
    die(f"Structure de réponse inattendue : {e}")


# ------------------------------------------------------------------
# Résultat final
# ------------------------------------------------------------------
print("\n🎉 SCRAP ALIEXPRESS OK")
print(f"📝 Titre  : {title}")
print(f"💰 Prix   : {price}")
print(f"📦 Stock  : {stock}")
print(f"🔗 URL    : {url}")
