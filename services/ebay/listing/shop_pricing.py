from __future__ import annotations
from projects.seller_workspace.core.database import connect_database

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path

from projects.seller_workspace.core.database import DATABASE, sqlite3
from projects.seller_workspace.services.ebay.listing.models import ListingContractError
from projects.seller_workspace.services.ebay.listing.schema import SHOP_PRICING_SCHEMA


DEFAULT_PRICING_MODES = frozenset({"percent", "amount", "managed"})


@dataclass(frozen=True)
class ShopListingPricing:
    shop_id: int
    default_margin: Decimal
    currency_code: str
    synced_at: int
    updated: int
    default_pricing_mode: str = "percent"
    default_amount: Decimal | None = None


def normalize_margin(value: object) -> Decimal:
    try:
        margin = Decimal(str(value).strip().replace(",", "."))
    except (InvalidOperation, ValueError) as exc:
        raise ListingContractError("shop default margin must be a decimal number") from exc
    if not margin.is_finite() or margin <= 1:
        raise ListingContractError("shop default margin must be greater than 1")
    return margin


def normalize_currency_code(value: object) -> str:
    currency = str(value).strip().upper()
    if not re.fullmatch(r"[A-Z]{3}", currency):
        raise ListingContractError("shop currency must be a three-letter ISO code")
    return currency


def normalize_pricing_mode(value: object) -> str:
    mode = str(value or "percent").strip().lower()
    if mode in {"fixe", "fixed", "euro", "€"}:
        mode = "amount"
    if mode not in DEFAULT_PRICING_MODES:
        raise ListingContractError("default price rule must be percentage, fixed or managed")
    return mode


def normalize_default_amount(value: object) -> Decimal:
    try:
        amount = Decimal(str(value).strip().replace(",", "."))
    except (InvalidOperation, ValueError) as exc:
        raise ListingContractError("fixed euro markup must be a decimal number") from exc
    if not amount.is_finite() or amount <= 0:
        raise ListingContractError("fixed euro markup must be greater than 0")
    return amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def ensure_shop_pricing_schema(database: str | Path = DATABASE) -> None:
    with connect_database(database) as conn:
        conn.executescript(SHOP_PRICING_SCHEMA)
        columns = {
            str(row[1]) for row in conn.execute("PRAGMA table_info(ebayListingShopPricing)")
        }
        if "defaultPricingMode" not in columns:
            conn.execute(
                "ALTER TABLE ebayListingShopPricing "
                "ADD COLUMN defaultPricingMode TEXT NOT NULL DEFAULT 'percent'"
            )
        if "defaultAmount" not in columns:
            conn.execute("ALTER TABLE ebayListingShopPricing ADD COLUMN defaultAmount TEXT")


def calculate_shop_listing_price(source_price: object, default_margin: object) -> Decimal:
    try:
        price = Decimal(str(source_price).strip().replace(",", "."))
    except (InvalidOperation, ValueError) as exc:
        raise ListingContractError("source price must be a decimal number") from exc
    if not price.is_finite() or price <= 0:
        raise ListingContractError("source price must be greater than zero")
    return (price * normalize_margin(default_margin)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def calculate_shop_selling_price(source_price: object, pricing: ShopListingPricing) -> Decimal:
    """Selling price from the shop default rule. Managed prices need profit settings."""

    mode = normalize_pricing_mode(pricing.default_pricing_mode)
    if mode == "managed":
        raise ListingContractError("managed selling price requires shop profit settings")
    if mode == "amount":
        if pricing.default_amount is None:
            raise ListingContractError("fixed euro markup is not configured")
        try:
            price = Decimal(str(source_price).strip().replace(",", "."))
        except (InvalidOperation, ValueError) as exc:
            raise ListingContractError("source price must be a decimal number") from exc
        if not price.is_finite() or price <= 0:
            raise ListingContractError("source price must be greater than zero")
        return (price + pricing.default_amount).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return calculate_shop_listing_price(source_price, pricing.default_margin)


def upsert_shop_listing_pricing(
    shop_id: int,
    default_margin: object,
    currency_code: object,
    *,
    default_pricing_mode: object = "percent",
    default_amount: object | None = None,
    database: str | Path = DATABASE,
) -> ShopListingPricing:
    if shop_id <= 0:
        raise ListingContractError("shop_id must be greater than zero")
    margin = normalize_margin(default_margin)
    currency = normalize_currency_code(currency_code)
    mode = normalize_pricing_mode(default_pricing_mode)
    amount = None
    if mode == "amount":
        amount = normalize_default_amount(default_amount)
    elif default_amount not in {None, ""}:
        amount = normalize_default_amount(default_amount)
    ensure_shop_pricing_schema(database)
    with connect_database(database) as conn:
        conn.execute(
            """
            INSERT INTO ebayListingShopPricing
                (shopId, defaultMargin, currencyCode, defaultPricingMode, defaultAmount)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(shopId) DO UPDATE SET
                defaultMargin = excluded.defaultMargin,
                currencyCode = excluded.currencyCode,
                defaultPricingMode = excluded.defaultPricingMode,
                defaultAmount = excluded.defaultAmount,
                syncedAt = strftime('%s', 'now'),
                updated = strftime('%s', 'now')
            """,
            (
                shop_id,
                format(margin, "f"),
                currency,
                mode,
                format(amount, "f") if amount is not None else None,
            ),
        )
    pricing = get_shop_listing_pricing(shop_id, database=database)
    if pricing is None:
        raise ListingContractError("unable to reload shop listing pricing")
    return pricing


def get_shop_listing_pricing(
    shop_id: int,
    *,
    database: str | Path = DATABASE,
) -> ShopListingPricing | None:
    try:
        ensure_shop_pricing_schema(database)
        with connect_database(database) as conn:
            row = conn.execute(
                """
                SELECT shopId, defaultMargin, currencyCode, syncedAt, updated,
                       defaultPricingMode, defaultAmount
                FROM ebayListingShopPricing WHERE shopId = ?
                """,
                (shop_id,),
            ).fetchone()
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc).lower():
            raise ListingContractError(
                "shop pricing schema is missing; run projects/seller_workspace/scripts/maintenance/init_ebay_listing_schema.py"
            ) from exc
        raise
    if not row:
        return None
    amount = None
    if row[6] not in {None, ""}:
        amount = normalize_default_amount(row[6])
    return ShopListingPricing(
        shop_id=int(row[0]),
        default_margin=normalize_margin(row[1]),
        currency_code=normalize_currency_code(row[2]),
        synced_at=int(row[3]),
        updated=int(row[4]),
        default_pricing_mode=normalize_pricing_mode(row[5] if len(row) > 5 else "percent"),
        default_amount=amount,
    )
