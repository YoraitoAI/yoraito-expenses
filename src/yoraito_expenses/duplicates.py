"""Possible-duplicate detection for expense claims.

Pure and deterministic: it compares a candidate against existing expenses and explains each match, so a reviewer
sees *why* something was flagged. It only ever flags; a person decides. Void expenses are ignored.

Strength:

* ``same_receipt``: the identical receipt file (same SHA-256) is attached to another expense.
* ``same_details``: same vendor (fuzzy), same amount and currency, same day.
* ``near_details``: same vendor, amount and currency within ``window_days`` (the receipt may be re-dated, or
  photographed twice on different days).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from difflib import SequenceMatcher

VENDOR_SIMILARITY = 0.85
WINDOW_DAYS = 3


@dataclass(frozen=True)
class Match:
    expense_id: str
    kind: str  # same_receipt | same_details | near_details
    reason: str

    def to_dict(self) -> dict:
        return {"expense_id": self.expense_id, "kind": self.kind, "reason": self.reason}


def _norm(text: str | None) -> str:
    return "".join(c for c in (text or "").casefold() if c.isalnum())


def _as_date(value) -> date | None:
    if value is None or isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def similar_vendor(a: str | None, b: str | None) -> bool:
    na, nb = _norm(a), _norm(b)
    if not na or not nb:
        return False
    return na == nb or SequenceMatcher(None, na, nb).ratio() >= VENDOR_SIMILARITY


def find_duplicates(candidate: dict, existing: list[dict], *, exclude_id: str | None = None,
                    window_days: int = WINDOW_DAYS) -> list[Match]:
    """Matches for ``candidate`` (keys: receipt_sha256, vendor, amount, currency, date), strongest first."""
    sha = candidate.get("receipt_sha256")
    amount = Decimal(str(candidate["amount"])) if candidate.get("amount") is not None else None
    day = _as_date(candidate.get("date"))
    found: list[Match] = []
    for other in existing:
        if other["id"] == exclude_id or other.get("status") == "void":
            continue
        if sha and other.get("receipt_sha256") == sha:
            found.append(Match(other["id"], "same_receipt", "the same receipt file is attached"))
            continue
        if amount is None or day is None or Decimal(str(other["amount"])) != amount \
                or other["currency"] != candidate.get("currency") or not similar_vendor(
                    candidate.get("vendor"), other.get("vendor")):
            continue
        gap = abs((_as_date(other["date"]) - day).days)
        if gap == 0:
            found.append(Match(other["id"], "same_details", "same vendor, amount and date"))
        elif gap <= window_days:
            found.append(Match(other["id"], "near_details",
                               f"same vendor and amount, {gap} day{'s' if gap != 1 else ''} apart"))
    order = {"same_receipt": 0, "same_details": 1, "near_details": 2}
    return sorted(found, key=lambda m: order[m.kind])
