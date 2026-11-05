from projects.seller_workspace.core.database import connect_database
import sqlite3
import threading
import time
from threading import Lock

from projects.seller_workspace.core.database import DATABASE
from projects.seller_workspace.core.logging import LogLevel, console

BATCH_SIZE = 1000
INSERT_TRACKING_QUERY = 1
UPDATE_TRACKING_QUERY = 2
UPDATE_PRODUCT_QUERY = 3
TOUCH_PRODUCT_UPDATED = "touch_product_updated"
PRESERVE_TITLE_SENTINELS = frozenset({"AMAZON_NOT_FOUND"})

database_lock = Lock()


def memory_to_database(type, data, retry_attempts=10, retry_delay=2):
    if not data:
        console(LogLevel.INFO, f"No valid data to process for type: {type}", False)
        return

    conn = None
    with database_lock:
        for attempt in range(retry_attempts):
            try:
                conn = connect_database(DATABASE)
                cursor = conn.cursor()
                console(LogLevel.INFO, f"Attempt {attempt + 1} of {retry_attempts} for type: {type}", False)
                if type == INSERT_TRACKING_QUERY:
                    console(LogLevel.INFO, f"Inserting tracking data: {data}")
                    cursor.executemany("INSERT INTO trackings (productId, available) VALUES (?, ?);", data)
                elif type == UPDATE_TRACKING_QUERY:
                    console(LogLevel.INFO, f"Updating tracking data: {data}")
                    cursor.executemany(
                        "UPDATE trackings SET updated = ? WHERE id = (SELECT id FROM trackings WHERE productId = ? ORDER BY id DESC LIMIT 1);",
                        data,
                    )
                elif type == UPDATE_PRODUCT_QUERY:
                    console(LogLevel.INFO, f"Updating product data: {data}")
                    touch_data = [(item[1], item[2]) for item in data if item and item[0] == TOUCH_PRODUCT_UPDATED]
                    full_data = [item for item in data if not item or item[0] != TOUCH_PRODUCT_UPDATED]
                    full_data = [
                        (p, 0 if o == 0 else q, int(t in PRESERVE_TITLE_SENTINELS), t, o, u, i)
                        for (p, q, t, o, u, i) in full_data
                    ]

                    for p, q, _preserve_title, t, o, u, i in full_data:
                        if o == 0 and q != 0:
                            console(LogLevel.WARN, f"Product {i}: offline but quantity={q} (forced to 0)", True)

                    if full_data:
                        product_rows = [
                            (price, price, quantity, preserve_title, title, online, updated, product_id)
                            for price, quantity, preserve_title, title, online, updated, product_id in full_data
                        ]
                        cursor.executemany(
                            """
                            UPDATE products
                            SET price = CASE WHEN ? > 0 THEN ? ELSE price END,
                                quantity = ?,
                                title = CASE WHEN ? THEN title ELSE ? END,
                                online = ?,
                                updated = ?
                            WHERE id = ?;
                            """,
                            product_rows,
                        )

                    if touch_data:
                        cursor.executemany(
                            "UPDATE products SET updated = ? WHERE id = ?;",
                            touch_data,
                        )

                    console(LogLevel.INFO, f"Updated {len(full_data)} products (full update including title).")
                    console(LogLevel.INFO, f"Touched update date for {len(touch_data)} products.")

                conn.commit()
                console(LogLevel.INFO, f"Transaction committed successfully for type: {type}")

                if type == UPDATE_PRODUCT_QUERY:
                    console(LogLevel.INFO, "Products successfully updated in database.")

                break
            except sqlite3.OperationalError as e:
                if "database is locked" in str(e):
                    console(LogLevel.ERROR, f"Database is locked, retrying in {retry_delay} seconds...")
                    time.sleep(retry_delay)
                else:
                    console(LogLevel.ERROR, f"OperationalError: {e}")
                    if conn:
                        conn.rollback()
                    break
            except Exception as e:
                if conn:
                    conn.rollback()
                    console(LogLevel.ERROR, f"Transaction rolled back due to error: {e}")
                else:
                    console(LogLevel.ERROR, f"Error (no connection): {e}")
                break
            finally:
                if conn:
                    conn.close()
                    console(LogLevel.INFO, "Database connection closed.")
        else:
            console(LogLevel.ERROR, f"Max retry attempts reached. Operation failed for type: {type}")


def process_insert_tracking(insert_tracking_queue):
    console(LogLevel.INFO, "Starting")
    _process_queue(
        insert_tracking_queue,
        INSERT_TRACKING_QUERY,
        "process_insert_tracking] No more items, processing remaining batch data",
    )


def process_update_tracking(update_tracking_queue):
    console(LogLevel.INFO, "Starting")
    _process_queue(update_tracking_queue, UPDATE_TRACKING_QUERY, "No more items, processing remaining batch data")


def process_update_product(update_product_queue):
    console(LogLevel.INFO, "Starting process_update_product")
    _process_queue(update_product_queue, UPDATE_PRODUCT_QUERY, "No more items, processing remaining batch data")


def _process_queue(queue, query_type, done_message):
    batch_data = []
    try:
        while True:
            item = queue.get()
            if item is None:
                console(LogLevel.INFO, done_message, False)
                if batch_data:
                    memory_to_database(query_type, batch_data)
                    batch_data = []
                console(LogLevel.DEBUG, f"{threading.current_thread().name} Task done", False)
                queue.task_done()
                break
            console(LogLevel.INFO, f"Retrieved item: {item}", False)
            batch_data.append(item)
            if len(batch_data) >= BATCH_SIZE:
                memory_to_database(query_type, batch_data)
                batch_data = []
            console(LogLevel.DEBUG, "Task done", False)
            queue.task_done()
    except Exception as e:
        console(LogLevel.ERROR, f"Error: {e}")
        console(LogLevel.DEBUG, "Task done", False)
        queue.task_done()
    console(LogLevel.INFO, "Exiting", False)
