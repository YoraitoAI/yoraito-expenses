"""Budgets: where a budget stands, computed from expenses.

``spent`` is never stored (docs/decisions.md D3): it is always derived here from the expenses, so it cannot drift
from them. Pure functions, no storage; the service keeps budgets as events in the audit log.

What counts against a budget:

* **committed**: expenses that are approved, scheduled or paid. Approved-but-unpaid money is already promised, so a
  budget that only counted cash would look healthy while the commitments pile up.
* **pending**: submitted, not yet approved. Shown separately; it is not committed yet.
* the expense being routed is added on top, so approval routing sees the position *after* this expense.

A budget applies to an expense when its period contains the expense's date and every scope it names (category,
project, department) matches; a scope left empty matches anything. Amounts are in the company's base currency.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal

from .policy import Policy

COMMITTED_STATUSES = frozenset({"approved", "scheduled", "paid"})
PENDING_STATUSES = frozenset({"submitted"})
OK, WARN, OVER = "ok", "warn", "over"

_PERIOD = re.compile(r"^(\d{4})(?:-(0[1-9]|1[0-2])|-Q([1-4]))?$")


def parse_period(period: str) -> tuple[date, date]:
    """First and last day of ``2026`` (year), ``2026-Q4`` (quarter) or ``2026-11`` (month)."""
    m = _PERIOD.match(period or "")
    if not m:
        raise ValueError(f"period {period!r} must look like 2026, 2026-Q4 or 2026-11")
    year, month, quarter = int(m[1]), m[2], m[3]
    if month:
        first_month = last_month = int(month)
    elif quarter:
        first_month, last_month = 3 * int(quarter) - 2, 3 * int(quarter)
    else:
        first_month, last_month = 1, 12
    nxt = date(year + (last_month == 12), last_month % 12 + 1, 1)
    return date(year, first_month, 1), date.fromordinal(nxt.toordinal() - 1)


def _as_date(value) -> date:
    return value if isinstance(value, date) else date.fromisoformat(str(value)[:10])


def applies(budget: dict, expense: dict) -> bool:
    start, end = parse_period(budget["period"])
    if not start <= _as_date(expense["date"]) <= end:
        return False
    return all(budget.get(scope) in (None, "") or budget[scope] == expense.get(scope)
               for scope in ("category_id", "project_id", "department"))


def position(budget: dict, expenses: list[dict], policy: Policy, candidate: dict | None = None) -> dict:
    """The budget's standing. ``candidate`` is an expense being routed; it is counted once, on top."""
    committed = pending = Decimal(0)
    for exp in expenses:
        if candidate is not None and exp["id"] == candidate["id"] or not applies(budget, exp):
            continue
        if exp["status"] in COMMITTED_STATUSES:
            committed += Decimal(str(exp["base_amount"]))
        elif exp["status"] in PENDING_STATUSES:
            pending += Decimal(str(exp["base_amount"]))
    extra = Decimal(str(candidate["base_amount"])) if candidate is not None and applies(budget, candidate) else Decimal(0)
    amount = Decimal(str(budget["amount"]))
    including = committed + extra
    pct = (including / amount * 100).quantize(Decimal("0.01")) if amount > 0 else Decimal(0)
    state = OVER if pct >= policy.budget_block_pct else WARN if pct >= policy.budget_warn_pct else OK
    return {"budget_id": budget["budget_id"], "period": budget["period"], "category_id": budget.get("category_id"),
            "project_id": budget.get("project_id"), "department": budget.get("department"), "amount": amount,
            "committed": committed, "pending": pending, "remaining": amount - committed,
            "committed_including_candidate": including, "pct": pct, "state": state}


def replay_budgets(events: list[dict]) -> dict[str, dict]:
    """Current budgets, derived from ``budget.set`` and ``budget.removed`` events (the latest event wins)."""
    out: dict[str, dict] = {}
    for ev in events:
        if ev["type"] == "budget.set":
            p = ev["payload"]
            out[ev["expense_id"]] = {"budget_id": ev["expense_id"], "amount": Decimal(str(p["amount"])),
                                     "period": p["period"], "category_id": p.get("category_id"),
                                     "project_id": p.get("project_id"), "department": p.get("department"),
                                     "currency": p.get("currency"), "set_by": ev["actor"], "seq": ev["seq"]}
        elif ev["type"] == "budget.removed":
            out.pop(ev["expense_id"], None)
    return out
