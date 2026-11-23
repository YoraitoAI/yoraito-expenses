"""Approval routing and control rules, as pure functions.

Nothing here touches storage or the clock, so every rule is easy to test and
the result for the same inputs is always the same. AI never decides routing.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

EMPLOYEE, MANAGER, FINANCE, CFO, ADMIN = "employee", "manager", "finance", "cfo", "admin"
ROLES = (EMPLOYEE, MANAGER, FINANCE, CFO, ADMIN)


class PolicyError(ValueError):
    """A control rule forbids the action."""


@dataclass(frozen=True)
class Policy:
    """Company-wide settings, in the company's base currency."""

    auto_approve_limit: Decimal = Decimal("0")  # 0 turns auto-approval off
    manager_limit: Decimal = Decimal("500")  # above this, finance must also approve
    finance_limit: Decimal = Decimal("5000")  # above this, the CFO must also approve
    receipt_required_over: Decimal = Decimal("25")
    budget_warn_pct: Decimal = Decimal("80")
    budget_block_pct: Decimal = Decimal("100")  # at or over this, one more approval level
    segregation_of_duties: bool = True  # turn off only for single-person installs
    category_limits: dict[str, Decimal] = field(default_factory=dict)
    mileage_rate: Decimal = Decimal("0")  # base currency per mileage_unit; 0 means mileage claims are not set up
    mileage_unit: str = "km"


@dataclass(frozen=True)
class BudgetStatus:
    """Budget position *after* counting this expense: spent plus approved-unpaid plus this one."""

    amount: Decimal
    committed: Decimal  # includes the expense being routed


def budget_pct(status: BudgetStatus) -> Decimal:
    if status.amount <= 0:
        return Decimal(0)
    return (status.committed / status.amount * 100).quantize(Decimal("0.01"))


def required_levels(base_amount: Decimal, policy: Policy, budget: BudgetStatus | None = None) -> list[str]:
    """The roles that must approve, in order. An empty list means auto-approve.

    Deterministic: only the amount in base currency, the policy and the budget
    position decide.
    """
    if base_amount < 0:
        raise ValueError("expense amount cannot be negative")
    over_budget = budget is not None and budget_pct(budget) >= policy.budget_block_pct
    if 0 < base_amount <= policy.auto_approve_limit and not over_budget:
        return []
    levels = [MANAGER]
    if base_amount > policy.manager_limit:
        levels.append(FINANCE)
    if base_amount > policy.finance_limit:
        levels.append(CFO)
    if over_budget and FINANCE not in levels:
        levels.append(FINANCE)
    return levels


def policy_flags(base_amount: Decimal, category_id: str | None, has_receipt: bool, policy: Policy,
                 budget: BudgetStatus | None = None) -> list[str]:
    """Issues to show to the submitter and approvers right when they arise."""
    flags = []
    if not has_receipt and base_amount > policy.receipt_required_over:
        flags.append(f"receipt required over {policy.receipt_required_over}")
    limit = policy.category_limits.get(category_id or "")
    if limit is not None and base_amount > limit:
        flags.append(f"over the {category_id} category limit of {limit}")
    if budget is not None:
        pct = budget_pct(budget)
        if pct >= policy.budget_block_pct:
            flags.append(f"budget at {pct}%: extra approval level added")
        elif pct >= policy.budget_warn_pct:
            flags.append(f"budget at {pct}%")
    return flags


def check_can_submit(user_id: str, expense_owner: str) -> None:
    if user_id != expense_owner:
        raise PolicyError("only the expense's owner can submit it")


def check_can_approve(approver_id: str, owner_id: str, previous_approvers: list[str], approver_roles: set[str],
                      required_role: str, policy: Policy) -> None:
    """Segregation of duties and role check for one approval step."""
    if required_role not in approver_roles and ADMIN not in approver_roles:
        raise PolicyError(f"this step needs the {required_role} role")
    if policy.segregation_of_duties:
        if approver_id == owner_id:
            raise PolicyError("nobody can approve their own expense")
        if approver_id in previous_approvers:
            raise PolicyError("one person cannot approve two levels of the same expense")


def check_can_pay(payer_id: str, owner_id: str, approvers: list[str], payer_roles: set[str], policy: Policy) -> None:
    if FINANCE not in payer_roles and ADMIN not in payer_roles:
        raise PolicyError("only finance can schedule or record a payment")
    if policy.segregation_of_duties and (payer_id == owner_id or payer_id in approvers):
        raise PolicyError("the person paying cannot be the expense's owner or one of its approvers")
