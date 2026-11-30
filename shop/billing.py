from projects.seller_workspace.core.database import connect_database
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from projects.seller_workspace.core.database import DATABASE, sqlite3
from projects.seller_workspace.core.logging import LogLevel, console
from projects.seller_workspace.core.retry import retry_operation

GBP_MONTHLY_SUBSCRIPTION_HT = {
    200: Decimal("11"),
    400: Decimal("22"),
    600: Decimal("33"),
    800: Decimal("44"),
    1000: Decimal("55"),
    1200: Decimal("66"),
    1400: Decimal("77"),
    1600: Decimal("88"),
    1800: Decimal("99"),
}
GBP_CONVERSION_FEE_HT = Decimal("1")
VAT_RATE = Decimal("0.20")
DEFAULT_CURRENCY = "GBP"


@dataclass(frozen=True)
class BillableService:
    function_name: str
    label: str
    subscription_ht: Decimal
    conversion_fee_ht: Decimal
    amount_ttc: Decimal
    currency: str = DEFAULT_CURRENCY
    plan_limit: int | None = None
    start: int | None = None


def _money(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def access_subscription_ht(plan_limit: int, currency: str = DEFAULT_CURRENCY) -> Decimal:
    return GBP_MONTHLY_SUBSCRIPTION_HT[int(plan_limit)]


def conversion_fee_for_currency(currency: str) -> Decimal:
    return Decimal("0") if str(currency).upper() == "EUR" else GBP_CONVERSION_FEE_HT


def calculate_monthly_ttc(plan_limit: int, currency: str = DEFAULT_CURRENCY) -> Decimal:
    subscription_ht = GBP_MONTHLY_SUBSCRIPTION_HT[int(plan_limit)]
    conversion_fee_ht = conversion_fee_for_currency(currency)
    return _money((subscription_ht + conversion_fee_ht) * (Decimal("1") + VAT_RATE))


def fetch_shop_plan_limit(cursor, shop_id):
    cursor.execute(
        """
        SELECT count
        FROM listingCounters
        WHERE shopId = ?
        ORDER BY updated DESC, id DESC
        LIMIT 1
        """,
        (shop_id,),
    )
    row = cursor.fetchone()
    if row and row[0]:
        return int(row[0])

    cursor.execute(
        """
        SELECT p.max
        FROM prices p
        JOIN features f ON f.id = p.featureId AND f.functionName = 'access'
        INNER JOIN shopFeatures sf ON sf.featureId = p.featureId
            AND sf.shopId = ?
            AND sf.start <= strftime('%s', 'now')
            AND sf.end >= strftime('%s', 'now')
        WHERE p.max >= (
            SELECT COUNT(*)
            FROM listings l
            WHERE l.shopId = ?
        )
        ORDER BY p.max
        LIMIT 1
        """,
        (shop_id, shop_id),
    )
    row = cursor.fetchone()
    return int(row[0]) if row and row[0] else None


def get_shop_plan_limit(shop_id):
    try:
        with connect_database(DATABASE) as conn:
            return retry_operation(fetch_shop_plan_limit, conn.cursor(), shop_id)
    except Exception as e:
        console(LogLevel.ERROR, f"Erreur lors de la recuperation du forfait shop {shop_id}: {e}")
        return None


def get_shop_billing_label(shop_id, currency: str = DEFAULT_CURRENCY):
    plan_limit = get_shop_plan_limit(shop_id)
    if not plan_limit:
        return "-"
    return f"{calculate_monthly_ttc(plan_limit, currency):.2f} {currency}"
