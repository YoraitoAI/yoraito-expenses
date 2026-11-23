"""Spend summaries: totals by category, vendor, department, project, owner, status or month.

Every number a report (or an AI client) quotes comes from here, as exact ``Decimal`` sums of ``base_amount``: the
amount in the company's base currency, converted with the rate stored at entry. Nothing is estimated or rounded
beyond the currency's own minor unit.

By default only money the company has actually committed to is counted (approved, scheduled, paid). Drafts, pending
and rejected expenses are not spend; ask for them explicitly with ``statuses``.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

GROUPS = {"category_id": "category", "gl_account": "GL account", "vendor": "vendor", "department": "department", "project_id": "project",
          "owner": "employee", "status": "status", "month": "month"}
DEFAULT_STATUSES = ("approved", "scheduled", "paid")
ALL_STATUSES = ("draft", "submitted", "approved", "rejected", "scheduled", "paid", "void")
NONE_LABEL = "(none)"


def _as_date(value) -> date:
    return value if isinstance(value, date) else date.fromisoformat(str(value)[:10])


def _key(exp: dict, group_by: str) -> str:
    if group_by == "month":
        return _as_date(exp["date"]).strftime("%Y-%m")
    value = exp.get(group_by)
    return str(value).strip() if value not in (None, "") else NONE_LABEL


def summarize(expenses: list[dict], group_by: str, *, start: date | None = None, end: date | None = None,
              statuses: tuple[str, ...] = DEFAULT_STATUSES) -> dict:
    """``{"group_by", "start", "end", "statuses", "base_currency", "rows", "total", "count"}``.

    ``rows`` are sorted by total, largest first (ties by key); ``total`` is the sum of the rows, so the table always adds up.
    """
    if group_by not in GROUPS:
        raise ValueError(f"group_by must be one of: {', '.join(GROUPS)}")
    unknown = set(statuses) - set(ALL_STATUSES)
    if unknown:
        raise ValueError(f"unknown status: {', '.join(sorted(unknown))}")
    if start and end and start > end:
        raise ValueError("start is after end")
    totals: dict[str, Decimal] = {}
    counts: dict[str, int] = {}
    currencies = set()
    for exp in expenses:
        day = _as_date(exp["date"])
        if exp["status"] not in statuses or (start and day < start) or (end and day > end):
            continue
        key = _key(exp, group_by)
        totals[key] = totals.get(key, Decimal(0)) + Decimal(str(exp["base_amount"]))
        counts[key] = counts.get(key, 0) + 1
        currencies.add(exp["base_currency"])
    rows = [{"key": k, "count": counts[k], "total": totals[k]} for k in totals]
    rows.sort(key=lambda r: (-r["total"], r["key"]))
    return {"group_by": group_by, "start": start, "end": end, "statuses": list(statuses),
            "base_currency": next(iter(currencies)) if len(currencies) == 1 else None, "rows": rows,
            "total": sum(totals.values(), Decimal(0)), "count": sum(counts.values())}


ACTIVE_STATUSES = ("draft", "submitted", "approved", "scheduled")


def overview(expenses: list[dict], budget_positions: list[dict], today: date) -> dict:
    """The few numbers a person wants before reading the list, in the base currency, as exact ``Decimal`` sums.

    * ``awaiting_approval``: submitted, not yet approved;
    * ``approved_unpaid``: approved or scheduled, money promised but not paid;
    * ``flagged``: expenses that are still active (draft, submitted, approved or scheduled) and carry a policy flag;
      a paid, rejected or void expense no longer needs a look;
    * ``budget``: the most used budget whose period covers ``today`` (``None`` when no budget covers it).
    """
    from .budgets import parse_period

    def total(rows: list[dict]) -> Decimal:
        return sum((Decimal(str(e["base_amount"])) for e in rows), Decimal(0))

    awaiting = [e for e in expenses if e["status"] == "submitted"]
    unpaid = [e for e in expenses if e["status"] in ("approved", "scheduled")]
    flagged = [e for e in expenses if e["status"] in ACTIVE_STATUSES and e.get("flags")]
    covering = []
    for position in budget_positions:
        start, end = parse_period(position["period"])
        if start <= today <= end:
            covering.append(position)
    tightest = max(covering, key=lambda p: Decimal(str(p["pct"])), default=None)
    currencies = {e["base_currency"] for e in expenses}
    return {
        "base_currency": next(iter(currencies)) if len(currencies) == 1 else None,
        "awaiting_approval": {"count": len(awaiting), "total": total(awaiting)},
        "approved_unpaid": {"count": len(unpaid), "total": total(unpaid)},
        "flagged": {"count": len(flagged)},
        "budget": tightest,
    }
