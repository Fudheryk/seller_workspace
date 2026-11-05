from projects.seller_workspace.core.database import connect_database
from projects.seller_workspace.core.database import DATABASE, sqlite3
from projects.seller_workspace.core.logging import LogLevel, console
from projects.seller_workspace.core.retry import retry_operation


def fetch_products_operation(shop_id=None):
    conn = connect_database(DATABASE)
    cursor = conn.cursor()
    try:
        if shop_id is None:
            cursor.execute("SELECT id, reference, url FROM products")
            products = cursor.fetchall()
        else:
            query = """
                SELECT p.id, p.reference, p.url
                FROM products p
                JOIN catalogProduct cp ON p.id = cp.productId
                JOIN catalogs c ON cp.catalogId = c.id
                WHERE c.shopId = ?
            """
            cursor.execute(query, (shop_id,))
            products = cursor.fetchall()

        product_data = {}

        for product in products:
            product_id = product[0]
            reference = product[1]
            url = product[2]
            # Ajouter les clés et valeurs pour reference -> id et url -> reference
            product_data[reference] = product_id
            product_data[url] = reference

        return product_data

    finally:
        cursor.close()
        conn.close()


def get_products(shop_id=None):
    console(LogLevel.INFO, "Récupération du référentiel de produits", False)
    try:
        product_data = retry_operation(fetch_products_operation, shop_id)
        console(LogLevel.INFO, "Produits récupérés avec succès.", False)
        return product_data
    except Exception as e:
        console(LogLevel.ERROR, f"Erreur lors de la récupération des produits : {e}")
        return None
