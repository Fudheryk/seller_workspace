from __future__ import annotations

import time
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path

from projects.seller_workspace.core.database import DATABASE, connect_database, sqlite3
from projects.seller_workspace.services.ebay.client import EbayClient, EbayConfigurationError
from projects.seller_workspace.services.ebay.config import load_ebay_config
from projects.seller_workspace.services.ebay.exchange_rates import EurReferenceRates, get_eur_reference_rates
from projects.seller_workspace.services.ebay.listing.models import ListingContractError

MIN_GUARD_AMOUNT = Decimal("500")
# Previous releases capped the UI and server at this amount. It remains only
# as a migration marker so already-clamped shops can return to eBay's real cap.
LEGACY_MAX_GUARD_AMOUNT = Decimal("100000")
USAGE_FRESH_SECONDS = 15 * 60

SELLING_LIMIT_SCHEMA = """
CREATE TABLE IF NOT EXISTS ebayShopSellingLimits (
    shopId INTEGER PRIMARY KEY,
    guardAmount TEXT NOT NULL DEFAULT '500',
    guardCurrency TEXT NOT NULL DEFAULT 'GBP',
    guardUserConfigured INTEGER NOT NULL DEFAULT 0,
    ebayAmount TEXT,
    ebayCurrency TEXT,
    ebayQuantity INTEGER,
    amountRemaining TEXT,
    quantityRemaining INTEGER,
    fetchedAt INTEGER,
    usageFetchedAt INTEGER,
    lastError TEXT,
    usageLastError TEXT,
    updated INTEGER NOT NULL DEFAULT (strftime('%s','now'))
);
"""


def initialize_selling_limit_schema(database: str | Path = DATABASE) -> None:
    with connect_database(database) as conn:
        columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(ebayShopSellingLimits)").fetchall()}
        if columns and "guardAmountGbp" in columns:
            conn.execute("ALTER TABLE ebayShopSellingLimits RENAME TO ebayShopSellingLimitsOld")
            conn.executescript(SELLING_LIMIT_SCHEMA)
            conn.execute(
                """INSERT INTO ebayShopSellingLimits (
                       shopId, guardAmount, guardCurrency, guardUserConfigured,
                       ebayAmount, ebayCurrency, ebayQuantity, fetchedAt, lastError, updated
                   )
                   SELECT shopId, guardAmountGbp, COALESCE(ebayCurrency, 'GBP'),
                          guardUserConfigured, ebayAmount, ebayCurrency, ebayQuantity,
                          fetchedAt, lastError, updated
                   FROM ebayShopSellingLimitsOld"""
            )
            conn.execute("DROP TABLE ebayShopSellingLimitsOld")
        else:
            conn.executescript(SELLING_LIMIT_SCHEMA)


def _decimal(value: object, label: str) -> Decimal:
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ListingContractError(f"{label} must be a valid amount") from exc
    if not parsed.is_finite():
        raise ListingContractError(f"{label} must be a valid amount")
    return parsed


