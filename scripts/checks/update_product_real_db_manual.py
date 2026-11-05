import os
import sys
from pathlib import Path
from projects.seller_workspace.core.database import connect_database

PROJECT_ROOT = Path(__file__).resolve().parents[4]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
os.chdir(PROJECT_ROOT)

import sqlite3
import time

from projects.seller_workspace.core.database import DATABASE
from projects.seller_workspace.product.persistence import UPDATE_PRODUCT_QUERY, memory_to_database
from projects.seller_workspace.product.scraping import scrape_product_info

# ==============================
# CONFIG
# ==============================
PRODUCT_ID = 54402  # <-- ID réel en base
URL = (
    "https://w3line.pro:2590/"
    "productId/1005010016246834/"
    "skuId/12000050849635111/"
    "currency/GBP/"
    "shipTo/UK"
)

# ==============================
# AVANT
# ==============================
conn = connect_database(DATABASE)
cursor = conn.cursor()

cursor.execute(
    """
SELECT price, quantity, title, online, updated
FROM products
WHERE id = ?
""",
    (PRODUCT_ID,),
)

before = cursor.fetchone()
conn.close()

print("\n📦 AVANT SCRAP :")
print(before)

# ==============================
# SCRAP
# ==============================
result = scrape_product_info(URL, online=0, unavailableDays=0)

print("\n🔎 SCRAPE RESULT :")
for k, v in result.items():
    print(f"{k:10}: {v}")

assert "error" not in result, "Erreur de scraping"
assert result["price"] > 0, "Prix invalide"
assert result["quantity"] >= 0

# ==============================
# UPDATE DB
# ==============================
update_payload = [
    (result["price"], result["quantity"], result["title"], result["online"], int(time.time()), PRODUCT_ID)
]

memory_to_database(UPDATE_PRODUCT_QUERY, update_payload)

# ==============================
# APRÈS
# ==============================
conn = connect_database(DATABASE)
cursor = conn.cursor()

cursor.execute(
    """
SELECT price, quantity, title, online, updated
FROM products
WHERE id = ?
""",
    (PRODUCT_ID,),
)

after = cursor.fetchone()
conn.close()

print("\n📦 APRÈS SCRAP :")
print(after)

# ==============================
# ASSERTIONS
# ==============================
assert after[0] == result["price"]
assert after[1] == result["quantity"]
assert after[3] == result["online"]
assert after[4] > before[4]

print("\n✅ TEST OK : chickenkiller → scrape → UPDATE BDD confirmé")
