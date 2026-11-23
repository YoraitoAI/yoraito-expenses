"""What happened that concerns one person: the activity feed.

It is derived from the event log on request, nothing is stored, so it can never disagree with the audit trail and
there is no separate "notification" state to keep consistent. A person is told about what other people did to
*their* expenses (approved, rejected, scheduled, paid, voided), about approvals made on their behalf under a
delegation, and about delegations given to them or taken back. Their own actions are not echoed back to them.

Which items are new is the reader's business: each item carries the log's sequence number, which only goes up, so the
browser remembers the highest one it has shown and counts the rest as unread.
"""

from __future__ import annotations

from datetime import date

SYSTEM_PREFIX = "system:"
LIMIT = 50


def _who(actor: str) -> str:
    return "the system" if actor.startswith(SYSTEM_PREFIX) else actor


def _what(exp: dict) -> str:
    vendor = exp.get("vendor") or "expense"
    return f"{vendor} ({exp['base_amount']} {exp['base_currency']})"


def _day(value) -> str:
    return value.isoformat() if isinstance(value, date) else str(value)[:10]


def feed(events: list[dict], expenses: dict[str, dict], user: str, *, limit: int = LIMIT) -> list[dict]:
    """Items for ``user``, newest first: ``{seq, ts, kind, expense_id, text}`` (``expense_id`` is None for delegations)."""
    mine = {eid for eid, e in expenses.items() if e["owner"] == user}
    delegations: dict[str, dict] = {}
    out: list[dict] = []
    # The approval that completes an expense is followed at once by "approved": one item is enough, so it is folded in.
    completing = {a["seq"] for a, b in zip(events, events[1:])
                  if a["type"] == "expense.approval" and b["type"] == "expense.approved" and a["expense_id"] == b["expense_id"]
                  and not b["payload"].get("auto")}

    def add(ev: dict, kind: str, text: str, expense_id: str | None = None) -> None:
        out.append({"seq": ev["seq"], "ts": ev["ts"], "kind": kind, "expense_id": expense_id, "text": text})

    for ev in events:
        etype, eid, p, actor = ev["type"], ev["expense_id"], ev["payload"], ev["actor"]
        if etype == "delegation.set":
            delegations[eid] = {"delegator": actor, "delegate": p["delegate"], "role": p["role"]}
            if p["delegate"] == user and actor != user:
                add(ev, "delegation", f"{actor} delegated the {p['role']} role to you, {_day(p['start'])} to {_day(p['end'])}")
            continue
        if etype == "delegation.revoked":
            d = delegations.get(eid)
            if d and d["delegate"] == user and actor != user:
                add(ev, "delegation", f"{actor} took back the {d['role']} role they had delegated to you")
            continue
        exp = expenses.get(eid)
        if exp is None:
            continue
        if etype == "expense.approval" and p.get("on_behalf_of") == user and actor != user:
            add(ev, "proxy", f"{actor} approved {exp['owner']}'s {_what(exp)} on your behalf", eid)
        if eid not in mine or actor == user:
            continue
        if etype == "expense.approval":
            via = f", for {p['on_behalf_of']}" if p.get("on_behalf_of") else ""
            done = ", and it is fully approved" if ev["seq"] in completing else ""
            add(ev, "approval", f"{actor} approved your {_what(exp)} at the {p['role']} step{via}{done}", eid)
        elif etype == "expense.approved" and p.get("auto"):
            add(ev, "approved", f"Your {_what(exp)} was approved automatically", eid)
        elif etype == "expense.rejected":
            reason = f": {p['comment']}" if p.get("comment") else ""
            add(ev, "rejected", f"{_who(actor)} rejected your {_what(exp)}{reason}", eid)
        elif etype == "expense.scheduled":
            add(ev, "scheduled", f"Your {_what(exp)} is scheduled for payment on {_day(p['scheduled_date'])} by {p['method']}", eid)
        elif etype == "expense.paid":
            ref = f", reference {p['reference']}" if p.get("reference") else ""
            add(ev, "paid", f"Your {_what(exp)} was paid on {_day(p['paid_date'])}{ref}", eid)
        elif etype == "expense.voided":
            add(ev, "voided", f"{_who(actor)} voided your {_what(exp)}", eid)

    return sorted(out, key=lambda i: i["seq"], reverse=True)[:limit]
