from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_CEILING

from projects.seller_workspace.services.marketplaces.contracts import PricingBreakdown


@dataclass(frozen=True)
class PricingPolicy:
    currency: str = "GBP"
    supplier_discount_rate: Decimal = Decimal("0.07")
    minimum_profit: Decimal = Decimal("5")
    marketplace_fee_rate: Decimal | None = None
    fee_tax_rate: Decimal | None = None
    shipping_cost: Decimal | None = None
    other_costs: Decimal | None = Decimal("0")


def calculate_price(
    supplier_price: Decimal | None,
    supplier_currency: str | None,
    policy: PricingPolicy,
    *,
    exchange_rate: Decimal | None = None,
    exchange_rate_at: int | None = None,
) -> PricingBreakdown:
    """Return an explainable floor price, or fail closed when one cost is unknown."""

    target_currency = policy.currency.upper()
    missing = []
    if supplier_price is None or Decimal(str(supplier_price)) <= 0:
        missing.append("supplier_price")
    if policy.marketplace_fee_rate is None:
        missing.append("marketplace_fee_rate")
    if policy.fee_tax_rate is None:
        missing.append("fee_tax_rate")
    if policy.shipping_cost is None:
        missing.append("shipping_cost")
    normalized_source_currency = str(supplier_currency or "").upper()
    if normalized_source_currency and normalized_source_currency != target_currency:
        if exchange_rate is None or exchange_rate_at is None:
            missing.append("dated_exchange_rate")
    if missing:
        return PricingBreakdown(
            False,
            target_currency,
            supplier_price=Decimal(str(supplier_price)) if supplier_price is not None else None,
            supplier_discount=policy.supplier_discount_rate,
            minimum_profit=policy.minimum_profit,
            reason="UNKNOWN_COSTS:" + ",".join(missing),
            exchange_rate=exchange_rate,
            exchange_rate_at=exchange_rate_at,
        )

    source_price = Decimal(str(supplier_price))
    converted_price = source_price
    if normalized_source_currency and normalized_source_currency != target_currency:
        converted_price *= Decimal(str(exchange_rate))
    supplier_cost = converted_price * (Decimal("1") - policy.supplier_discount_rate)
    shipping = Decimal(str(policy.shipping_cost))
    other = Decimal(str(policy.other_costs or 0))
    fee_rate = Decimal(str(policy.marketplace_fee_rate))
    fee_tax_rate = Decimal(str(policy.fee_tax_rate))
    effective_fee_rate = fee_rate * (Decimal("1") + fee_tax_rate)
    denominator = Decimal("1") - effective_fee_rate
    if denominator <= 0:
        return PricingBreakdown(
            False,
            target_currency,
            supplier_price=source_price,
            supplier_discount=policy.supplier_discount_rate,
            minimum_profit=policy.minimum_profit,
            reason="INVALID_FEE_RATE",
        )
    raw_price = (supplier_cost + shipping + other + policy.minimum_profit) / denominator
    sale_price = raw_price.quantize(Decimal("0.01"), rounding=ROUND_CEILING)
    fee = sale_price * fee_rate
    fee_tax = fee * fee_tax_rate
    profit = sale_price - supplier_cost - shipping - other - fee - fee_tax
    return PricingBreakdown(
        True,
        target_currency,
        supplier_price=source_price,
        supplier_discount=policy.supplier_discount_rate,
        supplier_cost=supplier_cost.quantize(Decimal("0.01")),
        shipping_cost=shipping,
        marketplace_fee=fee.quantize(Decimal("0.01")),
        fee_tax=fee_tax.quantize(Decimal("0.01")),
        other_costs=other,
        sale_price=sale_price,
        expected_profit=profit.quantize(Decimal("0.01")),
        minimum_profit=policy.minimum_profit,
        exchange_rate=exchange_rate,
        exchange_rate_at=exchange_rate_at,
    )
