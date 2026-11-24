"""Trips: a request to travel, approved before the money is spent, and the expenses that belong to it.

A trip has a traveller, where and when, a purpose and an optional budget (in the company's base currency). It is requested
by the traveller and approved or rejected by someone else (a manager, finance, CFO or admin; never the traveller, while
segregation of duties is on). Once approved, the traveller can put expenses on it, and each trip shows what has been spent
against its budget.

Expenses link to a trip with ``trip_id``. The rules are strict where a wrong link would mislead and loose where real life is
messy: the trip must be the expense owner's own and approved, and the expense date must fall within a week of the trip
(``WINDOW_DAYS``: a taxi home after midnight, a hotel invoiced after checkout). Going over a trip's budget does not block an
expense; it puts a visible flag on it for the approver, the same way a budget or category limit does.

Trips are events (``trip.requested``, ``trip.approved``, ``trip.rejected``, ``trip.cancelled``) so every decision is in the audit
trail. This module only reads them.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

MAX_DAYS = 90        # one trip; longer is a posting, not a trip
WINDOW_DAYS = 7      # an expense may be dated this far outside the trip and still belong to it
REQUESTED, APPROVED, REJECTED, CANCELLED = "requested", "approved", "rejected", "cancelled"
COUNTED = ("submitted", "approved", "scheduled", "paid")  # statuses that count as spend against a budget
APPROVERS = frozenset({"manager", "finance", "cfo", "admin"})


def replay(events: list[dict]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for ev in events:
        t, p, tid = ev["type"], ev["payload"], ev["expense_id"]
        if t == "trip.requested":
            out[tid] = {"trip_id": tid, "owner": ev["actor"], "name": p["name"], "destination": p["destination"],
                        "start": str(p["start"])[:10], "end": str(p["end"])[:10], "purpose": p.get("purpose", ""),
                        "budget": p.get("budget"), "status": REQUESTED, "requested_at": ev["ts"], "decided_by": None,
                        "decision_comment": "", "decided_at": None}
        elif tid in out:
            trip = out[tid]
            if t == "trip.approved":
                trip.update(status=APPROVED, decided_by=ev["actor"], decision_comment=p.get("comment", ""), decided_at=ev["ts"])
            elif t == "trip.rejected":
                trip.update(status=REJECTED, decided_by=ev["actor"], decision_comment=p.get("comment", ""), decided_at=ev["ts"])
            elif t == "trip.cancelled":
                trip["status"] = CANCELLED
    return out


def window(trip: dict) -> tuple[date, date]:
    return (date.fromisoformat(trip["start"]) - timedelta(days=WINDOW_DAYS), date.fromisoformat(trip["end"]) + timedelta(days=WINDOW_DAYS))


def summarize(trip: dict, expenses: list[dict], *, owner_view: bool) -> dict:
    """What has been spent on a trip. Drafts are private to the traveller, so only the traveller sees them counted."""
    mine = [e for e in expenses if e.get("trip_id") == trip["trip_id"] and e["status"] != "void" and e["status"] != "rejected"]
    spent = sum((Decimal(str(e["base_amount"])) for e in mine if e["status"] in COUNTED), Decimal(0))
    drafts = [e for e in mine if e["status"] == "draft"]
    out = {"spent": spent, "expense_count": sum(1 for e in mine if e["status"] in COUNTED), "budget": trip["budget"],
           "remaining": None, "over_budget": False}
    if trip["budget"] is not None:
        out["remaining"] = Decimal(str(trip["budget"])) - spent
        out["over_budget"] = out["remaining"] < 0
    if owner_view:
        out["draft_count"] = len(drafts)
        out["draft_total"] = sum((Decimal(str(e["base_amount"])) for e in drafts), Decimal(0))
    return out
