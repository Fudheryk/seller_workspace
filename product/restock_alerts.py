from projects.seller_workspace.core.database import DATABASE, connect_database, sqlite3
from projects.seller_workspace.core.logging import LogLevel, console
from projects.seller_workspace.core.retry import retry_operation
from projects.seller_workspace.core.url_utils import get_content_after_domain
from projects.seller_workspace.product.runner import scrap_products
from projects.seller_workspace.product.selection_repository import STOCK_PENDING_SCRAP, fetch_stock_pending_products
from projects.seller_workspace.product.stock_pending import update_stock_pending
from projects.seller_workspace.services.email import send_email
from projects.seller_workspace.services.ebay.activity import record_activity_event

SUBJECT = "Produit(s) de nouveau disponible(s)"


def generate_alert_restock_body(products):
    body = "<html>Produit(s) de nouveau disponible(s) :<br><ul>"
    for product in products:
        label = get_content_after_domain(product["url"])
        body += (
            f"<li><a href='{product['url']}'>{label}</a> "
            f"<span style='color: #888888;'>moy. : {product['avg_avail']} j., "
            f"ind. : {product['idx_avail']}, ID : {product['ebayId']}</span></li>"
        )
    body += "</ul></html>"
    return body


def fetch_available_products_operation(cursor):
    query = """
    SELECT
        id,
        url,
        last_tracking_time,
        avg_avail,
        idx_avail,
        avg_unavail,
        idx_unavail
    FROM
        products_stockPending_available;
    """
    cursor.execute(query)
    return cursor.fetchall()


def get_available_products():
    available_products = []
    conn = None
    try:
        conn = connect_database(DATABASE)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()

        rows = retry_operation(fetch_available_products_operation, cursor)
        row_number = len(rows) if rows is not None else 0

        console(LogLevel.INFO, f"{row_number} produits disponibles trouves.", False)

        if rows is not None:
            available_products = [
                {
                    "id": row["id"],
                    "url": row["url"],
                    "avg_avail": row["avg_avail"],
                    "idx_avail": row["idx_avail"],
                    "avg_unavail": row["avg_unavail"],
                    "idx_unavail": row["idx_unavail"],
                }
                for row in rows
            ]

    except Exception as e:
        console(LogLevel.ERROR, f"Error while retrieving available products: {e}")
    finally:
        if conn:
            conn.close()

    return available_products


def fetch_shops_with_stock_pending_operation(cursor):
    query = """
            SELECT DISTINCT sf.shopId
            FROM shopFeatures sf
            INNER JOIN listings l ON l.shopId = sf.shopId AND l.stockPending = 1
            WHERE sf.shopId IN (
                SELECT sf1.shopId
                FROM shopFeatures sf1
                INNER JOIN features f1 ON f1.id = sf1.featureId
                WHERE f1.functionName = 'access'
            ) AND sf.shopId IN (
                SELECT sf2.shopId
                FROM shopFeatures sf2
                INNER JOIN features f2 ON f2.id = sf2.featureId
                WHERE f2.functionName = 'alertRestock'
            )
            AND sf.start <= strftime('%s', 'now')
            AND sf.end >= strftime('%s', 'now');
            """
    cursor.execute(query)
    return cursor.fetchall()


def get_shops_with_stock_pending():
    shops = []
    conn = None
    try:
        conn = connect_database(DATABASE)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()

        rows = retry_operation(fetch_shops_with_stock_pending_operation, cursor)
        row_number = len(rows) if rows is not None else 0

        console(LogLevel.INFO, f"{row_number} boutiques trouvees avec un stock en attente", False)

        if rows is not None:
            shops = [{"shopId": row["shopId"]} for row in rows]

    except Exception as e:
        console(LogLevel.ERROR, f"Error while getting active shop with stock pending: {e}")
    finally:
        if conn:
            conn.close()

    return shops


def fetch_stock_pending_by_shop_operation(cursor, shop_id, available_ids):
    placeholders = ", ".join("?" for _ in available_ids)
    query = f"""
            SELECT p.id, p.url, p.title, pad.avg_avail, pad.idx_avail, l.ebayId
            FROM products p
            INNER JOIN products_average_durations pad ON pad.id = p.id
            INNER JOIN listings l ON l.productId = p.id
            WHERE l.shopId = ? AND l.stockPending = 1 AND p.id IN ({placeholders});
           """
    cursor.execute(query, (shop_id, *available_ids))
    return cursor.fetchall()


def get_stock_pending_by_shop(shop_id, available_products):
    stock_pendings = []
    conn = None
    try:
        conn = connect_database(DATABASE)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        available_ids = [product["id"] for product in available_products]

        if available_ids:
            rows = retry_operation(fetch_stock_pending_by_shop_operation, cursor, shop_id, available_ids)
            row_number = len(rows) if rows is not None else 0
            console(LogLevel.INFO, f"{row_number} stock pendings trouves pour la boutique {shop_id}.", False)
            if rows is not None:
                stock_pendings = rows
        else:
            console(LogLevel.INFO, "No available products to filter.", False)

    except Exception as e:
        console(LogLevel.ERROR, f"Error while getting stock pending by shop: {e}")
    finally:
        if conn:
            conn.close()

    return stock_pendings


def notify_restocked_products(available_products):
    shops = get_shops_with_stock_pending()
    for shop in shops:
        shop_id = shop["shopId"]
        stock_pendings = get_stock_pending_by_shop(shop_id, available_products)
        if not stock_pendings:
            continue
        body = generate_alert_restock_body(stock_pendings)
        data = {
            "shopId": shop_id,
            "available_products": [{"id": int(row["id"])} for row in stock_pendings],
            "notified_products": [dict(row) for row in stock_pendings],
        }
        send_email(shop_id, SUBJECT, body, None, _complete_restock_notification, data)


def _complete_restock_notification(data):
    """Clear markers and audit only after SMTP confirms successful delivery."""
    if update_stock_pending(data) is not True:
        raise RuntimeError("restock email was sent but its alert marker could not be cleared")
    for product in data.get("notified_products", []):
        record_activity_event(
            int(data["shopId"]),
            "stock",
            "restock_email_sent",
            "Restock email sent",
            subject_type="ebay_listing",
            subject_id=str(product.get("ebayId") or ""),
            source="restock_alert",
            actor="system",
            before={"enabled": True},
            after={"enabled": False},
            details={"productId": product.get("id"), "sourceUrl": product.get("url")},
            database=DATABASE,
        )


def main():
    conn = None
    try:
        conn = connect_database(DATABASE)
        cursor = conn.cursor()
        stock_pending_products = fetch_stock_pending_products(cursor)

        scrap_products(None, STOCK_PENDING_SCRAP, False)

        if not stock_pending_products:
            console(LogLevel.INFO, "No product with stock pending", False)
            return 0

        available_products = get_available_products()
        if not available_products:
            console(LogLevel.INFO, "No restock found", False)
            return 0

        notify_restocked_products(available_products)
        return 0
    except Exception as e:
        console(LogLevel.ERROR, f"An unexpected error occurred: {e}")
        return 1
    finally:
        if conn:
            conn.close()
