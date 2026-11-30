from __future__ import annotations
from projects.seller_workspace.core.database import connect_database

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path

from projects.seller_workspace.core.database import DATABASE, sqlite3
from projects.seller_workspace.services.ebay.listing.models import ListingContractError

ECONOMICS_SCHEMA = """
CREATE TABLE IF NOT EXISTS ebayShopProfitSettings (
    shopId INTEGER PRIMARY KEY,
    ebayVariableFeeRate TEXT NOT NULL,
    ebayFixedFee TEXT NOT NULL,
    defaultAdvertisingRate TEXT NOT NULL,
    maximumAdvertisingRate TEXT NOT NULL DEFAULT '4',
    minimumNetMargin TEXT NOT NULL DEFAULT '17',
    marginCoefficient TEXT NOT NULL DEFAULT '0.5',
    marginBase TEXT NOT NULL DEFAULT '7',
    updated INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    FOREIGN KEY (shopId) REFERENCES shops(id)
);
CREATE TABLE IF NOT EXISTS ebayListingAdvertisingRates (
    shopId INTEGER NOT NULL,
    ebayId TEXT NOT NULL,
    advertisingRate TEXT NOT NULL,
    source TEXT NOT NULL,
    updated INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    PRIMARY KEY (shopId, ebayId),
    FOREIGN KEY (shopId) REFERENCES shops(id)
);
CREATE TABLE IF NOT EXISTS ebayProductDraftAdvertisingRates (
    shopId INTEGER NOT NULL,
    productDraftId INTEGER NOT NULL,
    advertisingRate TEXT NOT NULL,
    source TEXT NOT NULL,
    listingDraftId INTEGER,
    updated INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    PRIMARY KEY (shopId, productDraftId),
    FOREIGN KEY (shopId) REFERENCES shops(id)
);
CREATE TABLE IF NOT EXISTS ebayMarketplaceProfitSettings (
    shopId INTEGER NOT NULL,
    marketplaceId TEXT NOT NULL,
    ebayVariableFeeRate TEXT NOT NULL,
    ebayFixedFee TEXT NOT NULL,
    defaultAdvertisingRate TEXT NOT NULL,
    maximumAdvertisingRate TEXT NOT NULL DEFAULT '4',
    minimumNetMargin TEXT NOT NULL DEFAULT '17',
    marginCoefficient TEXT NOT NULL DEFAULT '0.5',
    marginBase TEXT NOT NULL DEFAULT '7',
    updated INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    PRIMARY KEY (shopId, marketplaceId),
    FOREIGN KEY (shopId) REFERENCES shops(id)
);
"""


@dataclass(frozen=True)
class ShopProfitSettings:
    shop_id: int
    ebay_variable_fee_rate: Decimal
    ebay_fixed_fee: Decimal
    default_advertising_rate: Decimal
    minimum_net_margin: Decimal = Decimal("17")
    margin_coefficient: Decimal = Decimal("0.5")
    margin_base: Decimal = Decimal("7")
    marketplace_id: str | None = None
    maximum_advertising_rate: Decimal = Decimal("4")

    def to_dict(self) -> dict:
        payload = {
            "ebayVariableFeeRate": format(self.ebay_variable_fee_rate, "f"),
            "ebayFixedFee": format(self.ebay_fixed_fee, "f"),
            "defaultAdvertisingRate": format(self.default_advertising_rate, "f"),
            "maximumAdvertisingRate": format(self.maximum_advertising_rate, "f"),
            "minimumNetMargin": format(self.minimum_net_margin, "f"),
            "marginCoefficient": format(self.margin_coefficient, "f"),
            "marginBase": format(self.margin_base, "f"),
        }
        if self.marketplace_id:
            payload["marketplaceId"] = self.marketplace_id
        return payload


def normalize_marketplace_id(value: object) -> str:
    marketplace_id = str(value or "").strip().upper()
    if not marketplace_id.startswith("EBAY_") or not marketplace_id[5:].isalpha():
        raise ListingContractError("marketplaceId must be an eBay marketplace identifier")
    return marketplace_id


