from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from threading import Lock

from projects.seller_workspace.core.database import DATABASE, connect_database, sqlite3
from projects.seller_workspace.services.ebay.activity import record_activity_event
from projects.seller_workspace.services.ebay.listing.models import ListingContractError
from projects.seller_workspace.services.ebay.listing.shop_pricing import get_shop_listing_pricing
from projects.seller_workspace.services.ebay.listing_economics import (
    calculate_minimum_price,
    get_listing_advertising_rates,
    get_marketplace_profit_settings,
    get_shop_profit_settings,
)

PRICING_MODES = frozenset({"percent", "amount", "fixed"})
MIN_PERCENT = Decimal("0.1")
MAX_MULTIPLIER = Decimal("10")
MAX_PERCENT = (MAX_MULTIPLIER - 1) * 100
MONEY = Decimal("0.01")
PERCENT = Decimal("0.1")
_PRICING_SCHEMA_READY: set[str] = set()
_PRICING_SCHEMA_LOCK = Lock()


@dataclass(frozen=True)
class ListingMarkup:
    ebay_id: str
    mode: str
    value: Decimal
    cost: Decimal | None
    target_price: Decimal | None
    is_default: bool
    editable: bool
    managed: bool = False

    def to_dict(self) -> dict:
        display = markup_display(self.mode, self.value)
        editor_mode = "percent" if self.mode == "fixed" else self.mode
        editor_value = self.value
        if self.mode == "fixed" and self.cost is not None and self.target_price is not None:
            try:
                editor_value = implied_percent(self.cost, self.target_price)
                display = markup_display("percent", editor_value)
            except ListingContractError:
                editor_value = self.value
        if self.managed:
            display = "Managed"
        return {
            "mode": self.mode,
            "value": _format_value(self.mode, self.value),
            "editorMode": editor_mode,
            "editorValue": _format_value(editor_mode, editor_value),
            "display": display,
            "targetPrice": format(self.target_price, "f") if self.target_price is not None else None,
            "isDefault": self.is_default,
            "editable": self.editable,
            "managed": self.managed,
        }


def ensure_listing_pricing_schema(database: str | Path = DATABASE) -> None:
    """Add per-listing markup columns without rewriting the historical listings table."""

    database_key = str(Path(database).resolve())
    if database_key in _PRICING_SCHEMA_READY:
        return
    with _PRICING_SCHEMA_LOCK:
        if database_key in _PRICING_SCHEMA_READY:
            return
        with connect_database(database) as conn:
            ensure_listing_pricing_connection(conn)
        _PRICING_SCHEMA_READY.add(database_key)


def ensure_listing_pricing_connection(conn) -> None:
    try:
        if not _table_exists(conn, "listings"):
            return
        columns = _columns(conn, "listings")
    except TypeError:
        return
    if "pricingMode" not in columns:
        conn.execute(
            "ALTER TABLE listings ADD COLUMN pricingMode TEXT NOT NULL DEFAULT 'percent'"
        )
    if "pricingValue" not in columns:
        conn.execute("ALTER TABLE listings ADD COLUMN pricingValue TEXT")
    if "pricingManaged" not in columns:
        conn.execute(
            "ALTER TABLE listings ADD COLUMN pricingManaged INTEGER NOT NULL DEFAULT 0"
        )
    if "margin" in columns:
        conn.execute(
            """
            UPDATE listings
            SET pricingMode = 'percent',
                pricingValue = printf('%s', (CAST(margin AS REAL) - 1) * 100)
            WHERE (pricingValue IS NULL OR TRIM(pricingValue) = '')
              AND margin IS NOT NULL
              AND COALESCE(NULLIF(pricingMode, ''), 'percent') = 'percent'
            """
        )
    columns = _columns(conn, "listings")
    if "pricingFollowsDefault" not in columns:
        conn.execute(
            "ALTER TABLE listings ADD COLUMN pricingFollowsDefault INTEGER NOT NULL DEFAULT 1"
        )
        _ensure_shop_pricing_columns(conn)
        _backfill_pricing_follows_default(conn)


