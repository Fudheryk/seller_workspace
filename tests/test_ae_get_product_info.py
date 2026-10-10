import sys
from pprint import pprint

from projects.seller_workspace.core.logging import LogLevel, console
from projects.seller_workspace.providers import aliexpress as AE

# ------------------------------------------------------------------
# Initialisation AliExpress
# ------------------------------------------------------------------
try:
    AE.ACCESS_TOKEN, AE.REFRESH_TOKEN = AE.load_tokens()
    console(LogLevel.INFO, "Tokens chargés", False)
except Exception as e:
    print("❌ Impossible de charger les tokens :", e)
    sys.exit(1)

# ------------------------------------------------------------------
# Paramètres de test
# ------------------------------------------------------------------
PRODUCT_ID = 1005010016246834
CURRENCY = "GBP"
COUNTRY = "UK"
LANG = "en"

# SKU connu (issu du test API brut)
SKU_ID = "12000050849635111"

# ------------------------------------------------------------------
# Appel API produit
# ------------------------------------------------------------------
productAE = AE.getProductAE(AE.ACCESS_TOKEN, PRODUCT_ID, CURRENCY, COUNTRY, LANG)

print("\n📦 Réponse brute API (racine) :")
pprint(productAE.keys())

# ------------------------------------------------------------------
# Test getProductAEInfo
# ------------------------------------------------------------------
print("\n🔎 Test getProductAEInfo()")
price, quantity, online, title = AE.getProductAEInfo(productAE, SKU_ID)

print("\n📊 Résultat retourné :")
print("price    :", price)
print("quantity :", quantity)
print("online   :", online)
print("title    :", title)
