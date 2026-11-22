from datetime import date
from decimal import Decimal as D

import pytest
from conftest import ALICE, BOB, CAROL, DAN

from yoraito_expenses.policy import Policy, PolicyError
from yoraito_expenses.service import Actor, ExpenseService, NotFound
from yoraito_expenses.states import TransitionError

D0 = date(2026, 11, 1)


def draft(svc, amount="100", **kw):
    return svc.create(ALICE, amount, "USD", "Cafe", D0, **kw)["id"]


def test_full_lifecycle(svc):
    eid = draft(svc, "100.00", receipt_sha256="ab" * 32)
    assert svc.submit(ALICE, eid)["levels"] == ["manager"]
    assert svc.approve(BOB, eid, "ok")["status"] == "approved"
    batch = svc.schedule(CAROL, [eid], "ach", date(2026, 11, 30))
    assert batch["total"] == D("100.00")
    paid = svc.pay(CAROL, eid, date(2026, 11, 30), "ACH-1")
    assert paid["status"] == "paid" and paid["paid_by"] == "carol"
    assert svc.log.verify() == (True, None)


def test_multi_level_needs_each_role_in_order(svc):
    eid = draft(svc, "6000")
    exp = svc.submit(ALICE, eid)
    assert exp["levels"] == ["manager", "finance", "cfo"]
    with pytest.raises(PolicyError):  # finance cannot jump the manager step
        svc.approve(CAROL, eid)
    svc.approve(BOB, eid)
    assert svc.get(eid)["status"] == "submitted"
    svc.approve(CAROL, eid)
    assert svc.approve(DAN, eid)["status"] == "approved"


def test_nobody_approves_own_expense(svc):
    boss = Actor.of("boss", "employee", "manager")
    eid = svc.create(boss, "80", "USD", "Taxi", D0)["id"]
    svc.submit(boss, eid)
    with pytest.raises(PolicyError):
        svc.approve(boss, eid)
    assert svc.get(eid)["status"] == "submitted"


def test_refused_action_leaves_no_event(svc):
    eid = draft(svc)
    svc.submit(ALICE, eid)
    before = len(svc.log.read())
    with pytest.raises(PolicyError):
        svc.approve(ALICE, eid)
    assert len(svc.log.read()) == before


def test_payer_cannot_be_approver(svc):
    both = Actor.of("carol", "manager", "finance")
    eid = draft(svc)
    svc.submit(ALICE, eid)
    svc.approve(both, eid)
    with pytest.raises(PolicyError):
        svc.schedule(both, [eid], "ach", date(2026, 12, 1))


def test_reject_needs_reason_and_resubmit_restarts_approval(svc):
    eid = draft(svc, "600")
    svc.submit(ALICE, eid)
    svc.approve(BOB, eid)
    with pytest.raises(ValueError):
        svc.reject(CAROL, eid, "  ")
    assert svc.reject(CAROL, eid, "no receipt")["status"] == "rejected"
    svc.resubmit(ALICE, eid)
    exp = svc.submit(ALICE, eid)
    assert exp["approvals"] == [] and exp["status"] == "submitted"


def test_cannot_pay_unscheduled_or_edit_after_submit(svc):
    eid = draft(svc)
    with pytest.raises(TransitionError):
        svc.pay(CAROL, eid, D0)
    svc.submit(ALICE, eid)
    with pytest.raises(TransitionError):
        svc.update(ALICE, eid, vendor="Other")


def test_only_owner_submits(svc):
    eid = draft(svc)
    with pytest.raises(PolicyError):
        svc.submit(BOB, eid)


def test_foreign_currency_keeps_rate_and_base_amount(svc):
    exp = svc.create(ALICE, "100", "EUR", "Hotel", D0, fx_rate="1.0825")
    assert exp["base_amount"] == D("108.25") and exp["fx_rate"] == D("1.0825")
    with pytest.raises(ValueError):
        svc.create(ALICE, "100", "EUR", "Hotel", D0)


def test_split_must_match_receipt(svc):
    with pytest.raises(ValueError):
        svc.create(ALICE, "100", "USD", "Store", D0,
                   splits=[{"category_id": "a", "amount": "60"}, {"category_id": "b", "amount": "30"}])
    exp = svc.create(ALICE, "100", "USD", "Store", D0, splits=[{"category_id": "a", "weight": 1}] * 3)
    assert sum(s["amount"] for s in exp["splits"]) == D("100.00")


def test_auto_approve(svc):
    auto = ExpenseService(svc.log, Policy(auto_approve_limit=D("50")))
    eid = auto.create(ALICE, "20", "USD", "Pens", D0)["id"]
    exp = auto.submit(ALICE, eid)
    assert exp["status"] == "approved" and exp["levels"] == []


def test_unknown_expense(svc):
    with pytest.raises(NotFound):
        svc.get("nope")
