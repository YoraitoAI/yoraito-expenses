"""Money helpers on top of yoraito_core.money. Amounts are ``Decimal``, never ``float``."""

from __future__ import annotations

from decimal import ROUND_HALF_EVEN, Decimal

from yoraito_core.money import SCALE, parse_amount

__all__ = ["SCALE", "parse_amount", "minor_unit", "round_money", "convert", "allocate"]

# Currencies whose minor unit is not 2 decimal places.
_MINOR_UNITS = {"JPY": 0, "KRW": 0, "VND": 0, "CLP": 0, "BHD": 3, "KWD": 3, "OMR": 3, "JOD": 3, "TND": 3}


def minor_unit(currency: str) -> int:
    return _MINOR_UNITS.get(currency.upper(), 2)


def _quantum(places: int) -> Decimal:
    return Decimal(1).scaleb(-places)


def round_money(amount: Decimal, currency: str) -> Decimal:
    """Round to the currency's minor unit, half to even (banker's rounding)."""
    return amount.quantize(_quantum(minor_unit(currency)), rounding=ROUND_HALF_EVEN)


def convert(amount: Decimal, rate: Decimal, to_currency: str) -> Decimal:
    """``amount`` times ``rate`` (1 source = ``rate`` target), rounded in the target currency."""
    if rate <= 0:
        raise ValueError("exchange rate must be positive")
    return round_money(amount * rate, to_currency)


def allocate(total: Decimal, weights: list[Decimal], currency: str) -> list[Decimal]:
    """Split ``total`` across ``weights`` so the parts add up to ``total`` exactly.

    Each part is rounded to the currency's minor unit; the leftover (a few
    minor units) goes to the largest weight, first one on a tie. So a split
    expense never differs from its receipt by a cent.
    """
    if not weights or any(w < 0 for w in weights) or sum(weights) <= 0:
        raise ValueError("weights must be non-negative and not all zero")
    total = round_money(total, currency)
    weight_sum = sum(weights)
    parts = [round_money(total * w / weight_sum, currency) for w in weights]
    parts[weights.index(max(weights))] += total - sum(parts)
    return parts
