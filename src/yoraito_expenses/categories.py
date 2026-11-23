"""Expense categories and vendor-based category suggestions.

Categories and vendor rules are kept as events in the audit log (like budgets), so every change is attributable.
A category can carry a GL account code (for later accounting export) and a per-expense limit, which feeds the
existing policy flag.

``suggest_category`` is deterministic and explains itself, in this order:

1. an explicit **vendor rule** (a finance-defined text match such as ``uber`` -> Travel); the longest matching
   pattern wins;
2. **history**: the category this company has most often used for a similar vendor.

It only suggests. The person submitting the expense chooses, exactly as with OCR (docs/decisions.md D6).
"""

from __future__ import annotations

import re
from collections import Counter
from decimal import Decimal

from .duplicates import similar_vendor

_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
# A chart-of-accounts code such as 6200, 6200-100 or 6200.10. Starts with a letter or digit (so it can never be read as a
# spreadsheet formula), is short, and has no spaces: what accounting software accepts as an account number.
_GL = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,31}$")


def check_id(category_id: str) -> str:
    if not _ID.match(category_id or ""):
        raise ValueError("a category id uses lowercase letters, digits, '-' and '_' (max 64)")
    return category_id


def _norm(text: str | None) -> str:
    return "".join(c for c in (text or "").casefold() if c.isalnum())


def replay_categories(events: list[dict]) -> tuple[dict[str, dict], dict[str, dict]]:
    """Current ``(categories, vendor_rules)`` from the events; the latest event for an id wins."""
    cats: dict[str, dict] = {}
    rules: dict[str, dict] = {}
    for ev in events:
        kind, eid, p = ev["type"], ev["expense_id"], ev["payload"]
        if kind == "category.set":
            limit = p.get("limit_amount")
            cats[eid] = {"category_id": eid, "name": p["name"], "parent_id": p.get("parent_id"),
                         "gl_account_code": p.get("gl_account_code"), "color": p.get("color"), "icon": p.get("icon"),
                         "limit_amount": Decimal(str(limit)) if limit is not None else None,
                         "set_by": ev["actor"], "seq": ev["seq"]}
        elif kind == "category.removed":
            cats.pop(eid, None)
        elif kind == "vendor_rule.set":
            rules[eid] = {"rule_id": eid, "pattern": p["pattern"], "category_id": p["category_id"],
                          "set_by": ev["actor"], "seq": ev["seq"]}
        elif kind == "vendor_rule.removed":
            rules.pop(eid, None)
    return cats, rules


def check_gl_code(code: str | None) -> str | None:
    """The trimmed GL account code, or None if there is none. Refuses anything that is not a plausible account code."""
    code = (code or "").strip()
    if not code:
        return None
    if not _GL.match(code):
        raise ValueError("a GL account code uses letters, digits and . - _ : / only, starts with a letter or digit, max 32")
    return code


def effective_gl_codes(categories: dict[str, dict]) -> dict[str, str | None]:
    """The GL code each category books to: its own, else the nearest parent's, else None (uncoded)."""
    out: dict[str, str | None] = {}
    for cid in categories:
        current, seen, code = cid, set(), None
        while current is not None and current in categories and current not in seen:
            seen.add(current)
            code = categories[current].get("gl_account_code")
            if code:
                break
            current = categories[current].get("parent_id")
        out[cid] = code or None
    return out


def check_parent(categories: dict[str, dict], category_id: str, parent_id: str | None) -> None:
    """The parent must exist and following parents from it must never lead back to ``category_id``."""
    if parent_id is None:
        return
    if parent_id == category_id:
        raise ValueError("a category cannot be its own parent")
    if parent_id not in categories:
        raise ValueError(f"unknown parent category {parent_id!r}")
    seen, current = set(), parent_id
    while current is not None:
        if current == category_id or current in seen:
            raise ValueError("that parent would make a loop of categories")
        seen.add(current)
        current = categories[current].get("parent_id")


def suggest_category(vendor: str | None, rules: dict[str, dict], categories: dict[str, dict],
                     expenses: list[dict]) -> dict | None:
    """``{"category_id", "confidence", "reason"}`` for ``vendor``, or ``None`` when nothing is known."""
    text = _norm(vendor)
    if not text:
        return None
    matching = [r for r in rules.values() if _norm(r["pattern"]) and _norm(r["pattern"]) in text
                and r["category_id"] in categories]
    if matching:
        best = max(matching, key=lambda r: (len(_norm(r["pattern"])), r["seq"]))
        return {"category_id": best["category_id"], "confidence": "high",
                "reason": f"vendor rule: {best['pattern']!r}"}
    used = Counter(e["category_id"] for e in expenses
                   if e.get("category_id") in categories and e.get("status") != "void"
                   and similar_vendor(vendor, e.get("vendor")))
    if used:
        category_id, count = used.most_common(1)[0]
        return {"category_id": category_id, "confidence": "medium",
                "reason": f"used for this vendor {count} time{'s' if count != 1 else ''} before"}
    return None