def normalize_percentage(value: object, name: str, *, minimum=Decimal("0")) -> Decimal:
    try:
        parsed = Decimal(str(value).strip().replace(",", "."))
    except (InvalidOperation, ValueError) as exc:
        raise ListingContractError(f"{name} must be a percentage") from exc
    if not parsed.is_finite() or parsed < minimum or parsed > 100:
        raise ListingContractError(f"{name} must be between {format(minimum, 'f')} and 100")
    return parsed.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)


def normalize_fixed_fee(value: object) -> Decimal:
    try:
        parsed = Decimal(str(value).strip().replace(",", "."))
    except (InvalidOperation, ValueError) as exc:
        raise ListingContractError("eBay fixed fee must be a decimal number") from exc
    if not parsed.is_finite() or parsed < 0:
        raise ListingContractError("eBay fixed fee cannot be negative")
    return parsed.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def normalize_margin_coefficient(value: object) -> Decimal:
    try:
        parsed = Decimal(str(value).strip().replace(",", "."))
    except (InvalidOperation, ValueError) as exc:
        raise ListingContractError("margin coefficient must be a decimal number") from exc
    if not parsed.is_finite() or parsed < 0 or parsed > 10:
        raise ListingContractError("margin coefficient must be between 0 and 10")
    return parsed.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def normalize_margin_base(value: object) -> Decimal:
    try:
        parsed = Decimal(str(value).strip().replace(",", "."))
    except (InvalidOperation, ValueError) as exc:
        raise ListingContractError("margin base must be a decimal number") from exc
    if not parsed.is_finite() or parsed < 0:
        raise ListingContractError("margin base cannot be negative")
    return parsed.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _optional_amount(value: object, default: str) -> object:
    return default if value in {None, ""} else value


def ensure_economics_schema(database: str | Path = DATABASE) -> None:
    with connect_database(database) as conn:
        conn.executescript(ECONOMICS_SCHEMA)
        columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(ebayShopProfitSettings)")}
        if "minimumNetMargin" not in columns:
            conn.execute("ALTER TABLE ebayShopProfitSettings " "ADD COLUMN minimumNetMargin TEXT NOT NULL DEFAULT '17'")
        if "marginCoefficient" not in columns:
            conn.execute(
                "ALTER TABLE ebayShopProfitSettings " "ADD COLUMN marginCoefficient TEXT NOT NULL DEFAULT '0.5'"
            )
        if "marginBase" not in columns:
            conn.execute("ALTER TABLE ebayShopProfitSettings " "ADD COLUMN marginBase TEXT NOT NULL DEFAULT '7'")
        if "maximumAdvertisingRate" not in columns:
            conn.execute(
                "ALTER TABLE ebayShopProfitSettings "
                "ADD COLUMN maximumAdvertisingRate TEXT NOT NULL DEFAULT '4'"
            )
        marketplace_columns = {
            str(row[1]) for row in conn.execute("PRAGMA table_info(ebayMarketplaceProfitSettings)")
        }
        if "maximumAdvertisingRate" not in marketplace_columns:
            conn.execute(
                "ALTER TABLE ebayMarketplaceProfitSettings "
                "ADD COLUMN maximumAdvertisingRate TEXT NOT NULL DEFAULT '4'"
            )


