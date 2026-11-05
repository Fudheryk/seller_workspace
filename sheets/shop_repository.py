from datetime import datetime

import pytz

from projects.seller_workspace.core.database import DATABASE, connect_database, sqlite3
from projects.seller_workspace.core.logging import LogLevel, console
from projects.seller_workspace.shop.repository import get_shop_timezone


def convert_to_shop_timezone(utc_timestamp, timezone):
    console(LogLevel.INFO, "Conversion vers la timezone du shop", False)
    utc_time = datetime.fromtimestamp(utc_timestamp, tz=pytz.UTC)
    tz = pytz.timezone(timezone)
    return utc_time.astimezone(tz)


def get_shop_token(shop_id):
    console(LogLevel.INFO, "Récupération du token du shop #{shop_id}", False)
    conn = None
    try:
        conn = connect_database(DATABASE)
        cursor = conn.cursor()
        cursor.execute("SELECT token FROM shopParameters WHERE shopId = ?", (shop_id,))
        result = cursor.fetchone()
        if result:
            return result[0]
        return None
    except sqlite3.Error as e:
        console(LogLevel.ERROR, f"Erreur lors de la récupération du token pour le shopId {shop_id}: {e}")
        return None
    finally:
        if conn:
            conn.close()


def get_shop_features(shop_id):
    console(LogLevel.INFO, "Récupération des fonctionnalités du shop", False)
    conn = None
    cursor = None
    try:
        timezone = get_shop_timezone(shop_id)
        conn = connect_database(DATABASE)
        cursor = conn.cursor()
        query = """
            SELECT 
                f.label, 
                CASE 
                    WHEN sf.end IS NULL OR sf.end < strftime('%s', 'now') THEN 'INACTIF'
                    ELSE 'ACTIF'
                END as state,
                COALESCE(
                    CASE 
                        WHEN sf.end IS NULL OR sf.end < strftime('%s', 'now') THEN ''
                        ELSE sf.end
                    END, '') as end_date,
                COALESCE(f.require, '') as prereq
            FROM 
                features f
            LEFT JOIN 
                shopFeatures sf ON f.id = sf.featureId AND sf.shopId = ? 
        """
        cursor.execute(query, (shop_id,))
        rows = cursor.fetchall()
        shop_features = []
        for label, state, end_date, prereq in rows:
            if end_date:
                end_date_str = convert_to_shop_timezone(int(end_date), timezone).strftime("%d-%m-%Y")
            else:
                end_date_str = ""
            shop_features.append([label, state, end_date_str, prereq])
        return shop_features
    finally:
        if cursor:
            cursor.close()
        if conn:
            conn.close()


def get_shop_spreadsheet(shop_id):
    console(LogLevel.INFO, f"Récupération du spreadsheet du shop #{shop_id}", False)
    conn = None
    try:
        conn = connect_database(DATABASE)
        cursor = conn.cursor()
        cursor.execute("SELECT gsheetId FROM shopParameters WHERE shopId = ?", (shop_id,))
        result = cursor.fetchone()
        if result:
            return result[0]
        return None
    except sqlite3.Error as e:
        console(LogLevel.ERROR, f"Erreur lors de la récupération de gsheetId pour shop_id {shop_id}: {e}")
        return None
    finally:
        if conn:
            conn.close()


def get_shop_catalog_ids(shop_id):
    console(LogLevel.INFO, f"Récupération des catalogues associés au shop {shop_id} (sauf PERSO)", False)
    conn = connect_database(DATABASE)
    cursor = conn.cursor()
    try:
        query = """
                SELECT catalogId
                FROM shopCatalog
                WHERE shopId = ? AND catalogId NOT IN (SELECT id FROM catalogs WHERE shopId = ?);
                """
        cursor.execute(query, (shop_id, shop_id))
        catalog_ids = [row[0] for row in cursor.fetchall()]
        console(LogLevel.INFO, f"Catalogues du shop {shop_id} récupérés", False)
        return catalog_ids
    except Exception as e:
        console(LogLevel.ERROR, f"Erreur lors de la récupération des autres catalogues du shop {shop_id}: {e}")
    finally:
        conn.close()
