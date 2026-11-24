"""Who may read what, once people sign in as themselves (``YORAITO_EXPENSES_AUTH=users``).

Signing in proves who someone is; without this it would change nothing about what they can read, because every read
endpoint returned everything. The rules are deliberately few, because there is no team or org-chart model to be cleverer with:

* You always see your own expenses, and nobody else sees your **drafts**: a draft is a private working copy.
* Finance, the CFO and admins also see everyone's expenses once they are submitted (anything past draft), because paying and
  auditing need exactly that. Employees see only their own.
* Managers see the submitted expenses of **their team**: the people who report to them, directly or through other managers
  (see ``Team``). A person with no manager assigned is nobody's report, so a manager sees their expenses as before; assigning
  managers narrows who sees whose, it never hides an expense from the person it belongs to.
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
SEE_ALL = frozenset({"finance", "cfo", "admin"})  # ...all of them, rather than their team's
HANDLES_MONEY = frozenset({"finance", "cfo", "admin"})  # may read payment batches and every payout


class Team:
    """Who reports to whom, as far as reading is concerned.

    ``chain_of(owner)`` is the managers above ``owner``, nearest first (empty if nobody was assigned). ``acting_for`` is everyone
    whose manager authority this reader holds: themselves, and anyone who has delegated their manager role to them for now.
    """

    def __init__(self, chain_of, acting_for: Iterable[str]) -> None:
        self.chain_of = chain_of
        self.acting_for = set(acting_for)

    def covers(self, owner: str) -> bool:
        chain = self.chain_of(owner)
        return not chain or bool(self.acting_for & set(chain))


def can_see(user_id: str, roles: Iterable[str], expense: dict, team: Team | None = None) -> bool:
    """May this person read this expense?"""
    if expense["owner"] == user_id:
        return True
    if expense["status"] == "draft":
        return False
    wanted = set(roles)
    if SEE_ALL & wanted:
        return True
    if "manager" in wanted:
        return team is None or team.covers(expense["owner"])
    return False


def visible(user_id: str, roles: Iterable[str], expenses: Iterable[dict], team: Team | None = None) -> list[dict]:
    wanted = set(roles)
    return [e for e in expenses if can_see(user_id, wanted, e, team)]


def sees_budgets(roles: Iterable[str]) -> bool:
    return bool(SEE_OTHERS & set(roles))


def sees_payments(roles: Iterable[str]) -> bool:
    return bool(HANDLES_MONEY & set(roles))


def can_see_receipt(user_id: str, roles: Iterable[str], sha: str, uploaders: Iterable[str], expenses: Iterable[dict],
                    team: Team | None = None) -> bool:
    """A receipt is readable by whoever uploaded it, and by anyone who may read an expense that uses it."""
    if user_id in set(uploaders):
        return True
    wanted = set(roles)
    return any(e.get("receipt_sha256") == sha and can_see(user_id, wanted, e, team) for e in expenses)
