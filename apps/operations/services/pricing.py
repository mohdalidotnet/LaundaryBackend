"""Order line pricing – mirrors the rule found in custom_orders_details.

    line_base          = nos * unit_price
    service_adjustment = line_base * (extra_percent - reduction_percent) / 100
    tax_amount         = (line_base + service_adjustment) * tax_percent / 100
    cost               = line_base + service_adjustment + tax_amount
"""
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

CENT = Decimal("0.01")


def money(value) -> Decimal:
    return Decimal(value or 0).quantize(CENT, rounding=ROUND_HALF_UP)


@dataclass
class LineAmounts:
    line_base: Decimal
    service_adjustment: Decimal
    tax_amount: Decimal
    cost: Decimal


def price_line(nos, unit_price, extra_percent=0, reduction_percent=0, tax_percent=0) -> LineAmounts:
    nos, unit_price = Decimal(nos), Decimal(unit_price)
    base = money(nos * unit_price)
    adjustment = money(base * (Decimal(extra_percent) - Decimal(reduction_percent)) / 100)
    tax = money((base + adjustment) * Decimal(tax_percent) / 100)
    return LineAmounts(base, adjustment, tax, money(base + adjustment + tax))


def payment_status(total_due, advance) -> str:
    if advance <= 0:
        return "UNPAID"
    return "PAID" if advance >= total_due else "PARTIAL"
