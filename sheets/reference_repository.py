from decimal import Decimal

from projects.seller_workspace.core.database import DATABASE, connect_database, sqlite3
from projects.seller_workspace.core.logging import LogLevel, console, log_activity
from projects.seller_workspace.core.retry import retry_operation
from projects.seller_workspace.shop.billing import calculate_monthly_ttc

VAT_RATE = Decimal("0.20")


def fetch_proposed_domains_operation():
    with connect_database(DATABASE) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT domain FROM platforms WHERE proposed = 1;")
        return [row[0] for row in cursor.fetchall()]


def fetch_tracked_domains_operation():
    with connect_database(DATABASE) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT domain FROM platforms WHERE tracked = 1;")
        return [row[0] for row in cursor.fetchall()]


def fetch_buyer_countries_operation():
    with connect_database(DATABASE) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT label FROM buyerCountries;")
        return [row[0] for row in cursor.fetchall()]


def fetch_timezones_operation():
    with connect_database(DATABASE) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT label FROM timezones;")
        return [row[0] for row in cursor.fetchall()]


def fetch_product_id_operation(reference):
    with connect_database(DATABASE) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT id FROM products WHERE reference = ?", (reference,))
        row = cursor.fetchone()
        return int(row[0]) if row and row[0] is not None else None


def fetch_shop_price(shop_id):
    with connect_database(DATABASE) as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT COUNT(*)
            FROM listings l
            WHERE l.shopId = ?
            """,
            (shop_id,),
        )
        row = cursor.fetchone()
        if not row:
            return None
        listing_count = int(row[0] or 0)
        if listing_count <= 200:
            plan_limit = 200
        elif listing_count <= 400:
            plan_limit = 400
        elif listing_count <= 600:
            plan_limit = 600
        elif listing_count <= 800:
            plan_limit = 800
        else:
            plan_limit = 1000
        return (calculate_monthly_ttc(plan_limit, "GBP"),)


def get_proposed_platform_domains():
    try:
        return retry_operation(fetch_proposed_domains_operation)
    except Exception as e:
        console(LogLevel.ERROR, f"Erreur récupération domaines proposés: {e}")
        return []


def get_tracked_platform_domains():
    try:
        return retry_operation(fetch_tracked_domains_operation)
    except Exception as e:
        console(LogLevel.ERROR, f"Erreur récupération domaines trackés: {e}")
        return []


def get_buyer_countries():
    try:
        return retry_operation(fetch_buyer_countries_operation)
    except Exception as e:
        console(LogLevel.ERROR, f"Erreur récupération buyerCountries: {e}")
        return []


def get_timezones():
    try:
        return retry_operation(fetch_timezones_operation)
    except Exception as e:
        console(LogLevel.ERROR, f"Erreur récupération timezones: {e}")
        return []


def get_product_id_by_reference(reference):
    try:
        return retry_operation(fetch_product_id_operation, reference)
    except Exception as e:
        console(LogLevel.ERROR, f"Erreur récupération product_id ({reference}): {e}")
        return None


def get_shop_price(shop_id):
    try:
        result = retry_operation(fetch_shop_price, int(shop_id))
        if not result:
            return "-"
        return result[0]
    except sqlite3.Error as e:
        log_activity(f"[ERROR] [get_shop_price] sqlite error for shop {shop_id}: {e}")
        return "-"
    except Exception as e:
        console(LogLevel.ERROR, f"Erreur récupération prix shop {shop_id}: {e}")
        return "-"


def fetch_shop_billing_label(shop_id):
    amount = get_shop_price(shop_id)
    if amount == "-":
        return "-"
    return f"{Decimal(str(amount)).quantize(Decimal('0.01'))} GBP"


def get_shop_price_label(shop_id):
    return fetch_shop_billing_label(shop_id)
