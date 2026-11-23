from datetime import date
from decimal import Decimal as D

import pytest
from conftest import ALICE, BOB, CAROL
from fastapi.testclient import TestClient

from yoraito_expenses.daemon import create_app
from yoraito_expenses.policy import Policy, PolicyError
from yoraito_expenses.service import Actor, ExpenseService, NotFound
from yoraito_expenses.states import TransitionError

NOV = date(2026, 11, 10)
PAY_DAY = date(2026, 11, 30)
DAN = Actor.of("dan", "employee")


def approved(svc, owner, amount, vendor="V"):
    eid = svc.create(owner, amount, "USD", vendor, NOV, receipt_sha256="ab" * 32)["id"]
    svc.submit(owner, eid)
    svc.approve(BOB, eid)
    return eid


def batch_of(svc, *ids):
    return svc.schedule(CAROL, list(ids), "ach", PAY_DAY)["batch_id"]


def test_a_batch_lists_who_is_paid_how_much_in_exact_decimals(svc):
    ids = [approved(svc, ALICE, "0.10"), approved(svc, ALICE, "0.20"), approved(svc, DAN, "40.00")]
    batch_id = batch_of(svc, *ids)
    (b,) = svc.batches()
    assert b["batch_id"] == batch_id and b["method"] == "ach" and b["total"] == D("40.30") and b["status"] == "scheduled"
    assert b["payouts"] == [{"owner": "dan", "count": 1, "total": D("40.00")}, {"owner": "alice", "count": 2, "total": D("0.30")}]
    assert sum(p["total"] for p in b["payouts"]) == b["total"]  # the payouts add up to the batch, exactly


def test_batches_are_newest_first_and_empty_when_there_are_none(svc):
    assert svc.batches() == []
    first = batch_of(svc, approved(svc, ALICE, "10"))
    second = batch_of(svc, approved(svc, ALICE, "20"))
    assert [b["batch_id"] for b in svc.batches()] == [second, first]


def test_status_follows_the_expenses_not_a_stored_flag(svc):
    ids = [approved(svc, ALICE, "10"), approved(svc, DAN, "20")]
    batch_id = batch_of(svc, *ids)
    svc.pay(CAROL, ids[0], PAY_DAY, "one")
    assert svc.batch(batch_id)["status"] == "partly_paid" and svc.batch(batch_id)["paid_count"] == 1
    svc.pay(CAROL, ids[1], PAY_DAY, "two")
    assert svc.batch(batch_id)["status"] == "paid"


def test_paying_a_batch_pays_every_expense_with_one_reference(svc):
    ids = [approved(svc, ALICE, "10"), approved(svc, DAN, "20")]
    batch_id = batch_of(svc, *ids)
    done = svc.pay_batch(CAROL, batch_id, PAY_DAY, "ACH-9001")
    assert done["status"] == "paid"
    for eid in ids:
        e = svc.get(eid)
        assert e["status"] == "paid" and e["payment_reference"] == "ACH-9001" and e["paid_by"] == "carol"
    assert svc.log.verify() == (True, None)


def test_a_partly_paid_batch_can_be_completed_and_paid_ones_are_not_paid_twice(svc):
    ids = [approved(svc, ALICE, "10"), approved(svc, DAN, "20")]
    batch_id = batch_of(svc, *ids)
    svc.pay(CAROL, ids[0], PAY_DAY, "early")
    before = len(svc.log.read())
    svc.pay_batch(CAROL, batch_id, PAY_DAY, "rest")
    assert len(svc.log.read()) == before + 1  # only the one still owed
    assert svc.get(ids[0])["payment_reference"] == "early" and svc.get(ids[1])["payment_reference"] == "rest"


def test_a_finished_batch_has_nothing_left_to_pay(svc):
    batch_id = batch_of(svc, approved(svc, ALICE, "10"))
    svc.pay_batch(CAROL, batch_id, PAY_DAY, "x")
    with pytest.raises(TransitionError, match="nothing left to pay"):
        svc.pay_batch(CAROL, batch_id, PAY_DAY, "again")


def test_a_refusal_leaves_the_batch_untouched_not_half_paid(svc):
    """Dan is paid by this batch and also the person trying to pay it: segregation of duties refuses, and no expense
    in the batch (not even the ones he is allowed to pay) is recorded as paid."""
    dan_finance = Actor.of("dan", "finance")
    ids = [approved(svc, ALICE, "10"), approved(svc, DAN, "20")]
    batch_id = batch_of(svc, *ids)
    before = len(svc.log.read())
    with pytest.raises(PolicyError):
        svc.pay_batch(dan_finance, batch_id, PAY_DAY, "x")
    assert len(svc.log.read()) == before and svc.batch(batch_id)["status"] == "scheduled"


def test_only_finance_can_pay_a_batch(svc):
    batch_id = batch_of(svc, approved(svc, ALICE, "10"))
    for who in (ALICE, BOB):
        with pytest.raises(PolicyError):
            svc.pay_batch(who, batch_id, PAY_DAY)


def test_an_approver_cannot_pay_a_batch_they_approved(svc):
    both = Actor.of("bob", "manager", "finance")
    batch_id = svc.schedule(CAROL, [approved(svc, ALICE, "10")], "ach", PAY_DAY)["batch_id"]
    with pytest.raises(PolicyError):  # bob approved it
        svc.pay_batch(both, batch_id, PAY_DAY)


def test_single_person_installs_can_pay_their_own_batch(svc):
    solo = ExpenseService(svc.log, Policy(segregation_of_duties=False))
    me = Actor.of("alice", "employee", "manager", "finance")
    eid = solo.create(me, "10", "USD", "V", NOV)["id"]
    solo.submit(me, eid)
    solo.approve(me, eid)
    batch_id = solo.schedule(me, [eid], "ach", PAY_DAY)["batch_id"]
    assert solo.pay_batch(me, batch_id, PAY_DAY, "x")["status"] == "paid"


def test_unknown_batches(svc):
    with pytest.raises(NotFound):
        svc.batch("batch-nope")
    with pytest.raises(NotFound):
        svc.pay_batch(CAROL, "batch-nope", PAY_DAY)


def test_batch_api(svc):
    c = TestClient(create_app(svc, guard=False))
    ids = [approved(svc, ALICE, "12.50"), approved(svc, DAN, "7.50")]
    batch_id = batch_of(svc, *ids)
    fin = {"X-Yoraito-User": "carol", "X-Yoraito-Roles": "finance"}
    listed = c.get("/api/batches").json()
    assert listed[0]["batch_id"] == batch_id and listed[0]["total"] == "20.00" and listed[0]["payouts"][0]["owner"] == "alice"
    assert c.get(f"/api/batches/{batch_id}").json()["status"] == "scheduled"
    assert c.get("/api/batches/missing").status_code == 404
    assert c.post(f"/api/batches/{batch_id}/pay", headers=fin, json={}).status_code == 422  # a payment date is required
    assert c.post(f"/api/batches/{batch_id}/pay", headers=fin, json={"paid_date": "not-a-date"}).status_code == 422
    assert c.post(f"/api/batches/{batch_id}/pay", headers={"X-Yoraito-User": "alice"}, json={"paid_date": "2026-11-30"}).status_code == 409
    done = c.post(f"/api/batches/{batch_id}/pay", headers=fin, json={"paid_date": "2026-11-30", "reference": "ACH-1"}).json()
    assert done["status"] == "paid" and done["paid_count"] == 2
    assert c.post(f"/api/batches/{batch_id}/pay", headers=fin, json={"paid_date": "2026-11-30"}).status_code == 409
