from projects.seller_workspace.core.database import connect_database
import json

from google.oauth2.service_account import Credentials as ServiceAccountCredentials

from projects.seller_workspace.core.database import DATABASE, sqlite3
from projects.seller_workspace.core.logging import LogLevel, console
from projects.seller_workspace.core.retry import retry_operation

SCOPES = [
    "https://www.googleapis.com/auth/drive",
    "https://www.googleapis.com/auth/spreadsheets",
]


def fetch_shop_credentials_operation(cursor, shop_id):
    cursor.execute("SELECT credentials FROM shopCredentials WHERE shopId = ?", (shop_id,))
    result = cursor.fetchone()
    if result is None:
        raise Exception(f"No credentials found for shopId: {shop_id}")
    return json.loads(result[0])


def get_shop_credentials(shop_id):
    console(LogLevel.INFO, f"Récupération des credentials du shop {shop_id}")
    conn = None
    try:
        conn = connect_database(DATABASE)
        cursor = conn.cursor()
        service_account_info = retry_operation(fetch_shop_credentials_operation, cursor, shop_id)
        creds = ServiceAccountCredentials.from_service_account_info(service_account_info, scopes=SCOPES)
        console(LogLevel.INFO, "Valid credentials")
        return creds
    except sqlite3.Error as e:
        console(LogLevel.ERROR, f"Database error: {e}")
    except Exception as e:
        console(LogLevel.ERROR, f"Error: {e}")
    finally:
        if conn:
            conn.close()
    return None
