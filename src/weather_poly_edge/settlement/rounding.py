from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP


def round_to_precision(value: float, precision: int) -> float:
    quant = Decimal("1").scaleb(-precision)
    rounded = Decimal(str(value)).quantize(quant, rounding=ROUND_HALF_UP)
    return float(rounded)