def listing_sale_price_sql(listing_alias: str = "l", product_alias: str = "p") -> str:
    """SQL selling price from markup: percent via margin, amount and fixed via pricingValue."""

    return f"""
    CASE COALESCE(NULLIF({listing_alias}.pricingMode, ''), 'percent')
      WHEN 'fixed' THEN ROUND(CAST({listing_alias}.pricingValue AS REAL), 2)
      WHEN 'amount' THEN ROUND({product_alias}.price + CAST({listing_alias}.pricingValue AS REAL), 2)
      ELSE ROUND({product_alias}.price * {listing_alias}.margin, 2)
    END
    """


def default_markup_payload(shop_id: int, *, database: str | Path = DATABASE) -> dict | None:
    try:
        pricing = get_shop_listing_pricing(shop_id, database=database)
    except ListingContractError:
        pricing = None
    if pricing is None:
        return None
    mode = pricing.default_pricing_mode
    if mode == "managed":
        return {
            "mode": "managed",
            "managed": True,
            "value": None,
            "display": "Managed",
            "multiplier": format(pricing.default_margin, "f"),
            "currency": pricing.currency_code,
        }
    if mode == "amount" and pricing.default_amount is not None:
        return {
            "mode": "amount",
            "managed": False,
            "value": _format_value("amount", pricing.default_amount),
            "display": markup_display("amount", pricing.default_amount),
            "multiplier": format(pricing.default_margin, "f"),
            "currency": pricing.currency_code,
        }
    percent = percent_from_multiplier(pricing.default_margin)
    return {
        "mode": "percent",
        "managed": False,
        "value": _format_value("percent", percent),
        "display": markup_display("percent", percent),
        "multiplier": format(pricing.default_margin, "f"),
        "currency": pricing.currency_code,
    }


def markup_display(mode: str, value: Decimal) -> str:
    if mode == "amount":
        return f"+{_money(value)}"
    if mode == "fixed":
        return _money(value)
    return f"+{_percent(value)} %"


def percent_from_multiplier(margin: object) -> Decimal:
    multiplier = _decimal(margin, "price multiplier")
    if multiplier <= 1:
        raise ListingContractError("price multiplier must be greater than 1")
    return ((multiplier - 1) * 100).quantize(PERCENT, rounding=ROUND_HALF_UP)