def save_shop_profit_settings(
    shop_id: int,
    ebay_variable_fee_rate: object,
    ebay_fixed_fee: object,
    default_advertising_rate: object,
    minimum_net_margin: object = "17",
    *,
    margin_coefficient: object = "0.5",
    margin_base: object = "7",
    maximum_advertising_rate: object | None = None,
    database: str | Path = DATABASE,
) -> ShopProfitSettings:
    if shop_id <= 0:
        raise ListingContractError("shop_id must be greater than zero")
    variable_rate = normalize_percentage(ebay_variable_fee_rate, "eBay variable fee rate")
    fixed_fee = normalize_fixed_fee(ebay_fixed_fee)
    advertising_rate = normalize_percentage(default_advertising_rate, "default advertising rate")
    maximum_rate = normalize_percentage(
        max(advertising_rate, Decimal("4"))
        if maximum_advertising_rate in {None, ""}
        else maximum_advertising_rate,
        "maximum advertising rate",
        minimum=advertising_rate,
    )
    net_margin = normalize_fixed_fee(_optional_amount(minimum_net_margin, "17"))
    coefficient = normalize_margin_coefficient(_optional_amount(margin_coefficient, "0.5"))
    base = normalize_margin_base(_optional_amount(margin_base, "7"))
    ensure_economics_schema(database)
    with connect_database(database) as conn:
        conn.execute(
            """
            INSERT INTO ebayShopProfitSettings
                (shopId, ebayVariableFeeRate, ebayFixedFee, defaultAdvertisingRate,
                 maximumAdvertisingRate, minimumNetMargin, marginCoefficient, marginBase)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(shopId) DO UPDATE SET
                ebayVariableFeeRate=excluded.ebayVariableFeeRate,
                ebayFixedFee=excluded.ebayFixedFee,
                defaultAdvertisingRate=excluded.defaultAdvertisingRate,
                maximumAdvertisingRate=excluded.maximumAdvertisingRate,
                minimumNetMargin=excluded.minimumNetMargin,
                marginCoefficient=excluded.marginCoefficient,
                marginBase=excluded.marginBase,
                updated=strftime('%s', 'now')
            """,
            (
                shop_id,
                format(variable_rate, "f"),
                format(fixed_fee, "f"),
                format(advertising_rate, "f"),
                format(maximum_rate, "f"),
                format(net_margin, "f"),
                format(coefficient, "f"),
                format(base, "f"),
            ),
        )
    return ShopProfitSettings(
        shop_id,
        variable_rate,
        fixed_fee,
        advertising_rate,
        net_margin,
        coefficient,
        base,
        maximum_advertising_rate=maximum_rate,
    )


def get_shop_profit_settings(shop_id: int, *, database: str | Path = DATABASE) -> ShopProfitSettings | None:
    ensure_economics_schema(database)
    with connect_database(database) as conn:
        row = conn.execute(
            """SELECT ebayVariableFeeRate, ebayFixedFee, defaultAdvertisingRate,
                      maximumAdvertisingRate,
                      minimumNetMargin, marginCoefficient, marginBase
               FROM ebayShopProfitSettings WHERE shopId=?""",
            (shop_id,),
        ).fetchone()
    if row is None:
        return None
    return ShopProfitSettings(
        shop_id,
        normalize_percentage(row[0], "eBay variable fee rate"),
        normalize_fixed_fee(row[1]),
        normalize_percentage(row[2], "default advertising rate"),
        normalize_fixed_fee(_optional_amount(row[4], "17")),
        normalize_margin_coefficient(_optional_amount(row[5], "0.5")),
        normalize_margin_base(_optional_amount(row[6], "7")),
        maximum_advertising_rate=normalize_percentage(
            _optional_amount(row[3], "4"), "maximum advertising rate"
        ),
    )


