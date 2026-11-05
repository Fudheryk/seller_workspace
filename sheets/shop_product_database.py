import time
from datetime import datetime

import pytz

from projects.seller_workspace.core.database import DATABASE, connect_database, sqlite3
from projects.seller_workspace.core.logging import LogLevel, console
from projects.seller_workspace.shop.repository import get_shop_timezone


def convert_to_shop_timezone(utc_timestamp, timezone):
    console(LogLevel.INFO, "Conversion vers la timezone du shop", False)
    utc_time = datetime.fromtimestamp(utc_timestamp, tz=pytz.UTC)
    return utc_time.astimezone(pytz.timezone(timezone))


def get_shop_products_database(shop_id, timezone_func=None):
    console(LogLevel.INFO, f"Récupération des produits du shop {shop_id} ", False)
    conn = connect_database(DATABASE)
    cursor = conn.cursor()
    try:
        query = """
                SELECT 
                    p.reference AS 'Référence',
                    p.title AS 'Titre',
                    CASE WHEN p.online = 1 THEN 'Oui' ELSE 'Non' END AS 'En ligne',
                    (SELECT COUNT(*) FROM listings l WHERE l.productId = p.id AND l.shopId NOT IN (999)) AS 'Listé',
                    p.url AS 'Lien',
                    CASE
                        WHEN NOT EXISTS (
                            SELECT 1
                            FROM catalogProduct cp
                            JOIN shopCatalog sc ON cp.catalogId = sc.catalogId
                            WHERE cp.productId = p.id AND sc.shopId = ?
                            AND sc.catalogId NOT IN (SELECT id FROM catalogs WHERE shopId = ?)
                        ) THEN 'PERSO'
                        ELSE (
                            SELECT se.fullname
                            FROM catalogProduct cp
                            JOIN catalogs c ON c.id = cp.catalogId
                            JOIN shopCatalog sc ON c.id = sc.catalogId
                            JOIN shops s ON sc.shopId = s.id
                            JOIN sellers se ON s.sellerId = se.id
                            WHERE cp.productId = p.id
                            AND sc.shopId != ?
                            LIMIT 1
                        )
                    END AS 'Catalogue',
                    p.price AS 'Prix',
                    CASE 
                        WHEN p.url LIKE '%w3line.pro%'
                          OR p.url LIKE '%chickenkiller.com%'
                        THEN 'ALIEXPRESS'
                        ELSE pr.label 
                    END AS 'Fournisseur',
                    UPPER(cou.code) AS 'Pays',
                    CASE WHEN p.quantity > 0 THEN 'Oui' ELSE 'Non' END AS 'Dispo',
                    COALESCE((strftime('%s', 'now') - lut.max_created) / 86400, 0) AS 'Ind. depuis',
                    CASE WHEN pa.avg_avail IS NULL THEN '' ELSE pa.avg_avail END AS 'Moy. dispo',
                    CASE WHEN pa.idx_avail IS NULL THEN '' ELSE pa.idx_avail END AS 'Ind. dispo.',
                    CASE WHEN pa.avg_unavail IS NULL THEN '' ELSE pa.avg_unavail END AS 'Moy. indis.',
                    CASE WHEN pa.idx_unavail IS NULL THEN '' ELSE pa.idx_unavail END AS 'Ind. indis.',
                    p.created AS 'Création',
                    p.updated AS 'Mise à jour'
                FROM 
                    catalogProduct cp2
                JOIN 
                    catalogs c ON c.id = cp2.catalogId
                JOIN 
                    products p ON cp2.productId = p.id
                LEFT JOIN 
                    products_average_durations pa ON p.id = pa.id
                LEFT JOIN 
                    providers pr ON p.providerId = pr.id
                LEFT JOIN 
                    countries cou ON p.countryId = cou.id
                LEFT JOIN
                    LastUnavailableTracking lut ON lut.productId = p.id
                WHERE 
                    c.id = ?
                ORDER BY cp2.created ASC;
                """
        cursor.execute(query, (shop_id, shop_id, shop_id, shop_id))
        result = cursor.fetchall()
        headers = [description[0] for description in cursor.description]
        timezone = (timezone_func or get_shop_timezone)(shop_id)
        result = [
            (
                row[0],
                row[1],
                row[2],
                row[3],
                row[4],
                row[5],
                row[6],
                row[7],
                row[8],
                row[9],
                row[10],
                row[11],
                row[12],
                row[13],
                row[14],
                convert_to_shop_timezone(row[15], timezone).strftime("%d-%m-%Y %H:%M") if row[15] else "",
                convert_to_shop_timezone(row[16], timezone).strftime("%d-%m-%Y %H:%M") if row[16] else "",
            )
            for row in result
        ]
        console(LogLevel.INFO, "Produits récupérés", False)
        return headers, result
    except Exception as e:
        console(LogLevel.ERROR, f"Erreur lors de la récupération des produits : {e}")
    finally:
        conn.close()


