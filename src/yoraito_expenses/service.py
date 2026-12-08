"""Expense lifecycle operations.

State is never stored directly: it is :func:`replay` of the event log. Every
operation checks the state machine and the control rules (:mod:`policy`)
*before* appending its event, so a refused action leaves no trace but the
exception.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timezone
from decimal import Decimal

from . import policy as pol
from . import budgets as bud
from . import categories as cat
from . import cards
from . import delegations as dele
from . import journals
from . import trips
from . import proposals as prop
from . import states
from .duplicates import find_duplicates
from .events import EventLog
from .money import allocate, convert, parse_amount, round_money
from .policy import BudgetStatus, Policy

SYSTEM_ACTOR = "system:auto-approve"
MAX_DISTANCE = Decimal("10000")  # one claim; a typo like 1000000 km is refused, not paid


class NotFound(KeyError):
    pass


@dataclass(frozen=True)
class Actor:
    user_id: str
    roles: frozenset[str] = field(default_factory=lambda: frozenset({pol.EMPLOYEE}))

    @classmethod
    def of(cls, user_id: str, *roles: str) -> "Actor":
        return cls(user_id, frozenset(roles or (pol.EMPLOYEE,)))


# ── projection ──────────────────────────────────────────────────────────────

_DECIMAL_KEYS = {"amount", "base_amount", "fx_rate"}


def _revive(payload: dict) -> dict:
    """The log stores Decimals as text; turn the money fields back into Decimals."""
    out = {}
    for key, value in payload.items():
        if key in _DECIMAL_KEYS and value is not None:
            out[key] = Decimal(str(value))
        elif key == "splits" and value:
            out[key] = [{**s, "amount": Decimal(str(s["amount"]))} for s in value]
        else:
            out[key] = value
    return out


def replay(events: list[dict]) -> dict[str, dict]:
    """Current state of every expense, derived only from the events."""
    out: dict[str, dict] = {}
    for ev in events:
        etype, eid, p = ev["type"], ev["expense_id"], _revive(ev["payload"])
        if etype == "expense.created":
            out[eid] = {"id": eid, "owner": ev["actor"], "status": states.DRAFT, "approvals": [], "levels": [],
                        "flags": [], "batch_id": None, "paid_date": None, "created_at": ev["ts"],
                        "updated_at": ev["ts"], "events": 1, **p}
            continue
        exp = out.get(eid)
        if exp is None:  # batch events and the like
            continue
        exp["updated_at"], exp["events"] = ev["ts"], exp["events"] + 1
        if etype == "expense.updated":
            exp.update(p)
        elif etype == "expense.submitted":
            exp.update(status=states.SUBMITTED, levels=p["levels"], flags=p["flags"], base_amount=p["base_amount"],
                       approvals=[], duplicates=p.get("duplicates", []))
        elif etype == "expense.approval":
            exp["approvals"].append({"approver": ev["actor"], "ts": ev["ts"], **p})
        elif etype == "expense.approved":
            exp["status"] = states.APPROVED
        elif etype == "expense.rejected":
            exp.update(status=states.REJECTED, reject_reason=p["comment"], rejected_by=ev["actor"])
        elif etype == "expense.recalled":
            exp["status"] = states.DRAFT
        elif etype == "expense.resubmitted":
            exp.update(status=states.DRAFT, approvals=[], levels=[])
        elif etype == "expense.scheduled":
            exp.update(status=states.SCHEDULED, batch_id=p["batch_id"], scheduled_date=p["scheduled_date"],
                       method=p["method"], scheduled_by=ev["actor"])
        elif etype == "expense.unscheduled":
            exp.update(status=states.APPROVED, batch_id=None)
        elif etype == "expense.paid":
            exp.update(status=states.PAID, paid_date=p["paid_date"], payment_reference=p.get("reference"),
                       paid_by=ev["actor"])
        elif etype == "expense.voided":
            exp["status"] = states.VOID
    return out


# ── service ─────────────────────────────────────────────────────────────────

class ExpenseService:
    def __init__(self, log: EventLog, policy: Policy | None = None, base_currency: str = "USD",
                 budget_lookup: Callable[[dict], BudgetStatus | None] | None = None,
                 chain_of: Callable[[str], list[str]] | None = None) -> None:
        self.log = log
        # who is above a person, nearest first (the account store provides it); with none, nobody has a team and the manager
        # step is open to any manager, exactly as before teams existed
        self.chain_of = chain_of or (lambda user_id: [])
        self.policy = policy or Policy()
        self.base_currency = base_currency.upper()
        self.budget_lookup = budget_lookup or self._budget_lookup

    # reading
    def all(self) -> dict[str, dict]:
        return replay(self.log.read())

    def get(self, expense_id: str) -> dict:
        exp = replay(self.log.read(expense_id)).get(expense_id)
        if exp is None:
            raise NotFound(f"no expense {expense_id}")
        return exp

    # proposals: how an AI client asks for a change; nothing happens until the person it is for approves
    def proposals(self, status: str | None = None) -> list[dict]:
        found = prop.replay_proposals(self.log.read()).values()
        return [p for p in found if status in (None, p["status"])]

    def propose(self, proposed_by: str, on_behalf_of: str, action: str, payload: dict, summary: str = "",
                now: datetime | None = None) -> dict:
        """Record a suggestion. It changes nothing: the expense (or edit) only exists once it is approved."""
        clean = prop.validate(action, payload)
        pid = f"proposal-{uuid.uuid4().hex[:12]}"
        self.log.append("proposal.created", pid, f"proposal:{proposed_by or 'api'}",
                        {"action": action, "payload": clean, "summary": summary[:300], "on_behalf_of": on_behalf_of}, now)
        return prop.replay_proposals(self.log.read())[pid]

    def _pending(self, proposal_id: str, actor: Actor) -> dict:
        found = prop.replay_proposals(self.log.read()).get(proposal_id)
        if found is None:
            raise NotFound(f"no proposal {proposal_id}")
        if found["status"] != prop.PENDING:
            raise states.TransitionError(f"proposal {proposal_id} is already {found['status']}")
        if actor.user_id != found["on_behalf_of"] and pol.ADMIN not in actor.roles:
            raise pol.PolicyError("only the person a proposal is for (or an admin) can decide it")
        return found

    def approve_proposal(self, actor: Actor, proposal_id: str, now: datetime | None = None) -> dict:
        """Carry the proposal out, as the person it is for, then record the approval. If carrying it out fails the
        proposal stays pending and nothing is recorded."""
        found = self._pending(proposal_id, actor)
        owner, data = Actor.of(found["on_behalf_of"]), dict(found["payload"])
        if found["action"] == "create_expense":
            expense = self.create(owner, data.pop("amount"), data.pop("currency"), data.pop("vendor"),
                                  date.fromisoformat(str(data.pop("date"))), **data, now=now)
        else:
            expense = self.update(owner, data.pop("expense_id"), now=now, **data)
        self.log.append("proposal.approved", proposal_id, actor.user_id, {"result": {"expense_id": expense["id"]}}, now)
        return prop.replay_proposals(self.log.read())[proposal_id]

    def reject_proposal(self, actor: Actor, proposal_id: str, comment: str = "", now: datetime | None = None) -> dict:
        self._pending(proposal_id, actor)
        self.log.append("proposal.rejected", proposal_id, actor.user_id, {"comment": comment[:300]}, now)
        return prop.replay_proposals(self.log.read())[proposal_id]

    # corporate-card statements
    CARD_ROLES = frozenset({pol.FINANCE, pol.CFO, pol.ADMIN})

    def card_lines(self) -> dict[str, dict]:
        return cards.replay(self.log.read())

    def _card_line(self, line_id: str) -> dict:
        found = self.card_lines().get(line_id)
        if found is None:
            raise NotFound(f"no card line {line_id}")
        return found

    def _may_decide_line(self, actor: Actor, line: dict) -> None:
        if actor.user_id != line["cardholder"] and not (self.CARD_ROLES & set(actor.roles)):
            raise pol.PolicyError("only the cardholder, or finance, can decide a card charge")

    def import_statement(self, actor: Actor, cardholder: str, data: bytes, *, card_label: str = "", filename: str = "",
                         dayfirst: bool | None = None, charges_negative: bool | None = None,
                         now: datetime | None = None) -> dict:
        if not (self.CARD_ROLES & set(actor.roles)):
            raise pol.PolicyError("only finance can import a card statement")
        cardholder = cardholder.strip()
        if not cardholder:
            raise ValueError("say whose card this statement is for")
        lines = cards.with_ids(cards.parse(data, dayfirst=dayfirst, charges_negative=charges_negative))
        known = self.card_lines()
        fresh = [ln for ln in lines if ln["line_id"] not in known]
        statement_id = f"statement-{uuid.uuid4().hex[:12]}"
        if fresh:
            self.log.append("card.imported", statement_id, actor.user_id,
                            {"cardholder": cardholder, "card_label": card_label.strip()[:60], "filename": filename[:120],
                             "lines": fresh}, now)
        return {"statement_id": statement_id if fresh else None, "imported": len(fresh), "already_imported": len(lines) - len(fresh),
                "credits": sum(1 for ln in fresh if cards.is_credit(ln))}

    def match_card_line(self, actor: Actor, line_id: str, expense_id: str, now: datetime | None = None) -> dict:
        line = self._card_line(line_id)
        self._may_decide_line(actor, line)
        if line["dismissed"]:
            raise ValueError("that charge was dismissed; restore it first")
        if line["expense_id"]:
            raise ValueError("that charge is already matched; undo the match first")
        if cards.is_credit(line):
            raise ValueError("a refund or payment cannot be matched to an expense")
        exp = self.get(expense_id)
        if exp["owner"] != line["cardholder"]:
            raise ValueError("a card charge can only be matched to an expense of the cardholder")
        if exp["status"] == states.VOID:
            raise ValueError("that expense was voided")
        if any(other["expense_id"] == expense_id for other in self.card_lines().values()):
            raise ValueError("that expense is already matched to another charge")
        self.log.append("card.matched", line_id, actor.user_id, {"expense_id": expense_id}, now)
        return self.card_lines()[line_id]

    def unmatch_card_line(self, actor: Actor, line_id: str, now: datetime | None = None) -> dict:
        line = self._card_line(line_id)
        self._may_decide_line(actor, line)
        if not line["expense_id"]:
            raise ValueError("that charge is not matched")
        self.log.append("card.unmatched", line_id, actor.user_id, {}, now)
        return self.card_lines()[line_id]

    def dismiss_card_line(self, actor: Actor, line_id: str, note: str, now: datetime | None = None) -> dict:
        line = self._card_line(line_id)
        self._may_decide_line(actor, line)
        note = note.strip()
        if not note:
            raise ValueError("say why this charge needs no expense")
        if line["dismissed"]:
            raise ValueError("that charge is already dismissed")
        self.log.append("card.dismissed", line_id, actor.user_id, {"note": note[:300]}, now)
        return self.card_lines()[line_id]

    def restore_card_line(self, actor: Actor, line_id: str, now: datetime | None = None) -> dict:
        line = self._card_line(line_id)
        self._may_decide_line(actor, line)
        if not line["dismissed"]:
            raise ValueError("that charge is not dismissed")
        self.log.append("card.restored", line_id, actor.user_id, {}, now)
        return self.card_lines()[line_id]

    # trips
    def trips(self) -> dict[str, dict]:
        return trips.replay(self.log.read())

    def _trip(self, trip_id: str) -> dict:
        found = self.trips().get(trip_id)
        if found is None:
            raise NotFound(f"no trip {trip_id}")
        return found

    def _check_trip(self, owner: str, trip_id: str | None, on: date) -> None:
        if not trip_id:
            return
        trip = self._trip(trip_id)
        if trip["owner"] != owner:
            raise ValueError("that is not your trip")
        if trip["status"] != trips.APPROVED:
            raise ValueError(f"that trip is {trip['status']}; expenses can only go on an approved trip")
        first, last = trips.window(trip)
        if not first <= on <= last:
            raise ValueError(f"the expense is dated {on}, more than {trips.WINDOW_DAYS} days away from the trip "
                             f"({trip['start']} to {trip['end']})")

    def _trip_flags(self, exp: dict, everything: list[dict]) -> list[str]:
        trip = self.trips().get(exp.get("trip_id") or "")
        if trip is None or trip["budget"] is None:
            return []
        others = [e for e in everything if e["id"] != exp["id"]]
        spent = trips.summarize(trip, others, owner_view=False)["spent"] + Decimal(str(exp["base_amount"]))
        if spent > Decimal(str(trip["budget"])):
            return [f"over the trip budget of {trip['budget']} for {trip['name']} (would be {spent})"]
        return []

    def request_trip(self, actor: Actor, name: str, destination: str, start: date, end: date, purpose: str = "",
                     budget=None, now: datetime | None = None) -> dict:
        name, destination = name.strip(), destination.strip()
        if not name or not destination:
            raise ValueError("a trip needs a name and a destination")
        if len(name) > 80 or len(destination) > 80 or len(purpose) > 500:
            raise ValueError("the name and destination can be at most 80 characters and the purpose 500")
        if end < start:
            raise ValueError("the trip ends before it starts")
        if (end - start).days + 1 > trips.MAX_DAYS:
            raise ValueError(f"a trip can last at most {trips.MAX_DAYS} days")
        limit = None
        if budget not in (None, ""):
            limit = parse_amount(budget)
            if limit <= 0:
                raise ValueError("a budget must be more than zero")
            limit = round_money(limit, self.base_currency)
        trip_id = f"trip-{uuid.uuid4().hex[:12]}"
        self.log.append("trip.requested", trip_id, actor.user_id,
                        {"name": name, "destination": destination, "start": start, "end": end, "purpose": purpose.strip(),
                         "budget": None if limit is None else str(limit)}, now)
        return self._trip(trip_id)

    def decide_trip(self, actor: Actor, trip_id: str, approve: bool, comment: str = "", now: datetime | None = None) -> dict:
        trip = self._trip(trip_id)
        if trip["status"] != trips.REQUESTED:
            raise states.TransitionError(f"that trip is already {trip['status']}")
        if not (trips.APPROVERS & set(actor.roles)):
            raise pol.PolicyError("only a manager, finance, the CFO or an admin can decide a trip")
        if self.policy.segregation_of_duties and actor.user_id == trip["owner"]:
            raise pol.PolicyError("nobody can approve their own trip")
        if not approve and not comment.strip():
            raise ValueError("a rejection needs a reason")
        self.log.append("trip.approved" if approve else "trip.rejected", trip_id, actor.user_id, {"comment": comment.strip()[:300]}, now)
        return self._trip(trip_id)

    def cancel_trip(self, actor: Actor, trip_id: str, now: datetime | None = None) -> dict:
        trip = self._trip(trip_id)
        if actor.user_id != trip["owner"] and pol.ADMIN not in actor.roles:
            raise pol.PolicyError("only the traveller, or an admin, can cancel a trip")
        if trip["status"] not in (trips.REQUESTED, trips.APPROVED):
            raise states.TransitionError(f"that trip is already {trip['status']}")
        if any(e.get("trip_id") == trip_id and e["status"] not in ("void", "rejected") for e in self.all().values()):
            raise ValueError("expenses are still on this trip: void them or move them first")
        self.log.append("trip.cancelled", trip_id, actor.user_id, {}, now)
        return self._trip(trip_id)

    # accounting journals
    ACCOUNTING_ROLES = frozenset({pol.FINANCE, pol.CFO, pol.ADMIN})

    def journals(self) -> dict[str, dict]:
        return journals.replay(self.log.read())

    def journal_ready(self, payable: str, start: date | None = None, end: date | None = None) -> tuple[list[dict], list[dict]]:
        """``(entries, skipped)``: the journal entries not yet exported, and the expenses that cannot be posted yet (no GL
        account on their category) with the reason. Skipped ones stay waiting; nothing is posted to a guessed account."""
        done = journals.exported_ids(self.journals())
        codes = cat.effective_gl_codes(self.categories())
        entries, skipped = [], []
        for e in self.with_gl_account(sorted(self.all().values(), key=lambda x: (str(x["date"]), x["created_at"], x["id"]))):
            if e["status"] not in journals.EXPORTABLE or e["id"] in done:
                continue
            day = journals._day(e)
            if (start and day < start) or (end and day > end):
                continue
            entry = journals.entry_for(e, payable, lambda c: codes.get(c or ""))
            if entry is None:
                skipped.append({"id": e["id"], "vendor": e.get("vendor") or "", "owner": e["owner"], "date": str(day),
                                "reason": "its category has no GL account: set one on the category"})
            else:
                entries.append(entry)
        return entries, skipped

    def create_journal(self, actor: Actor, fmt: str, payable: str | None, start: date | None = None, end: date | None = None,
                       now: datetime | None = None) -> dict:
        if not (self.ACCOUNTING_ROLES & set(actor.roles)):
            raise pol.PolicyError("only finance can export a journal")
        if fmt not in journals.FORMATS:
            raise ValueError(f"format must be one of: {', '.join(journals.FORMATS)}")
        account = cat.check_gl_code(payable)
        if account is None:
            raise ValueError("the payable account is not set: set YORAITO_GL_PAYABLE to the GL account the credit side books to "
                             "(for example your employee reimbursements payable account)")
        if start and end and start > end:
            raise ValueError("start is after end")
        entries, skipped = self.journal_ready(account, start, end)
        if not entries:
            why = f" ({len(skipped)} cannot be posted yet: their category has no GL account)" if skipped else ""
            raise ValueError("nothing to export: every approved expense in that range is already in a journal" + why)
        total = sum((Decimal(ln["debit"]) for e in entries for ln in e["lines"]), Decimal(0))
        journal_id = f"journal-{uuid.uuid4().hex[:12]}"
        self.log.append("journal.exported", journal_id, actor.user_id,
                        {"format": fmt, "entries": entries, "total": str(total), "currency": self.base_currency, "payable": account,
                         "start": start, "end": end}, now)
        found = self.journals()[journal_id]
        return {**{k: v for k, v in found.items() if k != "entries"}, "skipped": skipped}


    # delegation
    def delegations(self) -> dict[str, dict]:
        return dele.replay_delegations(self.log.read())

    def delegated_roles(self, user_id: str, now: datetime | None = None) -> set[str]:
        """The approving roles other people have handed to ``user_id`` that are in force today."""
        today = self._today(now)
        return {d["role"] for d in self.delegations().values() if d["delegate"] == user_id and dele.status(d, today) == "active"}

    def delegation_list(self, now: datetime | None = None) -> list[dict]:
        """Every delegation, newest first, each with its ``status`` today (active, upcoming, expired or revoked)."""
        today = self._today(now)
        rows = [{**d, "status": dele.status(d, today)} for d in self.delegations().values()]
        return sorted(rows, key=lambda d: (d["created_at"], d["delegation_id"]), reverse=True)

    def delegate(self, actor: Actor, to: str, role: str, start: date, end: date, now: datetime | None = None) -> dict:
        """Hand one approving role you hold to someone else from ``start`` to ``end`` inclusive."""
        to = to.strip()
        if role not in dele.DELEGABLE_ROLES:
            raise ValueError(f"only these roles can be delegated: {', '.join(dele.DELEGABLE_ROLES)}")
        if role not in actor.roles:
            raise pol.PolicyError(f"you can only delegate a role you hold, and you do not hold {role}")
        if not to:
            raise ValueError("say who you are delegating to")
        if to == actor.user_id:
            raise ValueError("you cannot delegate to yourself")
        if end < start:
            raise ValueError("the end date is before the start date")
        if (end - start).days + 1 > dele.MAX_DAYS:
            raise ValueError(f"a delegation can last at most {dele.MAX_DAYS} days; for longer, change the person's role")
        if end < self._today(now):
            raise ValueError("that period is already over")
        delegation_id = f"delegation-{uuid.uuid4().hex[:12]}"
        self.log.append("delegation.set", delegation_id, actor.user_id,
                        {"delegate": to, "role": role, "start": start, "end": end}, now)
        return next(d for d in self.delegation_list(now) if d["delegation_id"] == delegation_id)

    def revoke_delegation(self, actor: Actor, delegation_id: str, now: datetime | None = None) -> dict:
        """Take a delegation back early. Only the person who gave it, or an admin."""
        found = self.delegations().get(delegation_id)
        if found is None:
            raise NotFound(f"no delegation {delegation_id}")
        if actor.user_id != found["delegator"] and pol.ADMIN not in actor.roles:
            raise pol.PolicyError("only the person who delegated, or an admin, can revoke it")
        if found["revoked_by"]:
            raise ValueError("that delegation is already revoked")
        self.log.append("delegation.revoked", delegation_id, actor.user_id, {}, now)
        return next(d for d in self.delegation_list(now) if d["delegation_id"] == delegation_id)

    @staticmethod
    def _today(now: datetime | None) -> date:
        # Delegation dates are calendar dates the person chose, so the default is
        # the local date, not the UTC date. Near midnight in a non-UTC timezone
        # the two differ and a delegation can look expired or upcoming by a day.
        return (now or datetime.now()).date()

    def acting_for(self, user_id: str, now: datetime | None = None) -> set[str]:
        """Whose manager authority this person holds: their own, and that of anyone who has delegated the manager role to them."""
        today = self._today(now)
        return {user_id} | {d["delegator"] for d in self.delegations().values()
                            if d["delegate"] == user_id and d["role"] == "manager" and dele.status(d, today) == "active"}

    def _team_veto(self, exp: dict, role: str, authority: str) -> str | None:
        """Why ``authority`` (a manager, or the manager a delegate stands in for) may not take this step, or None if they may."""
        if role != pol.MANAGER:
            return None
        chain = self.chain_of(exp["owner"])
        if not chain or authority in chain:
            return None
        return f"{exp['owner']} reports to {chain[0]}: only their managers (or an admin) can take the manager step"

    def _check_team(self, actor: Actor, exp: dict, role: str) -> None:
        """The manager step of an expense belongs to the owner's managers, when the owner has any. A manager outside the chain
        cannot take it; an admin always can. Other steps (finance, CFO) are not about teams. (A delegate is vetted in the
        delegation lookup instead, against the manager they stand in for.)"""
        if pol.ADMIN in actor.roles:
            return
        why = self._team_veto(exp, role, actor.user_id)
        if why:
            raise pol.PolicyError(why)

    @staticmethod
    def _approver_ids(exp: dict) -> list[str]:
        """Everyone who has approved the expense, counting the person whose authority a delegate used as well as the
        delegate, so neither can then decide or pay it again."""
        return [name for a in exp["approvals"] for name in (a["approver"], a.get("on_behalf_of")) if name]

    @staticmethod
    def _proxy_fields(delegation: dict | None) -> dict:
        return {"on_behalf_of": delegation["delegator"], "delegation_id": delegation["delegation_id"]} if delegation else {}

    def _authorise_step(self, actor: Actor, exp: dict, role: str, now: datetime | None) -> dict | None:
        """Check ``actor`` may decide the expense's current step. Returns the delegation used, or None if they have the
        role themselves. A delegate still cannot decide an expense they own or already approved."""
        previous = self._approver_ids(exp)
        try:
            pol.check_can_approve(actor.user_id, exp["owner"], previous, set(actor.roles), role, self.policy)
            self._check_team(actor, exp, role)
            return None
        except pol.PolicyError as refused:
            if role in actor.roles or pol.ADMIN in actor.roles:
                raise  # they have the role: the refusal is about this expense (their own, or a second level)
            found, why = dele.usable(self.delegations(), actor.user_id, role, self._today(now), owner=exp["owner"],
                                     people_who_decided=previous, segregation=self.policy.segregation_of_duties,
                                     accept=lambda d: self._team_veto(exp, role, d["delegator"]))
            if found is None:
                if why:
                    raise pol.PolicyError(why) from None
                raise
        pol.check_can_approve(actor.user_id, exp["owner"], previous, set(actor.roles) | {role}, role, self.policy)
        return found  # already vetted against the owner's chain by the lookup above (accept=)

    # categories and vendor rules (kept as events, like budgets)
    def categories(self) -> dict[str, dict]:
        return cat.replay_categories(self.log.read())[0]

    def gl_account(self, category_id: str | None) -> str | None:
        """The GL account an expense in this category books to (the category's, or its nearest parent's)."""
        return cat.effective_gl_codes(self.categories()).get(category_id or "")

    def with_gl_account(self, expenses: list[dict]) -> list[dict]:
        """Copies of the expenses with ``gl_account`` filled in, for reports and exports. The stored expense is unchanged:
        recoding a category recodes its history in the next report, which is what an accountant wants."""
        codes = cat.effective_gl_codes(self.categories())
        return [{**e, "gl_account": codes.get(e.get("category_id") or "")} for e in expenses]

    def vendor_rules(self) -> dict[str, dict]:
        return cat.replay_categories(self.log.read())[1]

    def _require_finance(self, actor: Actor, what: str) -> None:
        if pol.FINANCE not in actor.roles and pol.ADMIN not in actor.roles:
            raise pol.PolicyError(f"only finance can {what}")

    def _check_category(self, category_id: str | None) -> None:
        """Once any category is defined the list is enforced; with none defined, free text is still accepted."""
        known = self.categories()
        if category_id and known and category_id not in known:
            raise ValueError(f"unknown category {category_id!r}; known: {', '.join(sorted(known))}")

    def _effective_policy(self) -> Policy:
        """The policy with each category's own limit added to its per-category limits."""
        limits = {c["category_id"]: c["limit_amount"] for c in self.categories().values() if c["limit_amount"]}
        return replace(self.policy, category_limits={**limits, **self.policy.category_limits}) if limits else self.policy

    def set_category(self, actor: Actor, category_id: str, name: str, *, parent_id: str | None = None,
                     gl_account_code: str | None = None, color: str | None = None, icon: str | None = None,
                     limit_amount=None, now: datetime | None = None) -> dict:
        """Create a category, or change one by reusing its id. Finance or admin only."""
        self._require_finance(actor, "manage categories")
        cat.check_id(category_id)
        if not name or not name.strip():
            raise ValueError("a category needs a name")
        cat.check_parent(self.categories(), category_id, parent_id)
        gl_account_code = cat.check_gl_code(gl_account_code)
        limit = None
        if limit_amount is not None:
            limit = round_money(parse_amount(limit_amount), self.base_currency)
            if limit <= 0:
                raise ValueError("a category limit must be positive")
        self.log.append("category.set", category_id, actor.user_id,
                        {"name": name.strip(), "parent_id": parent_id, "gl_account_code": gl_account_code,
                         "color": color, "icon": icon, "limit_amount": limit}, now)
        return self.categories()[category_id]

    def remove_category(self, actor: Actor, category_id: str, now: datetime | None = None) -> None:
        """Refused while expenses, child categories or vendor rules still use it (nothing is silently orphaned)."""
        self._require_finance(actor, "manage categories")
        cats = self.categories()
        if category_id not in cats:
            raise NotFound(f"no category {category_id}")
        users = [e for e in self.all().values() if e.get("category_id") == category_id and e["status"] != "void"]
        children = [c for c in cats.values() if c["parent_id"] == category_id]
        rules = [r for r in self.vendor_rules().values() if r["category_id"] == category_id]
        if users or children or rules:
            raise ValueError(f"category {category_id!r} is still used by {len(users)} expense(s), "
                             f"{len(children)} sub-categor{'y' if len(children) == 1 else 'ies'} and "
                             f"{len(rules)} vendor rule(s)")
        self.log.append("category.removed", category_id, actor.user_id, {}, now)

    def set_vendor_rule(self, actor: Actor, pattern: str, category_id: str, rule_id: str | None = None,
                        now: datetime | None = None) -> dict:
        self._require_finance(actor, "manage vendor rules")
        if len(cat._norm(pattern)) < 3:
            raise ValueError("a vendor pattern needs at least 3 letters or digits, or it would match everything")
        if category_id not in self.categories():
            raise ValueError(f"unknown category {category_id!r}")
        rule_id = rule_id or f"rule-{uuid.uuid4().hex[:12]}"
        self.log.append("vendor_rule.set", rule_id, actor.user_id,
                        {"pattern": pattern.strip(), "category_id": category_id}, now)
        return self.vendor_rules()[rule_id]

    def remove_vendor_rule(self, actor: Actor, rule_id: str, now: datetime | None = None) -> None:
        self._require_finance(actor, "manage vendor rules")
        if rule_id not in self.vendor_rules():
            raise NotFound(f"no vendor rule {rule_id}")
        self.log.append("vendor_rule.removed", rule_id, actor.user_id, {}, now)

    def suggest_category(self, vendor: str | None) -> dict | None:
        cats, rules = cat.replay_categories(self.log.read())
        return cat.suggest_category(vendor, rules, cats, list(self.all().values()))

    # budgets (kept as events, so every change is in the audit trail)
    def budgets(self) -> dict[str, dict]:
        return bud.replay_budgets(self.log.read())

    def set_budget(self, actor: Actor, period: str, amount, *, category_id: str | None = None,
                   project_id: str | None = None, department: str | None = None, budget_id: str | None = None,
                   now: datetime | None = None) -> dict:
        """Create a budget, or change one by passing its ``budget_id``. Finance or admin only."""
        if pol.FINANCE not in actor.roles and pol.ADMIN not in actor.roles:
            raise pol.PolicyError("only finance can set budgets")
        bud.parse_period(period)
        value = round_money(parse_amount(amount), self.base_currency)
        if value <= 0:
            raise ValueError("a budget must be positive")
        budget_id = budget_id or f"budget-{uuid.uuid4().hex[:12]}"
        self.log.append("budget.set", budget_id, actor.user_id,
                        {"period": period, "amount": value, "currency": self.base_currency,
                         "category_id": category_id, "project_id": project_id, "department": department}, now)
        return self.budgets()[budget_id]

    def remove_budget(self, actor: Actor, budget_id: str, now: datetime | None = None) -> None:
        if pol.FINANCE not in actor.roles and pol.ADMIN not in actor.roles:
            raise pol.PolicyError("only finance can remove budgets")
        if budget_id not in self.budgets():
            raise NotFound(f"no budget {budget_id}")
        self.log.append("budget.removed", budget_id, actor.user_id, {}, now)

    def budget_positions(self) -> list[dict]:
        """Where every budget stands right now: committed, pending, remaining, percent and ok/warn/over."""
        expenses = list(self.all().values())
        return [bud.position(b, expenses, self.policy) for b in self.budgets().values()]

    def _budget_lookup(self, expense: dict) -> BudgetStatus | None:
        """The tightest budget that applies to ``expense``, counting the expense itself."""
        expenses, best = list(self.all().values()), None
        for budget in self.budgets().values():
            if bud.applies(budget, expense):
                pos = bud.position(budget, expenses, self.policy, candidate=expense)
                if best is None or pos["pct"] > best["pct"]:
                    best = pos
        return BudgetStatus(best["amount"], best["committed_including_candidate"]) if best else None

    # capture
    def create(self, actor: Actor, amount, currency: str, vendor: str, on: date, *, category_id: str | None = None,
               description: str = "", receipt_sha256: str | None = None, ocr_result: dict | None = None,
               department: str | None = None, project_id: str | None = None, fx_rate=None,
               splits: list[dict] | None = None, mileage: dict | None = None, trip_id: str | None = None,
               now: datetime | None = None) -> dict:
        """Create a draft. In another currency than the company's, the exchange rate is required and is kept
        with the expense, so later rate changes never alter it."""
        currency = currency.upper()
        self._check_category(category_id)
        self._check_trip(actor.user_id, trip_id, on)
        fields = self._money_fields(amount, currency, fx_rate)
        fields["splits"] = self._splits(splits, fields["amount"], currency)
        expense_id = str(uuid.uuid4())
        self.log.append("expense.created", expense_id, actor.user_id, {
            "currency": currency, "vendor": vendor.strip(), "date": on, "category_id": category_id,
            "description": description, "receipt_sha256": receipt_sha256, "ocr_result": ocr_result,
            "department": department, "project_id": project_id, "mileage": mileage, "trip_id": trip_id or None,
            **fields}, now)
        return self.get(expense_id)

    def create_mileage(self, actor: Actor, distance, on: date, origin: str, destination: str, *, round_trip: bool = False,
                       purpose: str = "", category_id: str | None = None, department: str | None = None,
                       project_id: str | None = None, now: datetime | None = None) -> dict:
        """A mileage claim: the amount is the distance times the company rate, in the base currency.

        The rate in force is kept with the claim (like an exchange rate), so changing it later never alters an old
        claim. There is no receipt for a drive, so the receipt flag does not apply to it.
        """
        rate = self.policy.mileage_rate
        if rate <= 0:
            raise ValueError("mileage claims are not set up: the company has not set a rate per "
                             f"{self.policy.mileage_unit} (YORAITO_MILEAGE_RATE)")
        km = parse_amount(distance)
        if not Decimal(0) < km <= MAX_DISTANCE:
            raise ValueError(f"distance must be more than 0 and at most {MAX_DISTANCE} {self.policy.mileage_unit}")
        origin, destination = origin.strip(), destination.strip()
        if not origin or not destination:
            raise ValueError("a mileage claim needs where the trip started and where it ended")
        total = km * 2 if round_trip else km
        shown = format(total.normalize(), "f")  # "120", not "120.0000" or "1.2E+2"
        amount = round_money(total * rate, self.base_currency)
        if amount <= 0:
            raise ValueError("that distance is worth less than the smallest unit of money")
        unit = self.policy.mileage_unit
        description = f"{origin} to {destination}{', round trip' if round_trip else ''}: {shown} {unit}"
        if purpose.strip():
            description += f" ({purpose.strip()})"
        return self.create(actor, amount, self.base_currency, "Mileage", on, category_id=category_id,
                           description=description, department=department, project_id=project_id,
                           mileage={"distance": shown, "unit": unit, "rate": str(rate), "origin": origin,
                                    "destination": destination, "round_trip": round_trip}, now=now)

    def update(self, actor: Actor, expense_id: str, now: datetime | None = None, **changes) -> dict:
        exp = self.get(expense_id)
        pol.check_can_submit(actor.user_id, exp["owner"])
        states.check_transition(exp["status"], "submit")  # only drafts are editable
        allowed = {"vendor", "date", "category_id", "description", "receipt_sha256", "ocr_result", "department",
                   "project_id", "trip_id"}
        payload = {k: v for k, v in changes.items() if k in allowed}
        if "category_id" in payload:
            self._check_category(payload["category_id"])
        if "trip_id" in payload:
            payload["trip_id"] = payload["trip_id"] or None  # an empty value takes the expense off its trip
        if {"trip_id", "date"} & set(payload):  # a new trip, or a new date for an expense that is on one
            when = payload.get("date", exp["date"])
            when = when if isinstance(when, date) else date.fromisoformat(str(when)[:10])
            self._check_trip(exp["owner"], payload["trip_id"] if "trip_id" in payload else exp.get("trip_id"), when)
        unknown = set(changes) - allowed - {"amount", "currency", "fx_rate", "splits"}
        if unknown:
            raise ValueError(f"cannot change: {', '.join(sorted(unknown))}")
        if exp.get("mileage") and {"amount", "currency", "fx_rate", "splits"} & set(changes):
            raise ValueError("the amount of a mileage claim comes from its distance; void it and claim again")
        if {"amount", "currency", "fx_rate", "splits"} & set(changes):
            currency = (changes.get("currency") or exp["currency"]).upper()
            money = self._money_fields(changes.get("amount", exp["amount"]), currency,
                                       changes.get("fx_rate", exp.get("fx_rate")))
            money["splits"] = self._splits(changes.get("splits", exp.get("splits")), money["amount"], currency)
            payload.update(currency=currency, **money)
        self.log.append("expense.updated", expense_id, actor.user_id, payload, now)
        return self.get(expense_id)

    # approval workflow
    def submit(self, actor: Actor, expense_id: str, now: datetime | None = None) -> dict:
        exp = self.get(expense_id)
        pol.check_can_submit(actor.user_id, exp["owner"])
        states.check_transition(exp["status"], "submit")
        budget = self.budget_lookup(exp)
        levels = pol.required_levels(exp["base_amount"], self.policy, budget)
        flags = pol.policy_flags(exp["base_amount"], exp.get("category_id"), bool(exp.get("receipt_sha256") or exp.get("mileage")),
                                 self._effective_policy(), budget)
        everything = list(self.all().values())
        flags += self._trip_flags(exp, everything)
        duplicates = find_duplicates(exp, everything, exclude_id=expense_id)
        flags += [f"possible duplicate of {m.expense_id[:8]}: {m.reason}" for m in duplicates]
        self.log.append("expense.submitted", expense_id, actor.user_id,
                        {"levels": levels, "flags": flags, "base_amount": exp["base_amount"],
                         "duplicates": [m.to_dict() for m in duplicates]}, now)
        if not levels:
            self.log.append("expense.approved", expense_id, SYSTEM_ACTOR, {"auto": True}, now)
        return self.get(expense_id)

    def approve(self, actor: Actor, expense_id: str, comment: str = "", now: datetime | None = None) -> dict:
        exp = self.get(expense_id)
        states.check_transition(exp["status"], "approve")
        step = len(exp["approvals"])
        role = exp["levels"][step]
        via = self._authorise_step(actor, exp, role, now)
        self.log.append("expense.approval", expense_id, actor.user_id,
                        {"level": step + 1, "role": role, "comment": comment, **self._proxy_fields(via)}, now)
        if step + 1 == len(exp["levels"]):
            self.log.append("expense.approved", expense_id, actor.user_id, {"auto": False}, now)
        return self.get(expense_id)

    def reject(self, actor: Actor, expense_id: str, comment: str, now: datetime | None = None) -> dict:
        if not comment.strip():
            raise ValueError("a rejection needs a reason")
        exp = self.get(expense_id)
        states.check_transition(exp["status"], "reject")
        step = len(exp["approvals"])
        via = self._authorise_step(actor, exp, exp["levels"][step], now)
        self.log.append("expense.rejected", expense_id, actor.user_id, {"comment": comment, **self._proxy_fields(via)}, now)
        return self.get(expense_id)

    def recall(self, actor: Actor, expense_id: str, now: datetime | None = None) -> dict:
        exp = self.get(expense_id)
        pol.check_can_submit(actor.user_id, exp["owner"])
        states.check_transition(exp["status"], "recall")
        self.log.append("expense.recalled", expense_id, actor.user_id, {}, now)
        return self.get(expense_id)

    def resubmit(self, actor: Actor, expense_id: str, now: datetime | None = None) -> dict:
        """Take a rejected expense back to draft so it can be corrected and submitted again."""
        exp = self.get(expense_id)
        pol.check_can_submit(actor.user_id, exp["owner"])
        states.check_transition(exp["status"], "resubmit")
        self.log.append("expense.resubmitted", expense_id, actor.user_id, {}, now)
        return self.get(expense_id)

    # reimbursement
    def schedule(self, actor: Actor, expense_ids: list[str], method: str, scheduled_date: date,
                 now: datetime | None = None) -> dict:
        """Put approved expenses into one reimbursement batch. All or nothing."""
        if not expense_ids:
            raise ValueError("no expenses to schedule")
        exps = [self.get(i) for i in expense_ids]
        for exp in exps:
            states.check_transition(exp["status"], "schedule")
            pol.check_can_pay(actor.user_id, exp["owner"], self._approver_ids(exp),
                              set(actor.roles), self.policy)
        batch_id = f"batch-{uuid.uuid4().hex[:12]}"
        total = round_money(sum((e["base_amount"] for e in exps), Decimal(0)), self.base_currency)
        self.log.append("batch.created", batch_id, actor.user_id,
                        {"expense_ids": expense_ids, "method": method, "scheduled_date": scheduled_date,
                         "total": total, "currency": self.base_currency}, now)
        for exp in exps:
            self.log.append("expense.scheduled", exp["id"], actor.user_id,
                            {"batch_id": batch_id, "method": method, "scheduled_date": scheduled_date}, now)
        return {"batch_id": batch_id, "total": total, "currency": self.base_currency, "expense_ids": expense_ids}

    def pay(self, actor: Actor, expense_id: str, paid_date: date, reference: str = "",
            now: datetime | None = None) -> dict:
        exp = self.get(expense_id)
        states.check_transition(exp["status"], "pay")
        pol.check_can_pay(actor.user_id, exp["owner"], self._approver_ids(exp), set(actor.roles),
                          self.policy)
        self.log.append("expense.paid", expense_id, actor.user_id, {"paid_date": paid_date, "reference": reference},
                        now)
        return self.get(expense_id)

    def void(self, actor: Actor, expense_id: str, now: datetime | None = None) -> dict:
        exp = self.get(expense_id)
        pol.check_can_submit(actor.user_id, exp["owner"])
        states.check_transition(exp["status"], "void")
        self.log.append("expense.voided", expense_id, actor.user_id, {}, now)
        return self.get(expense_id)

    # reimbursement batches: what finance pays in one run, and who gets how much
    def batches(self) -> list[dict]:
        """Every batch, newest first. Status and payouts are derived from the expenses themselves, never stored, so
        they cannot disagree with them: ``scheduled`` (none paid), ``partly_paid`` or ``paid``."""
        expenses = self.all()
        out = []
        for ev in self.log.read():
            if ev["type"] != "batch.created":
                continue
            p = ev["payload"]
            lines = [{"expense_id": eid, "owner": expenses[eid]["owner"], "vendor": expenses[eid].get("vendor"),
                      "base_amount": expenses[eid]["base_amount"], "status": expenses[eid]["status"]}
                     for eid in p["expense_ids"] if eid in expenses]
            paid = [line for line in lines if line["status"] == states.PAID]
            totals: dict[str, Decimal] = {}
            counts: dict[str, int] = {}
            for line in lines:
                totals[line["owner"]] = totals.get(line["owner"], Decimal(0)) + line["base_amount"]
                counts[line["owner"]] = counts.get(line["owner"], 0) + 1
            payouts = sorted(({"owner": o, "count": counts[o], "total": round_money(t, self.base_currency)}
                              for o, t in totals.items()), key=lambda x: (-x["total"], x["owner"]))
            out.append({"batch_id": ev["expense_id"], "created_by": ev["actor"], "created_at": ev["ts"],
                        "method": p["method"], "scheduled_date": p["scheduled_date"], "currency": p["currency"],
                        "total": Decimal(str(p["total"])), "lines": lines, "payouts": payouts, "paid_count": len(paid),
                        "status": "paid" if lines and len(paid) == len(lines) else "partly_paid" if paid else "scheduled"})
        return out[::-1]

    def batch(self, batch_id: str) -> dict:
        for found in self.batches():
            if found["batch_id"] == batch_id:
                return found
        raise NotFound(f"no batch {batch_id}")

    def pay_batch(self, actor: Actor, batch_id: str, paid_date: date, reference: str = "",
                  now: datetime | None = None) -> dict:
        """Record the payment of every expense in the batch still waiting for it, with one reference.

        All or nothing: every payment is checked first (the payer must be finance, and with segregation of duties not
        the owner or an approver of any of them), so a refusal never leaves a batch half paid. Expenses already paid
        are skipped, so a batch can be completed after a partial run.
        """
        due = [self.get(line["expense_id"]) for line in self.batch(batch_id)["lines"] if line["status"] == states.SCHEDULED]
        if not due:
            raise states.TransitionError(f"batch {batch_id} has nothing left to pay")
        for exp in due:
            states.check_transition(exp["status"], "pay")
            pol.check_can_pay(actor.user_id, exp["owner"], self._approver_ids(exp), set(actor.roles),
                              self.policy)
        for exp in due:
            self.log.append("expense.paid", exp["id"], actor.user_id,
                            {"paid_date": paid_date, "reference": reference}, now)
        return self.batch(batch_id)

    # helpers
    def _money_fields(self, amount, currency: str, fx_rate) -> dict:
        value = round_money(parse_amount(amount), currency)
        if value <= 0:
            raise ValueError("amount must be positive")
        if currency == self.base_currency:
            rate = Decimal(1)
        else:
            if fx_rate is None:
                raise ValueError(f"an exchange rate to {self.base_currency} is required for {currency}")
            rate = Decimal(str(fx_rate))
        return {"amount": value, "fx_rate": rate, "base_currency": self.base_currency,
                "base_amount": convert(value, rate, self.base_currency)}

    @staticmethod
    def _splits(splits: list[dict] | None, amount: Decimal, currency: str) -> list[dict]:
        """Split lines carry either exact ``amount`` values that must add up to the receipt, or ``weight`` values
        that are allocated so they do."""
        if not splits:
            return []
        if all("weight" in s for s in splits):
            parts = allocate(amount, [Decimal(str(s["weight"])) for s in splits], currency)
            return [{"category_id": s.get("category_id"), "project_id": s.get("project_id"), "amount": a}
                    for s, a in zip(splits, parts)]
        lines = [{"category_id": s.get("category_id"), "project_id": s.get("project_id"),
                  "amount": round_money(parse_amount(s["amount"]), currency)} for s in splits]
        if sum((x["amount"] for x in lines), Decimal(0)) != amount:
            raise ValueError("split lines must add up to the expense amount")
        return lines
