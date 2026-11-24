"""Delegation: a person who can approve hands that authority to someone else for a stretch of dates (leave, travel).

A delegation is one approving role (manager, finance or cfo) that the delegator holds, given to one other person from
``start`` to ``end`` inclusive. While it is in force the delegate can decide the steps that need that role, and the
approval is recorded under the delegate's own name with ``on_behalf_of`` naming the delegator, so the history shows
who actually decided and whose authority they used.

It never weakens segregation of duties (see ``Delegations.usable``): a delegate cannot decide an expense that its
delegator owns or has already approved, because that would let a person approve their own claim, or two levels of
one claim, through a proxy. Admin is not delegable.

Delegations are events (``delegation.set``, ``delegation.revoked``) like budgets, so they are in the audit trail.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date

DELEGABLE_ROLES = ("manager", "finance", "cfo")
MAX_DAYS = 90  # a delegation is for an absence, not a permanent hand-over (make that a role change instead)


def replay_delegations(events: list[dict]) -> dict[str, dict]:
    """Every delegation ever made, with whether it was revoked. Status against a date comes from :func:`status`."""
    out: dict[str, dict] = {}
    for ev in events:
        if ev["type"] == "delegation.set":
            p = ev["payload"]
            out[ev["expense_id"]] = {"delegation_id": ev["expense_id"], "delegator": ev["actor"],
                                     "delegate": p["delegate"], "role": p["role"], "start": str(p["start"])[:10],
                                     "end": str(p["end"])[:10], "created_at": ev["ts"], "revoked_by": None,
                                     "revoked_at": None}
        elif ev["type"] == "delegation.revoked" and ev["expense_id"] in out:
            out[ev["expense_id"]].update(revoked_by=ev["actor"], revoked_at=ev["ts"])
    return out


def status(d: dict, on: date) -> str:
    """``revoked``, ``upcoming``, ``active`` or ``expired`` as of ``on``."""
    if d["revoked_by"]:
        return "revoked"
    if on < date.fromisoformat(d["start"]):
        return "upcoming"
    return "active" if on <= date.fromisoformat(d["end"]) else "expired"


def usable(delegations: dict[str, dict], delegate: str, role: str, on: date, *, owner: str,
           people_who_decided: list[str], segregation: bool,
           accept: Callable[[dict], str | None] | None = None) -> tuple[dict | None, str | None]:
    """The delegation that lets ``delegate`` decide a step needing ``role`` on an expense, or why none can.

    ``people_who_decided`` is everyone who already approved it, including those whose authority was used by a proxy.
    ``accept`` may veto a delegation for a reason of its own (a team rule: the delegator is not above the owner); a delegate
    holding several delegations gets whichever one it does not veto. Returns ``(delegation, None)``, or ``(None, reason)``
    where the reason is None if there was no delegation at all.
    """
    reason = None
    for d in delegations.values():
        if d["delegate"] != delegate or d["role"] != role or status(d, on) != "active":
            continue
        if segregation and d["delegator"] == owner:
            reason = f"{d['delegator']} delegated to you, but it is their own expense, so you cannot decide it for them"
        elif segregation and d["delegator"] in people_who_decided:
            reason = f"{d['delegator']} delegated to you, but they already approved this expense at another level"
        elif accept is not None and (why := accept(d)):
            reason = why
        else:
            return d, None
    return None, reason
