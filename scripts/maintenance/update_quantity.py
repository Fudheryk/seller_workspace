import os
import sys
from pathlib import Path
from projects.seller_workspace.core.database import connect_database

PROJECT_ROOT = Path(__file__).resolve().parents[4]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
os.chdir(PROJECT_ROOT)

import sqlite3

from projects.seller_workspace.core.paths import DATABASE_PATH


def update_quantity_for_offline_products():
    conn = connect_database(DATABASE_PATH)
    cursor = conn.cursor()
    cursor.execute("UPDATE products SET quantity = 0 WHERE online = 0;")
    conn.commit()
    conn.close()


if __name__ == "__main__":
    update_quantity_for_offline_products()