def save_marketplace_profit_settings(
    shop_id: int,
    marketplace_id: object,
    ebay_variable_fee_rate: object,
    ebay_fixed_fee: object,
    default_advertising_rate: object,
    minimum_net_margin: object = "17",
    *,
    margin_coefficient: object = "0.5",
    margin_base: object = "7",
    maximum_advertising_rate: object | None = None,
    database: str | Path = DATABASE,
) -> ShopProfitSettings:
    if shop_id <= 0:
        raise ListingContractError("shop_id must be greater than zero")
    marketplace = normalize_marketplace_id(marketplace_id)
    variable_rate = normalize_percentage(ebay_variable_fee_rate, "eBay variable fee rate")
    fixed_fee = normalize_fixed_fee(ebay_fixed_fee)
    advertising_rate = normalize_percentage(default_advertising_rate, "default advertising rate")
    maximum_rate = normalize_percentage(
        max(advertising_rate, Decimal("4"))
        if maximum_advertising_rate in {None, ""}
        else maximum_advertising_rate,
        "maximum advertising rate",
        minimum=advertising_rate,
    )
    net_margin = normalize_fixed_fee(_optional_amount(minimum_net_margin, "17"))
    coefficient = normalize_margin_coefficient(_optional_amount(margin_coefficient, "0.5"))
    base = normalize_margin_base(_optional_amount(margin_base, "7"))
    ensure_economics_schema(database)
    with connect_database(database) as conn:
        conn.execute(
            """
            INSERT INTO ebayMarketplaceProfitSettings (
                shopId, marketplaceId, ebayVariableFeeRate, ebayFixedFee,
                defaultAdvertisingRate, maximumAdvertisingRate,
                minimumNetMargin, marginCoefficient, marginBase
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(shopId, marketplaceId) DO UPDATE SET
                ebayVariableFeeRate=excluded.ebayVariableFeeRate,
                ebayFixedFee=excluded.ebayFixedFee,
                defaultAdvertisingRate=excluded.defaultAdvertisingRate,
                maximumAdvertisingRate=excluded.maximumAdvertisingRate,
                minimumNetMargin=excluded.minimumNetMargin,
                marginCoefficient=excluded.marginCoefficient,
                marginBase=excluded.marginBase,
                updated=strftime('%s', 'now')
            """,
            (
                shop_id,
                marketplace,
                format(variable_rate, "f"),
                format(fixed_fee, "f"),
                format(advertising_rate, "f"),
                format(maximum_rate, "f"),
                format(net_margin, "f"),
                format(coefficient, "f"),
                format(base, "f"),
            ),
        )
    return ShopProfitSettings(
        shop_id,
        variable_rate,
        fixed_fee,
        advertising_rate,
        net_margin,
        coefficient,
        base,
        marketplace_id=marketplace,
        maximum_advertising_rate=maximum_rate,
    )


def get_marketplace_profit_settings(
    shop_id: int,
    marketplace_id: object,
    *,
    fallback_to_shop: bool = True,
    database: str | Path = DATABASE,
) -> ShopProfitSettings | None:
    marketplace = normalize_marketplace_id(marketplace_id)
    ensure_economics_schema(database)
    with connect_database(database) as conn:
        row = conn.execute(
            """SELECT ebayVariableFeeRate, ebayFixedFee, defaultAdvertisingRate,
                      maximumAdvertisingRate,
                      minimumNetMargin, marginCoefficient, marginBase
               FROM ebayMarketplaceProfitSettings
               WHERE shopId=? AND marketplaceId=?""",
            (shop_id, marketplace),
        ).fetchone()
    if row is None:
        return get_shop_profit_settings(shop_id, database=database) if fallback_to_shop else None
    return ShopProfitSettings(
        shop_id,
        normalize_percentage(row[0], "eBay variable fee rate"),
        normalize_fixed_fee(row[1]),
        normalize_percentage(row[2], "default advertising rate"),
        normalize_fixed_fee(_optional_amount(row[4], "17")),
        normalize_margin_coefficient(_optional_amount(row[5], "0.5")),
        normalize_margin_base(_optional_amount(row[6], "7")),
        marketplace_id=marketplace,
        maximum_advertising_rate=normalize_percentage(
            _optional_amount(row[3], "4"), "maximum advertising rate"
        ),
    )


def list_marketplace_profit_settings(shop_id: int, *, database: str | Path = DATABASE) -> dict[str, ShopProfitSettings]:
    ensure_economics_schema(database)
    with connect_database(database) as conn:
        marketplaces = [
            str(row[0])
            for row in conn.execute(
                "SELECT marketplaceId FROM ebayMarketplaceProfitSettings WHERE shopId=?",
                (shop_id,),
            )
        ]
    return {
        marketplace: get_marketplace_profit_settings(shop_id, marketplace, fallback_to_shop=False, database=database)
        for marketplace in marketplaces
    }


