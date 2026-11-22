"""Find and parse amounts in receipt text.

The hard part is the separator: ``1.591.600`` and ``1,234.56`` and ``45.000`` all appear on real receipts, and
``45.000`` means forty-five thousand on an Indonesian receipt and (rarely) forty-five on a Kuwaiti one. The rules
here are deliberate and documented; a wrong guess surfaces as a failed arithmetic check, not a silent number.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

TOKEN = re.compile(r"\d[\d.,]*\d|\d")


def parse_number(token: str) -> Decimal | None:
    """Parse one numeric token. Returns ``None`` if it cannot be read unambiguously enough to use.

    Rules:
    * both ``.`` and ``,`` present: the last one is the decimal separator (``1,234.56``, ``1.234,56``);
    * one kind, more than once: thousands separators (``1.591.600``, ``1,234,567``);
    * one kind, once: exactly three digits after it means thousands (``45.000``, ``12,500``) unless the integer
      part is ``0``; one or two digits after it is a decimal (``12.50``).
    """
    token = token.strip(".,")
    if not token or len(re.sub(r"\D", "", token)) > 14:
        return None
    dots, commas = token.count("."), token.count(",")
    try:
        if not dots and not commas:
            return Decimal(token)
        if dots and commas:
            last = max(token.rfind("."), token.rfind(","))
            whole, frac = token[:last], token[last + 1:]
            return Decimal(re.sub(r"[.,]", "", whole) + "." + frac)
        sep = "." if dots else ","
        if token.count(sep) > 1:
            return Decimal(token.replace(sep, ""))
        whole, frac = token.split(sep)
        if len(frac) == 3 and whole != "0":
            return Decimal(whole + frac)
        return Decimal(whole + "." + frac)
    except InvalidOperation:
        return None


def amounts_in(text: str) -> list[Decimal]:
    """Every parseable number in ``text``, left to right."""
    out = []
    for match in TOKEN.finditer(text):
        value = parse_number(match.group())
        if value is not None:
            out.append(value)
    return out


def last_amount(text: str) -> Decimal | None:
    """The rightmost number in a line: the price column."""
    found = amounts_in(text)
    return found[-1] if found else None
