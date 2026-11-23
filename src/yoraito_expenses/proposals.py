"""Proposals: how an AI client changes anything (docs/decisions.md D7: AI proposes, a human approves).

A proposal records *what* would be done, *for whom* and *by whom it was suggested*, and does nothing. It only takes
effect when the person it is for approves it, through the daemon's own API. The MCP server (a later PR) has tools to
propose and to read, and deliberately none to approve.

Proposals are events in the audit log (``proposal.created`` / ``.approved`` / ``.rejected``), so what the AI
suggested, who approved it and what it produced are all in the hash chain.

Two actions exist so far, both of which only touch *drafts*; submitting, approving, paying and every other control
step stay with people and their roles:

* ``create_expense``: a new draft expense;
* ``update_draft``: change the category, vendor, description, department or project of an existing draft.
"""

from __future__ import annotations

from datetime import date

from .money import parse_amount

PENDING, APPROVED, REJECTED = "pending", "approved", "rejected"
UPDATABLE = ("category_id", "vendor", "description", "department", "project_id")
_CREATE_REQUIRED = ("amount", "currency", "vendor", "date")
_CREATE_OPTIONAL = ("category_id", "description", "department", "project_id", "fx_rate")


def validate(action: str, payload: dict) -> dict:
    """Check a proposal's payload and return a cleaned copy. Raises ``ValueError`` with a message the AI can act on."""
    if action == "create_expense":
        missing = [k for k in _CREATE_REQUIRED if payload.get(k) in (None, "")]
        if missing:
            raise ValueError(f"create_expense needs: {', '.join(missing)}")
        parse_amount(payload["amount"])  # refuses floats and garbage
        date.fromisoformat(str(payload["date"]))
        if len(str(payload["currency"])) != 3:
            raise ValueError("currency must be a 3-letter code")
        return {k: payload[k] for k in (*_CREATE_REQUIRED, *_CREATE_OPTIONAL) if payload.get(k) is not None}
    if action == "update_draft":
        if not payload.get("expense_id"):
            raise ValueError("update_draft needs: expense_id")
        changes = {k: payload[k] for k in UPDATABLE if k in payload}
        if not changes:
            raise ValueError(f"update_draft needs at least one of: {', '.join(UPDATABLE)}")
        return {"expense_id": payload["expense_id"], **changes}
    raise ValueError(f"unknown action {action!r}; known: create_expense, update_draft")


def replay_proposals(events: list[dict]) -> dict[str, dict]:
    """Every proposal with its current status, derived only from the events."""
    out: dict[str, dict] = {}
    for ev in events:
        kind, pid, p = ev["type"], ev["expense_id"], ev["payload"]
        if kind == "proposal.created":
            out[pid] = {"proposal_id": pid, "action": p["action"], "payload": p["payload"], "summary": p.get("summary", ""),
                        "on_behalf_of": p["on_behalf_of"], "proposed_by": ev["actor"], "status": PENDING,
                        "created_at": ev["ts"], "decided_by": None, "decided_at": None, "comment": None, "result": None}
        elif kind in ("proposal.approved", "proposal.rejected") and pid in out:
            out[pid].update(status=APPROVED if kind == "proposal.approved" else REJECTED, decided_by=ev["actor"],
                            decided_at=ev["ts"], comment=p.get("comment"), result=p.get("result"))
    return out