def coerce_advertising_rate(value: object | None) -> Decimal | None:
    if value is None or value == "":
        return None
    return normalize_percentage(value, "advertising rate")


def save_product_draft_advertising_rate(
    shop_id: int,
    product_draft_id: int,
    advertising_rate: object,
    *,
    listing_draft_id: int | None = None,
    source: str = "chrome_extension",
    database: str | Path = DATABASE,
) -> Decimal:
    if shop_id <= 0 or product_draft_id <= 0:
        raise ListingContractError("shop_id and productDraftId must be greater than zero")
    rate = normalize_percentage(advertising_rate, "advertising rate")
    with connect_database(database) as conn:
        conn.executescript(ECONOMICS_SCHEMA)
        conn.execute(
            """
            INSERT INTO ebayProductDraftAdvertisingRates
                (shopId, productDraftId, advertisingRate, source, listingDraftId)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(shopId, productDraftId) DO UPDATE SET
                advertisingRate=excluded.advertisingRate,
                source=excluded.source,
                listingDraftId=COALESCE(excluded.listingDraftId, listingDraftId),
                updated=strftime('%s', 'now')
            """,
            (
                shop_id,
                product_draft_id,
                format(rate, "f"),
                source,
                listing_draft_id,
            ),
        )
    return rate


def get_product_draft_advertising_rates(
    shop_id: int, product_draft_ids, *, database: str | Path = DATABASE
) -> dict[int, Decimal]:
    values = sorted(
        {
            int(value)
            for value in product_draft_ids
            if not isinstance(value, bool) and str(value).isdigit() and int(value) > 0
        }
    )
    if not values:
        return {}
    placeholders = ",".join("?" for _ in values)
    with connect_database(database) as conn:
        conn.executescript(ECONOMICS_SCHEMA)
        rows = conn.execute(
            f"""SELECT productDraftId, advertisingRate
                FROM ebayProductDraftAdvertisingRates
                WHERE shopId=? AND productDraftId IN ({placeholders})""",
            (shop_id, *values),
        ).fetchall()
    return {int(row[0]): normalize_percentage(row[1], "advertising rate") for row in rows}


def get_product_draft_advertising_rate(
    shop_id: int, product_draft_id: int, *, database: str | Path = DATABASE
) -> Decimal | None:
    return get_product_draft_advertising_rates(shop_id, [product_draft_id], database=database).get(product_draft_id)


def save_listing_advertising_rate(
    shop_id: int,
    ebay_id: str,
    advertising_rate: object,
    *,
    source: str = "chrome_extension",
    database: str | Path = DATABASE,
) -> Decimal:
    item_id = str(ebay_id).strip()
    if shop_id <= 0 or not item_id.isdigit():
        raise ListingContractError("shop_id and numeric eBay Item ID are required")
    rate = normalize_percentage(advertising_rate, "advertising rate")
    with connect_database(database) as conn:
        conn.executescript(ECONOMICS_SCHEMA)
        conn.execute(
            """
            INSERT INTO ebayListingAdvertisingRates
                (shopId, ebayId, advertisingRate, source)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(shopId, ebayId) DO UPDATE SET
                advertisingRate=excluded.advertisingRate,
                source=excluded.source,
                updated=strftime('%s', 'now')
            """,
            (shop_id, item_id, format(rate, "f"), source),
        )
    return rate


def shop_advertising_rate(
    shop_id: int,
    marketplace_id: object = "",
    *,
    database: str | Path = DATABASE,
) -> Decimal | None:
    """Rate configured for the shop, using the marketplace row when it exists."""

    settings = None
    if str(marketplace_id or "").strip():
        try:
            settings = get_marketplace_profit_settings(
                shop_id, marketplace_id, fallback_to_shop=True, database=database
            )
        except ListingContractError:
            settings = get_shop_profit_settings(shop_id, database=database)
    else:
        settings = get_shop_profit_settings(shop_id, database=database)
    if settings is None:
        return None
    return settings.default_advertising_rate