def get_shop_quantities_database(shop_id):
    console(LogLevel.INFO, "Chargement des quantités", False)
    conn = connect_database(DATABASE)
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    current_timestamp = time.time()
    try:
        cursor.execute(
            """
            SELECT q.id, q.label 
            FROM quantities q
            INNER JOIN features f ON q.featureId = f.id
            INNER JOIN shopFeatures sf ON f.id = sf.featureId
            WHERE sf.shopId = ? 
            AND sf.start <= ? 
            AND (sf.end IS NULL OR sf.end >= ?);
        """,
            (shop_id, current_timestamp, current_timestamp),
        )
        quantities = {row["label"]: row["id"] for row in cursor.fetchall()}
        console(LogLevel.INFO, f"Quantités chargées pour le shop {shop_id}: {quantities}", False)
    except Exception as e:
        console(LogLevel.ERROR, f"Erreur lors du chargement des quantités : {e}")
        raise
    finally:
        conn.close()
    return quantities


def get_shop_catalog_products_database(shop_id, timezone_func=None):
    console(LogLevel.INFO, f"Récupération des produits des catalogues du shop {shop_id} (sauf PERSO)", False)
    conn = connect_database(DATABASE)
    cursor = conn.cursor()
    try:
        timezone = (timezone_func or get_shop_timezone)(shop_id)
        query = """
                SELECT
                p.reference AS 'Référence',
                p.title AS 'Titre',
                CASE WHEN p.online = 1 THEN 'Oui' ELSE 'Non' END AS 'En ligne',
                (SELECT COUNT(*) FROM listings l WHERE l.productId = p.id) AS 'Listé',
                p.url AS 'Lien',
                (
                    SELECT se.fullname
                    FROM catalogProduct cp
                    JOIN catalogs c ON c.id = cp.catalogId
                    JOIN shopCatalog sc ON c.id = sc.catalogId
                    JOIN shops s ON sc.shopId = s.id
                    JOIN sellers se ON s.sellerId = se.id
                    WHERE cp.productId = p.id
                    AND sc.shopId != 1
                    AND c.id NOT IN (SELECT id FROM catalogs WHERE shopId = ?)
                    LIMIT 1
                ) AS 'Catalogue',
                p.price AS 'Prix',
                pr.label AS 'Fournisseur',
                UPPER(cou.code) AS 'Pays',
                CASE WHEN p.quantity > 0 THEN 'Oui' ELSE 'Non' END AS 'Dispo',
                COALESCE(pa.avg_avail, '') AS 'Moy. dispo',
                COALESCE(pa.idx_avail, '') AS 'Ind. dispo.',
                COALESCE(pa.avg_unavail, '') AS 'Moy. indis.',
                COALESCE(pa.idx_unavail, '') AS 'Ind. indis.',
                p.created AS 'Création',
                p.updated AS 'Mise à jour'
                FROM
                    catalogProduct cp2
                JOIN
                    products p ON cp2.productId = p.id
                JOIN
                    shopCatalog sc2 ON sc2.catalogId = cp2.catalogId AND sc2.shopId = ?
                LEFT JOIN
                    products_average_durations pa ON p.id = pa.id
                LEFT JOIN
                    providers pr ON p.providerId = pr.id
                LEFT JOIN
                    countries cou ON p.countryId = cou.id
                WHERE
                cp2.productId IN (
                    SELECT cp3.productId
                    FROM catalogProduct cp3
                    JOIN shopCatalog sc3 ON cp3.catalogId = sc3.catalogId
                    WHERE sc3.shopId != 1
                    AND cp3.catalogId NOT IN (
                        SELECT id FROM catalogs WHERE shopId = ?
                    )
                );
                """
        cursor.execute(query, (shop_id, shop_id, shop_id))
        result = cursor.fetchall()
        headers = [description[0] for description in cursor.description]
        result = [
            (
                row[0],
                row[1],
                row[2],
                row[3],
                row[4],
                row[5],
                row[6],
                row[7],
                row[8],
                row[9],
                row[10],
                row[11],
                row[12],
                row[13],
                convert_to_shop_timezone(row[14], timezone).strftime("%d-%m-%Y %H:%M") if row[14] else "",
                convert_to_shop_timezone(row[15], timezone).strftime("%d-%m-%Y %H:%M") if row[15] else "",
            )
            for row in result
        ]
        console(LogLevel.INFO, "Produits récupérés", False)
        return headers, result
    except Exception as e:
        console(LogLevel.ERROR, f"Erreur lors de la récupération des produits : {e}")
    finally:
        conn.close()


def get_shop_listing_database(shop_id):
    console(LogLevel.INFO, f"Chargement des listings du shop {shop_id}", False)
    references = []
    try:
        with connect_database(DATABASE) as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT p.reference
                FROM listings l
                INNER JOIN products p ON p.id = l.productId
                WHERE l.shopId = ?;
            """,
                (shop_id,),
            )
            references = [row["reference"] for row in cursor.fetchall()]
            console(LogLevel.INFO, f"Références chargées: {len(references)}", False)
    except sqlite3.Error as e:
        console(LogLevel.INFO, f"Erreur lors du chargement des listings : {e}", False)
        raise
    return references
