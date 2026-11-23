from datetime import date
from decimal import Decimal as D

import pytest
from conftest import ALICE, BOB, CAROL
from fastapi.testclient import TestClient

from yoraito_expenses import proposals
from yoraito_expenses.daemon import create_app
from yoraito_expenses.policy import PolicyError
from yoraito_expenses.service import Actor, NotFound
from yoraito_expenses.states import TransitionError

NEW = {"amount": "42.50", "currency": "USD", "vendor": "Cafe Nero", "date": "2026-11-10"}


def test_a_proposal_changes_nothing_until_it_is_approved(svc):
    p = svc.propose("claude", "alice", "create_expense", NEW, "Coffee with client")
    assert p["status"] == "pending" and p["proposed_by"] == "proposal:claude" and p["on_behalf_of"] == "alice"
    assert svc.all() == {}  # no expense yet
    done = svc.approve_proposal(ALICE, p["proposal_id"])
    assert done["status"] == "approved" and done["decided_by"] == "alice"
    exp = svc.get(done["result"]["expense_id"])
    assert exp["owner"] == "alice" and exp["status"] == "draft" and exp["amount"] == D("42.50")


def test_an_approved_proposal_creates_a_draft_not_a_submitted_expense(svc):
    p = svc.propose("claude", "alice", "create_expense", NEW)
    exp = svc.get(svc.approve_proposal(ALICE, p["proposal_id"])["result"]["expense_id"])
    assert exp["status"] == "draft" and exp["approvals"] == []  # submitting is still the person's own act


def test_only_the_person_it_is_for_or_an_admin_can_decide(svc):
    p = svc.propose("claude", "alice", "create_expense", NEW)["proposal_id"]
    for other in (BOB, CAROL):
        with pytest.raises(PolicyError):
            svc.approve_proposal(other, p)
        with pytest.raises(PolicyError):
            svc.reject_proposal(other, p)
    assert svc.proposals("pending")[0]["proposal_id"] == p
    svc.approve_proposal(Actor.of("root", "admin"), p)


def test_a_proposal_is_decided_once(svc):
    a = svc.propose("claude", "alice", "create_expense", NEW)["proposal_id"]
    svc.approve_proposal(ALICE, a)
    with pytest.raises(TransitionError):
        svc.approve_proposal(ALICE, a)
    b = svc.propose("claude", "alice", "create_expense", NEW)["proposal_id"]
    svc.reject_proposal(ALICE, b, "not mine")
    with pytest.raises(TransitionError):
        svc.approve_proposal(ALICE, b)
    assert svc.proposals("rejected")[0]["comment"] == "not mine" and len(svc.all()) == 1
    with pytest.raises(NotFound):
        svc.approve_proposal(ALICE, "proposal-nope")


def test_a_proposal_that_cannot_be_carried_out_stays_pending(svc):
    svc.set_category(CAROL, "meals", "Meals")
    p = svc.propose("claude", "alice", "create_expense", {**NEW, "category_id": "typo"})["proposal_id"]
    events = len(svc.log.read())
    with pytest.raises(ValueError, match="unknown category"):
        svc.approve_proposal(ALICE, p)
    assert svc.proposals()[0]["status"] == "pending" and len(svc.log.read()) == events and svc.all() == {}


def test_update_draft_changes_only_drafts_and_only_allowed_fields(svc):
    eid = svc.create(ALICE, "10", "USD", "Kiosk", date(2026, 11, 1))["id"]
    p = svc.propose("claude", "alice", "update_draft", {"expense_id": eid, "vendor": "Kiosk Ltd"})["proposal_id"]
    svc.approve_proposal(ALICE, p)
    assert svc.get(eid)["vendor"] == "Kiosk Ltd"
    svc.submit(ALICE, eid)
    late = svc.propose("claude", "alice", "update_draft", {"expense_id": eid, "vendor": "Changed"})["proposal_id"]
    with pytest.raises(TransitionError):  # no longer a draft
        svc.approve_proposal(ALICE, late)
    with pytest.raises(ValueError, match="at least one of"):
        svc.propose("claude", "alice", "update_draft", {"expense_id": eid, "amount": "9999"})  # amount is not allowed


def test_someone_elses_draft_cannot_be_edited_through_a_proposal(svc):
    eid = svc.create(ALICE, "10", "USD", "Kiosk", date(2026, 11, 1))["id"]
    p = svc.propose("claude", "bob", "update_draft", {"expense_id": eid, "vendor": "Mine now"})["proposal_id"]
    with pytest.raises(PolicyError):  # runs as bob, who does not own it
        svc.approve_proposal(BOB, p)
    assert svc.get(eid)["vendor"] == "Kiosk"


@pytest.mark.parametrize("action,payload,message", [
    ("create_expense", {"currency": "USD"}, "needs: amount"),
    ("create_expense", {**NEW, "amount": 4.5}, "refusing float"),
    ("create_expense", {**NEW, "date": "yesterday"}, "Invalid isoformat"),
    ("create_expense", {**NEW, "currency": "DOLLARS"}, "3-letter"),
    ("update_draft", {}, "needs: expense_id"),
    ("approve_everything", {}, "unknown action"),
])
def test_bad_proposals_are_refused_with_a_reason(svc, action, payload, message):
    with pytest.raises(ValueError, match=message):
        svc.propose("claude", "alice", action, payload)


def test_everything_is_in_the_audit_trail(svc):
    p = svc.propose("claude", "alice", "create_expense", NEW, "Coffee")["proposal_id"]
    svc.approve_proposal(ALICE, p)
    types = [e["type"] for e in svc.log.read()]
    assert types[0] == "proposal.created" and "proposal.approved" in types and "expense.created" in types
    created = svc.log.read()[0]
    assert created["actor"] == "proposal:claude" and created["payload"]["summary"] == "Coffee"
    assert svc.log.verify() == (True, None)


def test_replay_ignores_proposal_events_for_expense_state(svc):
    svc.propose("claude", "alice", "create_expense", NEW)
    assert proposals.replay_proposals(svc.log.read()) and svc.all() == {}


def test_proposal_api(svc):
    c = TestClient(create_app(svc, guard=False))
    alice, bob = {"X-Yoraito-User": "alice"}, {"X-Yoraito-User": "bob"}
    made = c.post("/api/proposals", headers=alice, json={"action": "create_expense", "payload": NEW,
                                                         "proposed_by": "claude", "summary": "Coffee"}).json()
    assert made["status"] == "pending" and c.get("/api/expenses").json() == []
    assert c.post("/api/proposals", headers=alice, json={"payload": NEW}).status_code == 422
    assert c.post("/api/proposals", headers=alice, json={"action": "create_expense", "payload": {}}).status_code == 422
    assert c.post("/api/proposals", json={"action": "create_expense", "payload": NEW}).status_code == 401
    assert c.post(f"/api/proposals/{made['proposal_id']}/approve", headers=bob).status_code == 409
    ok = c.post(f"/api/proposals/{made['proposal_id']}/approve", headers=alice).json()
    assert ok["status"] == "approved" and len(c.get("/api/expenses").json()) == 1
    assert c.post(f"/api/proposals/{made['proposal_id']}/approve", headers=alice).status_code == 409
    assert c.get("/api/proposals", params={"status": "approved"}).json()[0]["result"]["expense_id"]
    assert c.post("/api/proposals/proposal-x/reject", headers=alice).status_code == 404