def advertising_rate_drift(
    shop_id: int,
    *,
    database: str | Path = DATABASE,
    limit: int = 50,
) -> list[tuple[str, str]]:
    """Active listings whose stored rate differs from the shop setting."""

    try:
        with connect_database(database) as conn:
            rows = conn.execute(
                """
                SELECT listing.ebayId, COALESCE(listing.marketplaceId, '')
                FROM ebayDiscoveredListings listing
                LEFT JOIN ebayListingAdvertisingRates rate
                  ON rate.shopId = listing.shopId AND rate.ebayId = listing.ebayId
                LEFT JOIN ebayMarketplaceProfitSettings market
                  ON market.shopId = listing.shopId
                 AND market.marketplaceId = listing.marketplaceId
                LEFT JOIN ebayShopProfitSettings shop
                  ON shop.shopId = listing.shopId
                WHERE listing.shopId = ? AND listing.remoteState = 'active'
                  AND COALESCE(market.defaultAdvertisingRate, shop.defaultAdvertisingRate)
                      IS NOT NULL
                  AND IFNULL(rate.source, '') NOT IN ('listing_override', 'ads_automation')
                  AND IFNULL(rate.advertisingRate, '') !=
                      COALESCE(market.defaultAdvertisingRate, shop.defaultAdvertisingRate)
                ORDER BY listing.ebayId
                LIMIT ?
                """,
                (int(shop_id), int(limit)),
            ).fetchall()
    except sqlite3.OperationalError:
        return []
    return [(str(ebay_id), str(marketplace or "")) for ebay_id, marketplace in rows]


def get_listing_advertising_rates(shop_id: int, ebay_ids, *, database: str | Path = DATABASE) -> dict[str, Decimal]:
    values = sorted({str(value) for value in ebay_ids if str(value).isdigit()})
    if not values:
        return {}
    placeholders = ",".join("?" for _ in values)
    with connect_database(database) as conn:
        conn.executescript(ECONOMICS_SCHEMA)
        rows = conn.execute(
            f"""SELECT ebayId, advertisingRate
                FROM ebayListingAdvertisingRates
                WHERE shopId=? AND ebayId IN ({placeholders})""",
            (shop_id, *values),
        ).fetchall()
    return {str(row[0]): normalize_percentage(row[1], "advertising rate") for row in rows}


def get_listing_advertising_settings(
    shop_id: int, ebay_ids, *, database: str | Path = DATABASE
) -> dict[str, dict]:
    """Return the stored rate and whether it is a per-listing override.

    Historical rows written by publication or shop compliance are managed by
    the shop setting. ``ads_automation`` remains managed but carries the rate
    selected by the optimizer. Only ``listing_override`` is operator-pinned.
    """

    values = sorted({str(value) for value in ebay_ids if str(value).isdigit()})
    if not values:
        return {}
    placeholders = ",".join("?" for _ in values)
    with connect_database(database) as conn:
        conn.executescript(ECONOMICS_SCHEMA)
        rows = conn.execute(
            f"""SELECT ebayId, advertisingRate, source
                FROM ebayListingAdvertisingRates
                WHERE shopId=? AND ebayId IN ({placeholders})""",
            (shop_id, *values),
        ).fetchall()
    return {
        str(row[0]): {
            "rate": normalize_percentage(row[1], "advertising rate"),
            "source": str(row[2] or ""),
            "managed": str(row[2] or "") != "listing_override",
        }
        for row in rows
    }