def multiplier_from_percent(percent: Decimal) -> Decimal:
    return (1 + (percent / 100)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def calculate_sale_price(cost: object, mode: str, value: object) -> Decimal:
    source_cost = _positive_money(cost, "supplier cost")
    rule = normalize_markup(mode, value, cost=source_cost)
    if rule[0] == "fixed":
        price = rule[1]
    elif rule[0] == "amount":
        price = source_cost + rule[1]
    else:
        price = source_cost * multiplier_from_percent(rule[1])
    return price.quantize(MONEY, rounding=ROUND_HALF_UP)


def implied_percent(cost: object, price: object) -> Decimal:
    source_cost = _positive_money(cost, "supplier cost")
    sale_price = _positive_money(price, "eBay price")
    if sale_price <= source_cost:
        raise ListingContractError("eBay price must be greater than the supplier cost")
    return percent_from_multiplier(sale_price / source_cost)


def normalize_markup(
    mode: object, value: object, *, cost: Decimal | None = None
) -> tuple[str, Decimal]:
    kind = str(mode or "").strip().lower()
    if kind not in PRICING_MODES:
        raise ListingContractError("markup mode must be percent, amount or fixed")
    amount = _decimal(value, "markup")
    if kind == "percent":
        if amount < MIN_PERCENT or amount > MAX_PERCENT:
            raise ListingContractError(
                f"markup percent must be between {format(MIN_PERCENT, 'f')} and "
                f"{format(MAX_PERCENT, 'f')} (+{format(MAX_PERCENT, 'f')}% = 10× cost)"
            )
        return kind, amount.quantize(PERCENT, rounding=ROUND_HALF_UP)
    if kind == "amount":
        if amount <= 0:
            raise ListingContractError("euro markup must be greater than 0")
        money = amount.quantize(MONEY, rounding=ROUND_HALF_UP)
        if money <= 0:
            raise ListingContractError("euro markup must be greater than 0")
        if cost is not None and cost + money > cost * MAX_MULTIPLIER:
            raise ListingContractError("euro markup cannot exceed 10× the supplier cost")
        return kind, money
    if amount <= 0:
        raise ListingContractError("fixed eBay price must be greater than zero")
    price = amount.quantize(MONEY, rounding=ROUND_HALF_UP)
    if cost is not None:
        if price <= cost:
            raise ListingContractError("fixed eBay price must be greater than the supplier cost")
        if price > cost * MAX_MULTIPLIER:
            raise ListingContractError("fixed eBay price cannot exceed 10× the supplier cost")
    return kind, price


def get_listing_markups(
    shop_id: int,
    ebay_ids,
    *,
    database: str | Path = DATABASE,
) -> dict[str, ListingMarkup]:
    item_ids = sorted({str(item_id) for item_id in ebay_ids if str(item_id).strip()})
    if shop_id <= 0 or not item_ids:
        return {}
    ensure_listing_pricing_schema(database)
    default_percent = _shop_default_percent(shop_id, database)
    placeholders = ",".join("?" for _ in item_ids)
    with connect_database(database) as conn:
        if not _table_exists(conn, "listings") or not _table_exists(conn, "products"):
            return {}
        columns = _columns(conn, "listings")
        if not {"shopId", "productId", "ebayId", "margin"}.issubset(columns):
            return {}
        mode_sql = "listing.pricingMode" if "pricingMode" in columns else "'percent'"
        value_sql = "listing.pricingValue" if "pricingValue" in columns else "NULL"
        managed_sql = "listing.pricingManaged" if "pricingManaged" in columns else "0"
        follows_sql = (
            "listing.pricingFollowsDefault" if "pricingFollowsDefault" in columns else "NULL"
        )
        rows = conn.execute(
            f"""
            SELECT CAST(listing.ebayId AS TEXT), listing.margin, {mode_sql}, {value_sql},
                   product.price, {managed_sql}, {follows_sql}
            FROM listings listing
            JOIN products product ON product.id = listing.productId
            WHERE listing.shopId = ? AND CAST(listing.ebayId AS TEXT) IN ({placeholders})
            """,
            (shop_id, *item_ids),
        ).fetchall()
    values = {}
    for ebay_id, margin, mode, stored_value, cost, managed, follows in rows:
        values[str(ebay_id)] = _markup_from_row(
            str(ebay_id),
            margin,
            mode,
            stored_value,
            cost,
            default_percent,
            bool(managed),
            None if follows is None else bool(follows),
        )
    return values


def apply_listing_markups(
    shop_id: int,
    item_ids,
    *,
    mode: object | None = None,
    value: object | None = None,
    price: object | None = None,
    restore: list | None = None,
    managed: bool = False,
    record_activity: bool = True,
    use_shop_advertising: bool = False,
    database: str | Path = DATABASE,
) -> dict:
    """Persist markup locally. The next CSV/API sync writes the resulting eBay price."""

    if shop_id <= 0:
        raise ListingContractError("shopId must be a positive integer")
    ids = _normalize_item_ids(item_ids)
    ensure_listing_pricing_schema(database)
    current = _load_editable_listings(shop_id, ids, database)
    skipped = [item_id for item_id in ids if item_id not in current]
    if not current:
        raise ListingContractError(
            "markup can only be set on monitored listings with a supplier cost"
        )
    ids = [item_id for item_id in ids if item_id in current]
    previous = [
        {
            "ebayId": item_id,
            "mode": row["markup"].mode,
            "value": _format_value(row["markup"].mode, row["markup"].value),
            "managed": row["markup"].managed,
        }
        for item_id, row in current.items()
    ]
    try:
        shop_pricing = get_shop_listing_pricing(shop_id, database=database)
    except ListingContractError:
        shop_pricing = None
    marketplaces = _listing_marketplace_ids(shop_id, ids, database)
    updates: list[tuple[str, str, str, Decimal, int, int]] = []
    if restore:
        by_id = {str(item.get("ebayId")): item for item in restore if isinstance(item, dict)}
        if set(by_id) != set(ids):
            raise ListingContractError("undo restore must include every selected listing")
        for item_id in ids:
            item = by_id[item_id]
            updates.append(
                _prepare_update(
                    item_id,
                    item.get("mode"),
                    item.get("value"),
                    None,
                    current[item_id],
                    managed=bool(item.get("managed")),
                    database=database,
                    shop_id=shop_id,
                    shop_pricing=shop_pricing,
                    use_shop_advertising=use_shop_advertising,
                    marketplace_id=marketplaces.get(item_id),
                )
            )
    elif managed:
        for item_id in ids:
            updates.append(
                _prepare_update(
                    item_id,
                    None,
                    None,
                    None,
                    current[item_id],
                    managed=True,
                    database=database,
                    shop_id=shop_id,
                    shop_pricing=shop_pricing,
                    use_shop_advertising=use_shop_advertising,
                    marketplace_id=marketplaces.get(item_id),
                )
            )
    elif price is not None and mode is None and value is None:
        for item_id in ids:
            updates.append(
                _prepare_update(
                    item_id,
                    "fixed",
                    price,
                    price,
                    current[item_id],
                    managed=False,
                    shop_pricing=shop_pricing,
                )
            )
    else:
        if price is not None:
            raise ListingContractError("send either markup mode/value or a fixed price, not both")
        for item_id in ids:
            updates.append(
                _prepare_update(
                    item_id,
                    mode,
                    value,
                    None,
                    current[item_id],
                    managed=False,
                    shop_pricing=shop_pricing,
                )
            )
    with connect_database(database) as conn:
        conn.executemany(
            """
            UPDATE listings
            SET pricingMode = ?, pricingValue = ?, margin = ?, pricingManaged = ?,
                pricingFollowsDefault = ?
            WHERE shopId = ? AND CAST(ebayId AS TEXT) = ?
            """,
            [
                (kind, stored, format(margin, "f"), flag, follows, shop_id, item_id)
                for item_id, kind, stored, margin, flag, follows in updates
            ],
        )
    applied = []
    previews = []
    refreshed = get_listing_markups(shop_id, ids, database=database)
    for item_id, kind, stored, margin, flag, follows in updates:
        markup = refreshed[item_id]
        payload = markup.to_dict()
        applied.append(
            {
                "ebayId": item_id,
                "mode": markup.mode,
                "value": payload["value"],
                "targetPrice": payload["targetPrice"],
                "display": payload["display"],
                "managed": bool(flag),
            }
        )
        cost = current[item_id]["cost"]
        previews.append(
            {
                "ebayId": item_id,
                "cost": format(cost, "f"),
                "fromPrice": format(current[item_id]["markup"].target_price, "f")
                if current[item_id]["markup"].target_price is not None
                else None,
                "toPrice": format(markup.target_price, "f") if markup.target_price is not None else None,
            }
        )
    if record_activity:
        record_activity_event(
            shop_id,
            "price",
            "listing_markup_updated",
            f"Markup updated for {len(applied)} listing(s)",
            subject_type="ebay_listing",
            subject_id=ids[0] if len(ids) == 1 else "",
            source="seller_web",
            actor="user",
            before={"listings": previous},
            after={"listings": applied},
            details={"ebayWritePerformed": False, "count": len(applied), "skippedCount": len(skipped)},
            database=database,
        )
    first = previews[0] if previews else None
    return {
        "updatedCount": len(applied),
        "skippedCount": len(skipped),
        "skippedItemIds": skipped,
        "listings": applied,
        "previous": previous,
        "preview": (
            {
                "cost": first["cost"],
                "fromPrice": first["fromPrice"],
                "toPrice": first["toPrice"],
            }
            if first
            else None
        ),
        "ebayWritePerformed": False,
    }


def refresh_managed_listing_prices(shop_id: int, *, database: str | Path = DATABASE) -> int:
    """Reapply the shop default and recompute managed prices with Settings ad rate before sync."""

    if shop_id <= 0:
        return 0
    ensure_listing_pricing_schema(database)
    try:
        pricing = get_shop_listing_pricing(shop_id, database=database)
    except ListingContractError:
        pricing = None
    with connect_database(database) as conn:
        columns = _columns(conn, "listings")
        if not columns:
            return 0
        follows_sql = (
            "COALESCE(pricingFollowsDefault, 1) = 1"
            if "pricingFollowsDefault" in columns
            else "0"
        )
        managed_sql = (
            "COALESCE(pricingManaged, 0) = 1" if "pricingManaged" in columns else "0"
        )
        rows = conn.execute(
            f"""
            SELECT CAST(ebayId AS TEXT),
                   CASE WHEN {follows_sql} THEN 1 ELSE 0 END,
                   CASE WHEN {managed_sql} THEN 1 ELSE 0 END
            FROM listings
            WHERE shopId = ? AND ebayId IS NOT NULL
              AND ({follows_sql} OR {managed_sql})
            """,
            (shop_id,),
        ).fetchall()
    default_ids = [str(row[0]) for row in rows if row[1] and str(row[0] or "").isdigit()]
    managed_ids = [str(row[0]) for row in rows if row[2] and str(row[0] or "").isdigit()]
    updated = 0
    default_updated: set[str] = set()
    if pricing is not None and default_ids:
        try:
            result = _apply_shop_default_markups(
                shop_id, default_ids, pricing, database=database
            )
            updated += int(result.get("updatedCount") or 0)
            default_updated = {
                str(item.get("ebayId")) for item in result.get("listings") or []
            }
        except ListingContractError:
            pass
    leftover = [item_id for item_id in managed_ids if item_id not in default_updated]
    for item_id in leftover:
        try:
            result = apply_listing_markups(
                shop_id, [item_id], managed=True, record_activity=False,
                use_shop_advertising=True, database=database,
            )
            updated += int(result.get("updatedCount") or 0)
        except ListingContractError:
            pass
    return updated


def stamp_listing_with_shop_default(
    shop_id: int, ebay_id: str, *, database: str | Path = DATABASE
) -> None:
    """Apply the shop default price rule to a newly linked listing."""

    item_id = str(ebay_id or "").strip()
    if shop_id <= 0 or not item_id.isdigit():
        return
    ensure_listing_pricing_schema(database)
    try:
        pricing = get_shop_listing_pricing(shop_id, database=database)
    except ListingContractError:
        return
    if pricing is None:
        return
    try:
        _apply_shop_default_markups(shop_id, [item_id], pricing, database=database)
        return
    except ListingContractError:
        pass
    mode = pricing.default_pricing_mode
    percent = None
    try:
        percent = percent_from_multiplier(pricing.default_margin)
    except ListingContractError:
        percent = None
    with connect_database(database) as conn:
        if mode == "managed":
            conn.execute(
                """
                UPDATE listings
                SET pricingManaged = 1, pricingFollowsDefault = 1
                WHERE shopId = ? AND CAST(ebayId AS TEXT) = ?
                """,
                (shop_id, item_id),
            )
        elif mode == "amount" and pricing.default_amount is not None:
            conn.execute(
                """
                UPDATE listings
                SET pricingMode = 'amount', pricingValue = ?, pricingManaged = 0,
                    pricingFollowsDefault = 1
                WHERE shopId = ? AND CAST(ebayId AS TEXT) = ?
                """,
                (format(pricing.default_amount, "f"), shop_id, item_id),
            )
        else:
            conn.execute(
                """
                UPDATE listings
                SET pricingMode = 'percent', pricingValue = ?, margin = ?,
                    pricingManaged = 0, pricingFollowsDefault = 1
                WHERE shopId = ? AND CAST(ebayId AS TEXT) = ?
                """,
                (
                    format(percent, "f") if percent is not None else None,
                    format(pricing.default_margin, "f"),
                    shop_id,
                    item_id,
                ),
            )


def _prepare_update(
    item_id: str,
    mode,
    value,
    price,
    row,
    *,
    managed: bool = False,
    database: str | Path | None = None,
    shop_id: int | None = None,
    shop_pricing=None,
    use_shop_advertising: bool = False,
    marketplace_id: str | None = None,
) -> tuple[str, str, str, Decimal, int, int]:
    cost = row["cost"]
    if managed:
        if database is None or shop_id is None:
            raise ListingContractError("managed pricing requires shop settings")
        settings = (
            get_marketplace_profit_settings(
                shop_id, marketplace_id, database=database
            )
            if marketplace_id
            else get_shop_profit_settings(shop_id, database=database)
        )
        if settings is None:
            raise ListingContractError(
                "configure eBay fees and the progressive margin in Settings before applying the managed price"
            )
        if use_shop_advertising:
            ad_rate = settings.default_advertising_rate
        else:
            rates = get_listing_advertising_rates(shop_id, [item_id], database=database)
            ad_rate = rates.get(item_id)
        target = calculate_minimum_price(
            cost, settings, advertising_rate=ad_rate
        )
        if target is None or target <= 0:
            raise ListingContractError("unable to compute the managed minimum price")
        if target <= cost:
            raise ListingContractError("managed eBay price must be greater than the supplier cost")
        kind, amount = "fixed", target.quantize(MONEY, rounding=ROUND_HALF_UP)
        margin = (amount / cost).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
        stored = _format_value(kind, amount)
        follows = _follows_shop_default(shop_pricing, managed=True, kind=kind, stored=stored)
        return item_id, kind, stored, margin, 1, follows
    if price is not None:
        kind, amount = normalize_markup("fixed", price, cost=cost)
    else:
        kind, amount = normalize_markup(mode, value, cost=cost)
    target = calculate_sale_price(cost, kind, amount)
    margin = (target / cost).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
    stored = _format_value(kind, amount)
    follows = _follows_shop_default(shop_pricing, managed=False, kind=kind, stored=stored)
    return item_id, kind, stored, margin, 0, follows


def _listing_marketplace_ids(
    shop_id: int, item_ids: list[str], database: str | Path
) -> dict[str, str]:
    if not item_ids:
        return {}
    placeholders = ",".join("?" for _ in item_ids)
    values: dict[str, str] = {}
    with connect_database(database) as conn:
        try:
            rows = conn.execute(
                f"""SELECT ebayId, marketplaceId FROM ebayListingRoutes
                    WHERE shopId=? AND ebayId IN ({placeholders})""",
                (shop_id, *item_ids),
            ).fetchall()
            values.update({str(row[0]): str(row[1]) for row in rows if row[1]})
        except sqlite3.OperationalError:
            pass
        missing = [item_id for item_id in item_ids if item_id not in values]
        if missing:
            missing_placeholders = ",".join("?" for _ in missing)
            try:
                rows = conn.execute(
                    f"""SELECT ebayId, marketplaceId FROM ebayDiscoveredListings
                        WHERE shopId=? AND ebayId IN ({missing_placeholders})""",
                    (shop_id, *missing),
                ).fetchall()
                values.update({str(row[0]): str(row[1]) for row in rows if row[1]})
            except sqlite3.OperationalError:
                pass
    return values


def _load_editable_listings(shop_id: int, item_ids: list[str], database: str | Path) -> dict:
    markups = get_listing_markups(shop_id, item_ids, database=database)
    found = {}
    for item_id, markup in markups.items():
        if not markup.editable or markup.cost is None:
            continue
        found[item_id] = {"markup": markup, "cost": markup.cost}
    return found


def _markup_from_row(
    ebay_id: str,
    margin,
    mode,
    stored_value,
    cost,
    default_percent: Decimal | None,
    managed: bool = False,
    follows_default: bool | None = None,
) -> ListingMarkup:
    source_cost = None
    try:
        source_cost = _positive_money(cost, "supplier cost")
    except ListingContractError:
        source_cost = None
    kind = str(mode or "percent").strip().lower()
    if kind not in PRICING_MODES:
        kind = "percent"
    value = None
    if stored_value not in (None, ""):
        try:
            value = _decimal(stored_value, "markup")
        except ListingContractError:
            value = None
    if value is None or (kind == "percent" and stored_value in (None, "")):
        kind = "percent"
        try:
            value = percent_from_multiplier(margin)
        except ListingContractError:
            value = default_percent or MIN_PERCENT
    if follows_default is not None:
        is_default = bool(follows_default)
    else:
        is_default = (
            not managed
            and kind == "percent"
            and default_percent is not None
            and value.quantize(PERCENT, rounding=ROUND_HALF_UP)
            == default_percent.quantize(PERCENT, rounding=ROUND_HALF_UP)
        )
    target = None
    if source_cost is not None:
        try:
            if managed and kind == "fixed" and value is not None:
                target = value.quantize(MONEY, rounding=ROUND_HALF_UP)
            else:
                target = calculate_sale_price(source_cost, kind, value)
        except ListingContractError:
            target = None
    return ListingMarkup(
        ebay_id=ebay_id,
        mode=kind,
        value=value,
        cost=source_cost,
        target_price=target,
        is_default=is_default,
        editable=source_cost is not None,
        managed=bool(managed),
    )


def _shop_default_percent(shop_id: int, database: str | Path) -> Decimal | None:
    try:
        pricing = get_shop_listing_pricing(shop_id, database=database)
    except ListingContractError:
        pricing = None
    if pricing is None:
        return None
    try:
        return percent_from_multiplier(pricing.default_margin)
    except ListingContractError:
        return None


def _apply_shop_default_markups(
    shop_id: int, item_ids: list[str], pricing, *, database: str | Path
) -> dict:
    mode = pricing.default_pricing_mode
    if mode == "managed":
        return apply_listing_markups(
            shop_id,
            item_ids,
            managed=True,
            record_activity=False,
            use_shop_advertising=True,
            database=database,
        )
    if mode == "amount":
        if pricing.default_amount is None:
            raise ListingContractError("fixed euro markup is not configured")
        return apply_listing_markups(
            shop_id,
            item_ids,
            mode="amount",
            value=format(pricing.default_amount, "f"),
            record_activity=False,
            database=database,
        )
    percent = percent_from_multiplier(pricing.default_margin)
    return apply_listing_markups(
        shop_id,
        item_ids,
        mode="percent",
        value=_format_value("percent", percent),
        record_activity=False,
        database=database,
    )


def _follows_shop_default(pricing, *, managed: bool, kind: str, stored: str) -> int:
    if pricing is None:
        return 0
    mode = pricing.default_pricing_mode
    if managed:
        return 1 if mode == "managed" else 0
    if mode == "percent" and kind == "percent":
        try:
            shop_percent = percent_from_multiplier(pricing.default_margin)
            value = Decimal(str(stored)).quantize(PERCENT, rounding=ROUND_HALF_UP)
            return 1 if value == shop_percent else 0
        except (ListingContractError, InvalidOperation, ValueError):
            return 0
    if mode == "amount" and kind == "amount" and pricing.default_amount is not None:
        try:
            value = Decimal(str(stored)).quantize(MONEY, rounding=ROUND_HALF_UP)
            return 1 if value == pricing.default_amount else 0
        except (InvalidOperation, ValueError):
            return 0
    return 0


def _ensure_shop_pricing_columns(conn) -> None:
    if not _table_exists(conn, "ebayListingShopPricing"):
        return
    columns = _columns(conn, "ebayListingShopPricing")
    if "defaultPricingMode" not in columns:
        conn.execute(
            "ALTER TABLE ebayListingShopPricing "
            "ADD COLUMN defaultPricingMode TEXT NOT NULL DEFAULT 'percent'"
        )
    if "defaultAmount" not in columns:
        conn.execute("ALTER TABLE ebayListingShopPricing ADD COLUMN defaultAmount TEXT")


def _backfill_pricing_follows_default(conn) -> None:
    if not _table_exists(conn, "ebayListingShopPricing"):
        return
    try:
        shops = conn.execute(
            """
            SELECT shopId, defaultMargin, defaultPricingMode, defaultAmount
            FROM ebayListingShopPricing
            """
        ).fetchall()
    except sqlite3.OperationalError:
        return
    for shop_id, margin, mode, amount in shops:
        kind = str(mode or "percent").strip().lower()
        if kind in {"fixe", "fixed", "euro", "€"}:
            kind = "amount"
        if kind == "managed":
            conn.execute(
                """
                UPDATE listings
                SET pricingFollowsDefault = CASE
                    WHEN COALESCE(pricingManaged, 0) = 1 THEN 1 ELSE 0
                END
                WHERE shopId = ?
                """,
                (shop_id,),
            )
            continue
        if kind == "amount" and amount not in (None, ""):
            conn.execute(
                """
                UPDATE listings
                SET pricingFollowsDefault = CASE
                    WHEN COALESCE(pricingManaged, 0) = 1 THEN 0
                    WHEN COALESCE(NULLIF(pricingMode, ''), 'percent') = 'amount'
                     AND CAST(pricingValue AS REAL) = CAST(? AS REAL) THEN 1
                    ELSE 0
                END
                WHERE shopId = ?
                """,
                (str(amount), shop_id),
            )
            continue
        try:
            percent = percent_from_multiplier(margin)
        except ListingContractError:
            continue
        percent_text = format(percent, "f")
        conn.execute(
            """
            UPDATE listings
            SET pricingFollowsDefault = CASE
                WHEN COALESCE(pricingManaged, 0) = 1 THEN 0
                WHEN COALESCE(NULLIF(pricingMode, ''), 'percent') = 'percent'
                 AND (
                    (pricingValue IS NOT NULL AND TRIM(pricingValue) <> ''
                     AND ABS(CAST(pricingValue AS REAL) - CAST(? AS REAL)) < 0.05)
                    OR ((pricingValue IS NULL OR TRIM(pricingValue) = '')
                     AND ABS(((CAST(margin AS REAL) - 1) * 100) - CAST(? AS REAL)) < 0.05)
                 ) THEN 1
                ELSE 0
            END
            WHERE shopId = ?
            """,
            (percent_text, percent_text, shop_id),
        )


def _normalize_item_ids(item_ids) -> list[str]:
    if not isinstance(item_ids, list) or not item_ids:
        raise ListingContractError("itemIds must be a non-empty array")
    if len(item_ids) > 5000:
        raise ListingContractError("itemIds cannot exceed 5000 listings")
    values = []
    seen = set()
    for item in item_ids:
        ebay_id = str(item or "").strip()
        if not ebay_id.isdigit():
            raise ListingContractError("itemIds must be numeric eBay Item IDs")
        if ebay_id not in seen:
            seen.add(ebay_id)
            values.append(ebay_id)
    return values


def _positive_money(value: object, name: str) -> Decimal:
    amount = _decimal(value, name)
    if amount <= 0:
        raise ListingContractError(f"{name} must be greater than zero")
    return amount.quantize(MONEY, rounding=ROUND_HALF_UP)


def _decimal(value: object, name: str) -> Decimal:
    try:
        parsed = Decimal(str(value).strip().replace(",", ".").replace("%", "").replace("+", ""))
    except (InvalidOperation, ValueError, AttributeError) as exc:
        raise ListingContractError(f"{name} must be a decimal number") from exc
    if not parsed.is_finite():
        raise ListingContractError(f"{name} must be a decimal number")
    return parsed


def _format_value(mode: str, value: Decimal) -> str:
    if mode == "percent":
        return format(value.quantize(PERCENT, rounding=ROUND_HALF_UP), "f")
    return format(value.quantize(MONEY, rounding=ROUND_HALF_UP), "f")


def _money(value: Decimal) -> str:
    return format(value.quantize(MONEY, rounding=ROUND_HALF_UP), "f")


def _percent(value: Decimal) -> str:
    text = format(value.quantize(PERCENT, rounding=ROUND_HALF_UP), "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _table_exists(conn, name: str) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
        ).fetchone()
        is not None
    )


def _columns(conn, table: str) -> set[str]:
    return {str(row[1]) for row in conn.execute(f"PRAGMA table_info({table})")}
