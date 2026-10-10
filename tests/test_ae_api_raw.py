#!/usr/bin/env python3
import json
import sys

from projects.seller_workspace.providers import aliexpress as AE

# ------------------------------------------------------------------
# Chargement tokens (lecture seule)
# ------------------------------------------------------------------
try:
    access_token, refresh_token = AE.load_tokens()
    print("✅ Tokens chargés")
except Exception as e:
    print("❌ Impossible de charger les tokens :", e)
    sys.exit(1)

# ------------------------------------------------------------------
# Paramètres de test
# ------------------------------------------------------------------
PRODUCT_ID = "1005010016246834"  # testé précédemment
CURRENCY = "GBP"
COUNTRY = "UK"  # ⚠️ important
LANG = "en"

print(f"📦 Test API brute : productId={PRODUCT_ID}")

# ------------------------------------------------------------------
# Appel API brut
# ------------------------------------------------------------------
productAE = AE.getProductAE(
    accessToken=access_token, productId=PRODUCT_ID, currency=CURRENCY, countryToShip=COUNTRY, lang=LANG
)

print("\n📡 Réponse API brute :")
print(json.dumps(productAE, indent=2, ensure_ascii=False))

# ------------------------------------------------------------------
# Lecture des codes AE
# ------------------------------------------------------------------
rsp = productAE.get("aliexpress_ds_product_get_response", {})
print("\n🔎 Diagnostic AE")
print("rsp_code :", rsp.get("rsp_code"))
print("rsp_msg  :", rsp.get("rsp_msg"))
print("keys    :", rsp.keys())