def minimum_selling_price(
    source_cost: object,
    settings: ShopProfitSettings | None,
    *,
    advertising_rate: Decimal | None = None,
) -> Decimal | None:
    """Lowest eBay price that still covers supplier cost plus eBay and ad fees."""

    if settings is None:
        return None
    try:
        cost = Decimal(str(source_cost))
    except (InvalidOperation, ValueError, TypeError):
        return None
    if not cost.is_finite() or cost < 0:
        return None
    ad_rate = advertising_rate if advertising_rate is not None else settings.default_advertising_rate
    rate_sum = (settings.ebay_variable_fee_rate + ad_rate) / Decimal("100")
    if rate_sum >= 1:
        return None
    return ((cost + settings.ebay_fixed_fee) / (1 - rate_sum)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def calculate_required_net_margin(
    source_cost: object,
    settings: ShopProfitSettings | None,
) -> Decimal | None:
    """Progressive min. net margin: coefficient × cost + base."""

    if settings is None:
        return None
    try:
        cost = Decimal(str(source_cost))
    except (InvalidOperation, ValueError, TypeError):
        return None
    if not cost.is_finite() or cost < 0:
        return None
    return (settings.margin_coefficient * cost + settings.margin_base).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def calculate_minimum_price(
    source_cost: object,
    settings: ShopProfitSettings | None,
    *,
    advertising_rate: Decimal | None = None,
) -> Decimal | None:
    """Lowest eBay price that still yields the progressive net margin after fees.

    Prix_vente_min = (coût + marge_min(coût) + frais_fixe) / (1 - commission - pub)
    """

    if settings is None:
        return None
    try:
        cost = Decimal(str(source_cost))
    except (InvalidOperation, ValueError, TypeError):
        return None
    if not cost.is_finite() or cost < 0:
        return None
    required = calculate_required_net_margin(cost, settings)
    if required is None:
        return None
    ad_rate = advertising_rate if advertising_rate is not None else settings.default_advertising_rate
    rate_sum = (settings.ebay_variable_fee_rate + ad_rate) / Decimal("100")
    if rate_sum >= 1:
        return None
    return ((cost + required + settings.ebay_fixed_fee) / (1 - rate_sum)).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )


def calculate_net_margin(
    source_cost: object,
    ebay_price: object,
    settings: ShopProfitSettings | None,
    *,
    advertising_rate: Decimal | None = None,
) -> Decimal | None:
    """Net euro margin after supplier cost, eBay commission, fixed fee and ads."""

    estimate = estimate_profit(
        source_cost,
        ebay_price,
        "EUR",
        settings,
        advertising_rate=advertising_rate,
    )
    if not estimate.get("available"):
        return None
    try:
        return Decimal(str(estimate["value"]))
    except (InvalidOperation, ValueError, TypeError, KeyError):
        return None


def estimate_profit(
    source_cost: object,
    ebay_price: object,
    currency: str,
    settings: ShopProfitSettings | None,
    *,
    advertising_rate: Decimal | None = None,
) -> dict:
    if settings is None:
        return {"available": False, "reason": "profit_settings_missing"}
    try:
        cost = Decimal(str(source_cost))
        price = Decimal(str(ebay_price))
    except (InvalidOperation, ValueError, TypeError):
        return {"available": False, "reason": "price_or_cost_missing"}
    if not cost.is_finite() or not price.is_finite() or cost < 0 or price <= 0:
        return {"available": False, "reason": "price_or_cost_invalid"}
    ad_rate = advertising_rate if advertising_rate is not None else settings.default_advertising_rate
    advertising = price * ad_rate / 100
    variable_fee = price * settings.ebay_variable_fee_rate / 100
    total_fees = advertising + variable_fee + settings.ebay_fixed_fee
    profit = price - cost - total_fees
    margin = profit / price * 100
    money = lambda value: format(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP), "f")
    net = profit.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    required = calculate_required_net_margin(cost, settings)
    return {
        "available": True,
        "value": money(profit),
        "currency": currency,
        "marginPercent": format(margin.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP), "f"),
        "cost": {"value": money(cost), "currency": currency},
        "fees": {
            "advertisingRate": format(ad_rate, "f"),
            "advertising": money(advertising),
            "ebayVariableFeeRate": format(settings.ebay_variable_fee_rate, "f"),
            "ebayVariableFee": money(variable_fee),
            "ebayFixedFee": money(settings.ebay_fixed_fee),
            "total": money(total_fees),
        },
        "minimumNetMargin": format(settings.minimum_net_margin, "f"),
        "requiredNetMargin": format(required, "f") if required is not None else None,
        "meetsMinimumNetMargin": net >= required if required is not None else False,
        "estimated": True,
    }
