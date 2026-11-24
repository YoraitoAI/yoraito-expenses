"""Who may read what, once people sign in as themselves (``YORAITO_EXPENSES_AUTH=users``).

Signing in proves who someone is; without this it would change nothing about what they can read, because every read
endpoint returned everything. The rules are deliberately few, because there is no team or org-chart model to be cleverer with:

* You always see your own expenses, and nobody else sees your **drafts**: a draft is a private working copy.
* Managers, finance, the CFO and admins also see everyone's expenses once they are submitted (anything past draft),
  because approving and paying need exactly that. Employees see only their own.
* A delegate holds the delegated role for as long as the delegation is in force, so they see what that role sees.
* Money in aggregate (budgets, payment batches) is for the roles that handle it: budgets for managers and above, payment
  batches for finance, the CFO and admins.
* Everything that adds expenses up (the summary, the spend report, the CSV and Excel exports, the PDF report) is computed from
  what the reader may see, so a total can never reveal an expense the list would hide.

The daemon applies these only when people are signed in. In the single-machine headers mode nobody is proven to be anyone,
so there is nothing to scope by and everything stays visible, as before.
"""

from __future__ import annotations

from collections.abc import Iterable

SEE_OTHERS = frozenset({"manager", "finance", "cfo", "admin"})  # may read other people's submitted expenses
HANDLES_MONEY = frozenset({"finance", "cfo", "admin"})  # may read payment batches and every payout


def can_see(user_id: str, roles: Iterable[str], expense: dict) -> bool:
    """May this person read this expense?"""
    if expense["owner"] == user_id:
        return True
    if expense["status"] == "draft":
        return False
    return bool(SEE_OTHERS & set(roles))


def visible(user_id: str, roles: Iterable[str], expenses: Iterable[dict]) -> list[dict]:
    wanted = set(roles)
    return [e for e in expenses if can_see(user_id, wanted, e)]


def sees_budgets(roles: Iterable[str]) -> bool:
    return bool(SEE_OTHERS & set(roles))


def sees_payments(roles: Iterable[str]) -> bool:
    return bool(HANDLES_MONEY & set(roles))


def can_see_receipt(user_id: str, roles: Iterable[str], sha: str, uploaders: Iterable[str], expenses: Iterable[dict]) -> bool:
    """A receipt is readable by whoever uploaded it, and by anyone who may read an expense that uses it."""
    if user_id in set(uploaders):
        return True
    wanted = set(roles)
    return any(e.get("receipt_sha256") == sha and can_see(user_id, wanted, e) for e in expenses)
