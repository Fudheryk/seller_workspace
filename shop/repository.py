import time

from projects.seller_workspace.core.database import DATABASE, connect_database, sqlite3
from projects.seller_workspace.core.logging import LogLevel, console
from projects.seller_workspace.core.retry import retry_operation


def get_active_shop_tokens(*, now=None, database=None):
    """Return active shops having the token and spreadsheet needed for refresh."""

    current_time = int(time.time()) if now is None else int(now)
    database_path = database or DATABASE
    with connect_database(database_path) as conn:
        rows = conn.execute(
            """
            SELECT DISTINCT shop.id, parameters.token
            FROM shops shop
            JOIN shopParameters parameters ON parameters.shopId = shop.id
            JOIN shopFeatures shopFeature ON shopFeature.shopId = shop.id
            JOIN features feature ON feature.id = shopFeature.featureId
            WHERE feature.functionName = 'access'
              AND shopFeature.start <= ?
              AND shopFeature.end >= ?
              AND parameters.token IS NOT NULL
              AND TRIM(parameters.token) <> ''
              AND parameters.gsheetId IS NOT NULL
              AND TRIM(parameters.gsheetId) <> ''
            ORDER BY shop.id
            """,
            (current_time, current_time),
        ).fetchall()
    return [(int(shop_id), str(token)) for shop_id, token in rows]


def check_shop_activity_operation(shop_id):
    conn = connect_database(DATABASE)
    cursor = conn.cursor()
    query = """
    SELECT 1
    FROM shopFeatures sf
    JOIN features f ON sf.featureId = f.id
    JOIN shopParameters sp ON sf.shopId = sp.shopId
    WHERE
        f.functionName = 'access' AND 
        sf.start <= strftime('%s', 'now') AND 
        sf.end >= strftime('%s', 'now') AND
        sp.shopId = ?;
    """
    cursor.execute(query, (shop_id,))
    result = cursor.fetchone()
    conn.close()
    return result is not None


def is_active_shop(shop_id):
    try:
        active = retry_operation(check_shop_activity_operation, shop_id)
        if active:
            console(LogLevel.INFO, f"Le shop '{shop_id}' est actif.", False)
        else:
            console(LogLevel.INFO, f"Le shop '{shop_id}' n'est pas actif.", False)
        return active
    except Exception as e:
        console(LogLevel.ERROR, f"Erreur lors de la vérification de l'activité du shop {shop_id}: {e}")
        return False


def fetch_shop_from_token_operation(token):
    conn = connect_database(DATABASE)
    cursor = conn.cursor()
    cursor.execute("SELECT shopId FROM shopParameters WHERE token = ?", (token,))
    result = cursor.fetchone()
    cursor.close()
    conn.close()
    return result[0] if result else None


def get_shop_from_token(token):
    console(LogLevel.INFO, f"Récupération de l'ID du shop depuis le token {token}", False)
    try:
        shop_id = retry_operation(fetch_shop_from_token_operation, token)
        if shop_id:
            console(LogLevel.INFO, f"Shop ID récupéré avec succès: {shop_id}", False)
        else:
            console(LogLevel.INFO, f"Aucun shop trouvé pour le token {token}.", False)
        return shop_id
    except Exception as e:
        console(LogLevel.ERROR, f"Erreur lors de la récupération de shopId pour le token {token}: {e}")
        return None


def validate_token_operation(token):
    conn = connect_database(DATABASE)
    cursor = conn.cursor()
    cursor.execute("SELECT COUNT(*) FROM shopParameters WHERE token = ?", (token,))
    result = cursor.fetchone()[0]
    cursor.close()
    conn.close()
    return result > 0


def is_valid_token_shop(token):
    try:
        valid = retry_operation(validate_token_operation, token)
        if valid:
            console(LogLevel.INFO, f"Le token '{token}' est valide.", False)
        else:
            console(LogLevel.INFO, f"Le token '{token}' n'est pas valide.", False)
        return valid
    except Exception as e:
        console(LogLevel.ERROR, f"Error while validating token: {e}")
        return False


def fetch_shop_parameters(cursor, shop_id):
    query = """
        SELECT t.label, sp.token, sp.email, c.id
        FROM shops s
        INNER JOIN shopParameters sp ON sp.shopId = s.id
        INNER JOIN timezones t ON t.id = sp.timezoneId
        INNER JOIN catalogs c ON c.shopId = s.id
        WHERE s.id = ?;
    """
    cursor.execute(query, (shop_id,))
    return cursor.fetchone()


def get_shop_parameters(shop_id):
    console(LogLevel.INFO, "Récupération des paramètres du shop")
    try:
        with connect_database(DATABASE) as conn:
            cursor = conn.cursor()
            result = retry_operation(fetch_shop_parameters, cursor, shop_id)

            if result:
                parameters = {
                    "timezone": result[0],
                    "token": result[1],
                    "email": result[2],
                    "catalogId": result[3],
                }
            else:
                parameters = {
                    "timezone": None,
                    "token": None,
                    "email": None,
                    "catalogId": None,
                }
    except sqlite3.Error as e:
        console(LogLevel.ERROR, f"Erreur lors de la récupération des paramètres du shop : {e}")
        return None

    console(LogLevel.INFO, f"parameters: {parameters}")
    return parameters


def fetch_shop_timezone(cursor, shop_id):
    query = """
        SELECT t.label
        FROM shopParameters sp
        INNER JOIN timezones t ON t.id = sp.timezoneId
        WHERE sp.shopId = ?;
    """
    cursor.execute(query, (shop_id,))
    return cursor.fetchone()


def get_shop_timezone(shop_id):
    console(LogLevel.INFO, f"Récupération de la timezone du shop {shop_id}")
    try:
        with connect_database(DATABASE) as conn:
            cursor = conn.cursor()
            result = retry_operation(fetch_shop_timezone, cursor, shop_id)

            if result:
                timezone_label = result[0]
                console(LogLevel.INFO, f"Timezone : {timezone_label}")
                return timezone_label
            console(LogLevel.WARN, f"Aucune timezone trouvée pour shopId {shop_id}")
            return None
    except sqlite3.Error as e:
        console(LogLevel.ERROR, f"Erreur lors de la récupération de la timezone : {e}")
        return None


def fetch_catalog_id(cursor, shop_id):
    query = """
        SELECT c.id
        FROM catalogs c
        WHERE c.shopId = ?;
    """
    cursor.execute(query, (shop_id,))
    return cursor.fetchone()


def get_shop_catalog(shop_id):
    console(LogLevel.INFO, f"Récupération du catalogId du shop {shop_id}")
    try:
        with connect_database(DATABASE) as conn:
            cursor = conn.cursor()
            result = retry_operation(fetch_catalog_id, cursor, shop_id)

            if result:
                catalog_id = result[0]
                console(LogLevel.INFO, f"CatalogId : {catalog_id}")
                return catalog_id
            console(LogLevel.WARN, f"Aucun catalogue trouvé pour shopId {shop_id}")
            return None
    except sqlite3.Error as e:
        console(LogLevel.ERROR, f"Erreur lors de la récupération du catalogId : {e}")
        return None