def convert_currency(amount: object, source_currency: object, target_currency: str, rates: EurReferenceRates | None) -> Decimal | None:
    value = _decimal(amount, "amount")
    source = str(source_currency or "").strip().upper()
    target = str(target_currency or "").strip().upper()
    if source == target:
        return value
    if rates is None:
        return None
    source_rate = rates.rates_per_eur.get(source)
    target_rate = rates.rates_per_eur.get(target)
    if not source_rate or not target_rate:
        return None
    return (value / source_rate * target_rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _stored_row(shop_id: int, database: str | Path):
    initialize_selling_limit_schema(database)
    with connect_database(database) as conn:
        conn.execute("INSERT OR IGNORE INTO ebayShopSellingLimits (shopId) VALUES (?)", (int(shop_id),))
        return conn.execute(
            """SELECT guardAmount, guardCurrency, guardUserConfigured,
                      ebayAmount, ebayCurrency, ebayQuantity, amountRemaining,
                      quantityRemaining, fetchedAt, usageFetchedAt, lastError, usageLastError
               FROM ebayShopSellingLimits WHERE shopId=?""",
            (int(shop_id),),
        ).fetchone()


def selling_limit_guard_is_initialized(database: str | Path = DATABASE) -> bool:
    try:
        with connect_database(database) as conn:
            return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ebayShopSellingLimits'").fetchone() is not None
    except sqlite3.OperationalError:
        return False


def save_selling_limit_guard(shop_id: int, amount_value: object, currency: object | None = None, *, database: str | Path = DATABASE) -> Decimal:
    amount = _decimal(amount_value, "selling limit guard")
    row = _stored_row(shop_id, database)
    account_currency = str(row[4] or row[1] or "GBP").upper()
    requested_currency = str(currency or account_currency).strip().upper()
    if requested_currency != account_currency:
        raise ListingContractError("selling limit guard currency must match the eBay account currency")
    # Before the first successful API refresh, do not invent an account cap:
    # the only safe upper bound is the currently stored guard (500 for a new shop).
    upper_bound = Decimal(str(row[3] if row[3] not in {None, ""} else row[0]))
    if amount < MIN_GUARD_AMOUNT or amount > upper_bound:
        raise ListingContractError(f"selling limit guard must be between 500 and {upper_bound:f} {account_currency}")
    with connect_database(database) as conn:
        conn.execute(
            """UPDATE ebayShopSellingLimits SET guardAmount=?, guardCurrency=?,
                   guardUserConfigured=1, updated=? WHERE shopId=?""",
            (format(amount, "f"), account_currency, int(time.time()), int(shop_id)),
        )
    return amount


def _build_trading_client(shop_id: int, database: str | Path):
    from projects.seller_workspace.services.ebay.accounts import get_shop_connection, get_valid_access_token

    connection = get_shop_connection(shop_id, database=str(database))
    if connection is None:
        raise EbayConfigurationError(f"No connected eBay account for shop {shop_id}")
    with connect_database(database) as conn:
        site_row = conn.execute(
            "SELECT siteId FROM shopEbayAccounts WHERE shopId=?", (int(shop_id),)
        ).fetchone()
    if site_row is None:
        raise EbayConfigurationError(f"No eBay site is configured for shop {shop_id}")

    def token_provider(force_refresh: bool = False):
        return get_valid_access_token(shop_id, force_refresh=force_refresh, database=str(database))

    return EbayClient(load_ebay_config(shop_id, int(site_row[0])), token_provider=token_provider)


def refresh_ebay_selling_limit(
    shop_id: int, *, database: str | Path = DATABASE, client=None,
    trading_client=None, rates: EurReferenceRates | None = None, force: bool = False,
) -> dict:
    row = _stored_row(shop_id, database)
    now = int(time.time())
    if (not force and row[8] and row[9] and int(row[8]) >= now - USAGE_FRESH_SECONDS
            and int(row[9]) >= now - USAGE_FRESH_SECONDS and not row[10] and not row[11]):
        return get_selling_limit_settings(shop_id, database=database, rates=rates)

    limit_error = usage_error = None
    amount = currency = quantity = None
    remaining_amount = remaining_currency = remaining_quantity = None
    production_clients = client is None and trading_client is None
    try:
        if client is None:
            from projects.seller_workspace.services.ebay.listing.readiness import build_shop_rest_client
            client = build_shop_rest_client(shop_id, database=str(database))
        payload = client.get_json("/sell/account/v1/privilege/")
        selling_limit = payload.get("sellingLimit") or {}
        amount_payload = selling_limit.get("amount") or {}
        amount = _decimal(amount_payload.get("value"), "eBay selling limit")
        currency = str(amount_payload.get("currency") or "").strip().upper()
        if not currency:
            raise ListingContractError("eBay selling limit currency is missing")
        quantity = int(selling_limit["quantity"]) if selling_limit.get("quantity") is not None else None
    except Exception as exc:
        limit_error = str(exc)[:1000]

    try:
        if trading_client is None and production_clients:
            trading_client = _build_trading_client(shop_id, database)
        if trading_client is not None:
            summary = trading_client.get_selling_summary()
            remaining_amount = summary.amount_limit_remaining
            remaining_currency = summary.currency
            remaining_quantity = summary.quantity_limit_remaining
    except Exception as exc:
        usage_error = str(exc)[:1000]

    with connect_database(database) as conn:
        current = conn.execute(
            """SELECT guardAmount, guardCurrency, guardUserConfigured,
                      ebayAmount, ebayCurrency, ebayQuantity
               FROM ebayShopSellingLimits WHERE shopId=?""", (int(shop_id),)
        ).fetchone()
        if amount is not None and currency:
            upper_bound = amount
            guard_user_configured = bool(current[2])
            if guard_user_configured:
                guard = Decimal(str(current[0]))
                if str(current[1] or currency).upper() != currency:
                    reference = rates if rates is not None else get_eur_reference_rates()
                    guard = convert_currency(guard, current[1], currency, reference) or upper_bound * Decimal("0.95")
                elif guard == LEGACY_MAX_GUARD_AMOUNT and amount > LEGACY_MAX_GUARD_AMOUNT:
                    # This exact value was the former hard ceiling. Once eBay
                    # reports a larger real limit, restore the intended 95% default.
                    guard = upper_bound * Decimal("0.95")
                    guard_user_configured = False
            else:
                guard = amount * Decimal("0.95")
            guard = max(MIN_GUARD_AMOUNT, min(guard.quantize(Decimal("1")), upper_bound))
            conn.execute(
                """UPDATE ebayShopSellingLimits SET guardAmount=?, guardCurrency=?, guardUserConfigured=?,
                       ebayAmount=?, ebayCurrency=?, ebayQuantity=?, fetchedAt=?,
                       lastError=NULL, updated=? WHERE shopId=?""",
                (format(guard, "f"), currency, int(guard_user_configured), format(amount, "f"), currency,
                 quantity, now, now, int(shop_id)),
            )
        elif limit_error:
            conn.execute("UPDATE ebayShopSellingLimits SET lastError=?, updated=? WHERE shopId=?", (limit_error, now, int(shop_id)))

        if remaining_amount is not None:
            target_currency = currency or str(current[4] or current[1] or remaining_currency).upper()
            if remaining_currency and remaining_currency != target_currency:
                reference = rates if rates is not None else get_eur_reference_rates()
                remaining_amount = convert_currency(remaining_amount, remaining_currency, target_currency, reference)
            if remaining_amount is None:
                usage_error = f"no exchange rate is available for {remaining_currency}/{target_currency}"
            else:
                conn.execute(
                    """UPDATE ebayShopSellingLimits SET amountRemaining=?, quantityRemaining=?,
                           usageFetchedAt=?, usageLastError=NULL, updated=? WHERE shopId=?""",
                    (format(remaining_amount, "f"), remaining_quantity, now, now, int(shop_id)),
                )
        if usage_error:
            conn.execute("UPDATE ebayShopSellingLimits SET usageLastError=?, updated=? WHERE shopId=?", (usage_error, now, int(shop_id)))
    return get_selling_limit_settings(shop_id, database=database, rates=rates)


def _catalog_exposure(shop_id: int, database: str | Path, target_currency: str, rates: EurReferenceRates | None) -> Decimal | None:
    try:
        with connect_database(database) as conn:
            rows = conn.execute(
                """SELECT currentPrice, currency, availableQuantity FROM ebayDiscoveredListings
                   WHERE shopId=? AND remoteState='active'""", (int(shop_id),)
            ).fetchall()
    except sqlite3.OperationalError:
        return Decimal("0")
    total = Decimal("0")
    for price, currency, quantity in rows:
        if price in {None, ""} or not quantity:
            continue
        converted = convert_currency(price, currency, target_currency, rates)
        if converted is None:
            return None
        total += converted * int(quantity)
    return total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def get_selling_limit_settings(shop_id: int, *, database: str | Path = DATABASE, rates: EurReferenceRates | None = None) -> dict:
    row = _stored_row(shop_id, database)
    currency = str(row[4] or row[1] or "GBP").upper()
    limit = Decimal(str(row[3])) if row[3] not in {None, ""} else None
    amount_remaining = Decimal(str(row[6])) if row[6] not in {None, ""} else None
    amount_used = max(Decimal("0"), limit - amount_remaining) if limit is not None and amount_remaining is not None else None
    quantity_limit = int(row[5]) if row[5] is not None else None
    quantity_remaining = int(row[7]) if row[7] is not None else None
    quantity_used = max(0, quantity_limit - quantity_remaining) if quantity_limit is not None and quantity_remaining is not None else None
    reference = rates if rates is not None else (get_eur_reference_rates() if row[8] else None)
    catalog_exposure = _catalog_exposure(shop_id, database, currency, reference)
    maximum = limit if limit is not None else max(MIN_GUARD_AMOUNT, Decimal(str(row[0])))
    return {
        "currency": currency,
        "guardAmount": format(Decimal(str(row[0])), "f"),
        "minimumAmount": format(MIN_GUARD_AMOUNT, "f"),
        "maximumAmount": format(maximum, "f"),
        "userConfigured": bool(row[2]),
        "ebayLimit": {"amount": format(limit, "f") if limit is not None else None,
                      "currency": currency, "quantity": quantity_limit,
                      "fetchedAt": row[8], "lastError": row[10]},
        "usage": {"amountUsed": format(amount_used, "f") if amount_used is not None else None,
                  "amountRemaining": format(amount_remaining, "f") if amount_remaining is not None else None,
                  "quantityUsed": quantity_used, "quantityRemaining": quantity_remaining,
                  "fetchedAt": row[9], "lastError": row[11],
                  "source": "ebay" if amount_used is not None or quantity_used is not None else None},
        "catalogExposureEstimate": format(catalog_exposure, "f") if catalog_exposure is not None else None,
    }


def _usage_baseline(shop_id: int, database: str | Path, rates) -> Decimal:
    settings = get_selling_limit_settings(shop_id, database=database, rates=rates)
    used = settings["usage"]["amountUsed"]
    if used is not None:
        return Decimal(used)
    estimate = settings["catalogExposureEstimate"]
    if estimate is None:
        raise EbayConfigurationError("Selling-limit guard cannot calculate current account usage")
    return Decimal(estimate)


def _fresh_settings(shop_id: int, database: str | Path, rates) -> dict:
    if rates is not None:
        return get_selling_limit_settings(shop_id, database=database, rates=rates)
    row = _stored_row(shop_id, database)
    now = int(time.time())
    if not row[8] or not row[9] or int(row[8]) < now - USAGE_FRESH_SECONDS or int(row[9]) < now - USAGE_FRESH_SECONDS:
        return refresh_ebay_selling_limit(shop_id, database=database)
    return get_selling_limit_settings(shop_id, database=database)


def assert_listing_updates_within_selling_limit(shop_id: int, rows, *, database: str | Path = DATABASE, rates: EurReferenceRates | None = None) -> None:
    updates = {str(row[1]): (int(row[2]), _decimal(row[3], "listing price")) for row in rows}
    if not updates:
        return
    settings = _fresh_settings(shop_id, database, rates)
    currency = settings["currency"]
    reference = rates if rates is not None else get_eur_reference_rates()
    if reference is None:
        raise EbayConfigurationError(f"Selling-limit guard cannot convert listing currencies to {currency}")
    current = _usage_baseline(shop_id, database, reference)
    projected = current
    placeholders = ",".join("?" for _ in updates)
    with connect_database(database) as conn:
        current_rows = conn.execute(
            f"""SELECT CAST(ebayId AS TEXT), currentPrice, currency, availableQuantity
                FROM ebayDiscoveredListings WHERE shopId=? AND CAST(ebayId AS TEXT) IN ({placeholders})""",
            (int(shop_id), *updates),
        ).fetchall()
    current_by_id = {str(value[0]): value[1:] for value in current_rows}
    for item_id, (quantity, price) in updates.items():
        existing = current_by_id.get(item_id)
        if existing is None:
            raise EbayConfigurationError(f"Selling-limit guard has no marketplace currency for {item_id}")
        old_price, listing_currency, old_quantity = existing
        old_value = convert_currency(old_price or 0, listing_currency, currency, reference)
        new_value = convert_currency(price, listing_currency, currency, reference)
        if old_value is None or new_value is None:
            raise EbayConfigurationError(f"Selling-limit guard cannot convert {listing_currency} to {currency}")
        projected += new_value * quantity - old_value * int(old_quantity or 0)
    guard = Decimal(settings["guardAmount"])
    if projected > guard and projected > current:
        raise EbayConfigurationError(f"Selling-limit guard blocked the update: projected {projected:.2f} {currency} exceeds {guard:.2f} {currency}")


def assert_new_listing_within_selling_limit(shop_id: int, quantity: int, price: object, currency: str, *, database: str | Path = DATABASE, rates: EurReferenceRates | None = None) -> None:
    if int(quantity) <= 0:
        return
    settings = _fresh_settings(shop_id, database, rates)
    account_currency = settings["currency"]
    reference = rates if rates is not None else get_eur_reference_rates()
    converted = convert_currency(price, currency, account_currency, reference)
    current = _usage_baseline(shop_id, database, reference)
    if converted is None:
        raise EbayConfigurationError("Selling-limit guard cannot calculate projected account usage")
    guard = Decimal(settings["guardAmount"])
    projected = current + converted * int(quantity)
    if projected > guard:
        raise EbayConfigurationError(f"Selling-limit guard blocked publication: projected {projected:.2f} {account_currency} exceeds {guard:.2f} {account_currency}")
