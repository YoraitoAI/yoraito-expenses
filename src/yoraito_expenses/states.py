"""The expense lifecycle as an explicit state machine.

Every status change goes through :func:`check_transition`. Anything not listed
here is refused, so an expense can never jump from ``draft`` to ``paid``.
"""

from __future__ import annotations

DRAFT = "draft"
SUBMITTED = "submitted"
APPROVED = "approved"
REJECTED = "rejected"
SCHEDULED = "scheduled"
PAID = "paid"
VOID = "void"

STATUSES = (DRAFT, SUBMITTED, APPROVED, REJECTED, SCHEDULED, PAID, VOID)

# action -> (allowed from-statuses, resulting status)
TRANSITIONS: dict[str, tuple[frozenset[str], str]] = {
    "submit": (frozenset({DRAFT}), SUBMITTED),
    "recall": (frozenset({SUBMITTED}), DRAFT),
    "approve": (frozenset({SUBMITTED}), APPROVED),  # only once the last level has approved
    "reject": (frozenset({SUBMITTED}), REJECTED),
    "resubmit": (frozenset({REJECTED}), DRAFT),
    "schedule": (frozenset({APPROVED}), SCHEDULED),
    "unschedule": (frozenset({SCHEDULED}), APPROVED),
    "pay": (frozenset({SCHEDULED}), PAID),
    "void": (frozenset({DRAFT, REJECTED}), VOID),
}

# A period-closed or paid expense is final: money has moved.
TERMINAL = frozenset({PAID, VOID})


class TransitionError(ValueError):
    """The action is not allowed from the expense's current status."""


def check_transition(status: str, action: str) -> str:
    """Return the status ``action`` leads to, or raise :class:`TransitionError`."""
    if action not in TRANSITIONS:
        raise TransitionError(f"unknown action {action!r}")
    allowed, result = TRANSITIONS[action]
    if status not in allowed:
        raise TransitionError(f"cannot {action} an expense that is {status}")
    return result
