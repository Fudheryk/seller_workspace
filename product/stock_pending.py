from projects.seller_workspace.core.database import DATABASE, connect_database, sqlite3
from projects.seller_workspace.core.logging import LogLevel, console
from projects.seller_workspace.core.retry import retry_operation


def update_stock_for_shop(cursor, data_to_update):
    query = "UPDATE listings SET stockPending = 0 WHERE productId = ? AND shopId = ?"
    cursor.executemany(query, data_to_update)


def update_stock_pending(data):
    console(LogLevel.INFO, "Updating stock pending")
    shop_id = data["shopId"]
    listings = data["available_products"]
    data_to_update = [(listing["id"], shop_id) for listing in listings]

    try:
        with connect_database(DATABASE) as conn:
            cursor = conn.cursor()
            retry_operation(update_stock_for_shop, cursor, data_to_update)
            console(LogLevel.INFO, f"stockPending field updated for the shop #{shop_id}")
            return True
    except Exception as e:
        console(LogLevel.ERROR, f"Error while updating stockPending field for the shop #{shop_id}: {e}")
        return False
