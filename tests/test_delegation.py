from datetime import date, datetime, timedelta, timezone

import pytest
from conftest import ALICE, BOB, CAROL, DAN
from fastapi.testclient import TestClient

from yoraito_expenses import delegations as dele
from yoraito_expenses.daemon import create_app
from yoraito_expenses.policy import PolicyError
from yoraito_expenses.service import Actor, NotFound

NOW = datetime(2026, 11, 10, 9, 0, tzinfo=timezone.utc)
TODAY = NOW.date()
ERIN = Actor.of("erin", "employee")  # an ordinary employee who will cover for bob


def day(n: int) -> date:
    return TODAY + timedelta(days=n)


def submitted(svc, owner=ALICE, amount="100"):
    eid = svc.create(owner, amount, "USD", "V", TODAY, receipt_sha256="ab" * 32)["id"]
    svc.submit(owner, eid)
    return eid


def away(svc, role="manager", who=BOB, to="erin", start=0, end=7):
    return svc.delegate(who, to, role, day(start), day(end), now=NOW)


def test_without_a_delegation_an_employee_cannot_approve(svc):
    eid = submitted(svc)
    with pytest.raises(PolicyError, match="needs the manager role"):
        svc.approve(ERIN, eid, now=NOW)


def test_a_delegate_approves_and_the_record_names_both_people(svc):
    d = away(svc)
    eid = submitted(svc)
    got = svc.approve(ERIN, eid, now=NOW)
    (a,) = got["approvals"]
    assert (a["approver"], a["on_behalf_of"], a["delegation_id"]) == ("erin", "bob", d["delegation_id"])
    assert got["status"] == "approved"


def test_a_delegate_can_reject_and_it_is_recorded_the_same_way(svc):
    away(svc)
    eid = submitted(svc)
    svc.reject(ERIN, eid, "not business related", now=NOW)
    ev = [e for e in svc.log.read() if e["type"] == "expense.rejected"][0]
    assert ev["actor"] == "erin" and ev["payload"]["on_behalf_of"] == "bob"


def test_it_only_covers_the_delegated_role_and_only_for_the_dates(svc):
    away(svc, start=1, end=3)
    eid = submitted(svc)
    with pytest.raises(PolicyError):  # not started yet
        svc.approve(ERIN, eid, now=NOW)
    later = NOW + timedelta(days=2)
    assert svc.approve(ERIN, eid, now=later)["status"] == "approved"
    other = submitted(svc)
    with pytest.raises(PolicyError):  # over
        svc.approve(ERIN, other, now=NOW + timedelta(days=4))
    big = submitted(svc, amount="900")  # needs manager then finance: a manager delegation does not cover finance
    svc.approve(ERIN, big, now=later)
    with pytest.raises(PolicyError, match="needs the finance role"):
        svc.approve(ERIN, big, now=later)


def test_the_end_date_is_inclusive(svc):
    away(svc, start=0, end=2)
    assert svc.approve(ERIN, submitted(svc), now=NOW + timedelta(days=2))["status"] == "approved"


def test_a_revoked_delegation_stops_working(svc):
    d = away(svc)
    svc.revoke_delegation(BOB, d["delegation_id"], now=NOW)
    with pytest.raises(PolicyError):
        svc.approve(ERIN, submitted(svc), now=NOW)
    assert svc.delegation_list(NOW)[0]["status"] == "revoked"


def test_a_delegate_cannot_approve_the_delegators_own_expense(svc):
    away(svc)
    bobs = submitted(svc, owner=BOB, amount="100")  # bob is the owner, so erin would be deciding it for him
    with pytest.raises(PolicyError, match="own expense"):
        svc.approve(ERIN, bobs, now=NOW)


def test_a_delegate_cannot_approve_what_the_delegator_already_approved(svc):
    boss = Actor.of("bob", "manager", "finance")
    svc.delegate(boss, "erin", "finance", day(0), day(7), now=NOW)
    eid = submitted(svc, amount="900")
    svc.approve(boss, eid, now=NOW)  # bob, as manager
    with pytest.raises(PolicyError, match="already approved"):
        svc.approve(ERIN, eid, now=NOW)  # erin as bob's finance proxy would be bob approving two levels


def test_the_delegator_cannot_approve_a_second_level_after_their_proxy_did(svc):
    boss = Actor.of("bob", "manager", "finance")
    away(svc, who=boss)
    eid = submitted(svc, amount="900")
    svc.approve(ERIN, eid, now=NOW)  # erin for bob, as manager
    with pytest.raises(PolicyError, match="two levels"):
        svc.approve(boss, eid, now=NOW)


def test_a_delegate_still_cannot_approve_their_own_expense_or_two_levels(svc):
    away(svc)
    mine = submitted(svc, owner=ERIN)
    with pytest.raises(PolicyError, match="own expense"):
        svc.approve(ERIN, mine, now=NOW)
    both = Actor.of("erin", "employee", "finance")
    away(svc)
    big = submitted(svc, amount="900")
    svc.approve(ERIN, big, now=NOW)
    with pytest.raises(PolicyError, match="two levels"):
        svc.approve(both, big, now=NOW)


def test_a_proxy_approver_cannot_pay_what_they_approved(svc):
    away(svc)
    eid = submitted(svc)
    svc.approve(ERIN, eid, now=NOW)
    payer = Actor.of("erin", "employee", "finance")
    with pytest.raises(PolicyError, match="approvers"):
        svc.schedule(payer, [eid], "ach", day(3))
    boss = Actor.of("bob", "manager", "finance")
    with pytest.raises(PolicyError, match="approvers"):  # nor the person whose authority was used
        svc.schedule(boss, [eid], "ach", day(3))
    assert svc.schedule(CAROL, [eid], "ach", day(3))["batch_id"]


def test_with_segregation_off_a_single_person_install_can_use_a_delegation_on_their_own(tmp_path):
    from yoraito_expenses.events import EventLog
    from yoraito_expenses.policy import Policy
    from yoraito_expenses.service import ExpenseService

    solo = ExpenseService(EventLog(tmp_path / "e.jsonl"), Policy(segregation_of_duties=False), base_currency="USD")
    solo.delegate(BOB, "erin", "manager", day(0), day(1), now=NOW)
    eid = solo.create(BOB, "10", "USD", "V", TODAY, receipt_sha256="ab" * 32)["id"]
    solo.submit(BOB, eid)
    assert solo.approve(ERIN, eid, now=NOW)["status"] == "approved"


def test_what_can_be_delegated_and_to_whom(svc):
    with pytest.raises(PolicyError, match="do not hold finance"):
        svc.delegate(BOB, "erin", "finance", day(0), day(1), now=NOW)
    with pytest.raises(ValueError, match="only these roles"):
        svc.delegate(Actor.of("root", "admin"), "erin", "admin", day(0), day(1), now=NOW)
    with pytest.raises(ValueError, match="yourself"):
        svc.delegate(BOB, "bob", "manager", day(0), day(1), now=NOW)
    with pytest.raises(ValueError, match="who you are delegating to"):
        svc.delegate(BOB, "  ", "manager", day(0), day(1), now=NOW)
    assert svc.delegations() == {}  # every refusal left nothing behind


def test_the_dates_are_checked(svc):
    with pytest.raises(ValueError, match="before the start"):
        svc.delegate(BOB, "erin", "manager", day(5), day(2), now=NOW)
    with pytest.raises(ValueError, match="already over"):
        svc.delegate(BOB, "erin", "manager", day(-5), day(-1), now=NOW)
    with pytest.raises(ValueError, match="at most 90 days"):
        svc.delegate(BOB, "erin", "manager", day(0), day(90), now=NOW)
    assert svc.delegate(BOB, "erin", "manager", day(0), day(89), now=NOW)["status"] == "active"  # 90 days exactly


def test_only_the_delegator_or_an_admin_can_revoke(svc):
    d = away(svc)
    with pytest.raises(PolicyError):
        svc.revoke_delegation(ERIN, d["delegation_id"], now=NOW)
    with pytest.raises(PolicyError):
        svc.revoke_delegation(DAN, d["delegation_id"], now=NOW)
    assert svc.revoke_delegation(Actor.of("root", "admin"), d["delegation_id"], now=NOW)["status"] == "revoked"
    with pytest.raises(ValueError, match="already revoked"):
        svc.revoke_delegation(BOB, d["delegation_id"], now=NOW)
    with pytest.raises(NotFound):
        svc.revoke_delegation(BOB, "delegation-nope", now=NOW)


def test_status_by_date():
    d = {"start": "2026-11-10", "end": "2026-11-12", "revoked_by": None}
    assert [dele.status(d, date(2026, 11, n)) for n in (9, 10, 12, 13)] == ["upcoming", "active", "active", "expired"]
    assert dele.status({**d, "revoked_by": "bob"}, date(2026, 11, 11)) == "revoked"


def test_delegations_are_in_the_audit_trail_and_the_log_stays_intact(svc):
    d = away(svc)
    svc.approve(ERIN, submitted(svc), now=NOW)
    svc.revoke_delegation(BOB, d["delegation_id"], now=NOW)
    types = [e["type"] for e in svc.log.read()]
    assert "delegation.set" in types and "delegation.revoked" in types
    assert svc.log.verify() == (True, None)


def test_delegation_api(svc):
    c = TestClient(create_app(svc, guard=False))
    mgr = {"X-Yoraito-User": "bob", "X-Yoraito-Roles": "manager"}
    today = datetime.now(timezone.utc).date()  # the service judges "active" by the UTC date, whatever the local clock says
    body = {"delegate": "erin", "role": "manager", "start": today.isoformat(), "end": (today + timedelta(days=3)).isoformat()}
    r = c.post("/api/delegations", headers=mgr, json=body)
    assert r.status_code == 200 and r.json()["status"] == "active" and r.json()["delegator"] == "bob"
    assert c.post("/api/delegations", headers={"X-Yoraito-User": "alice"}, json=body).status_code == 409
    assert c.post("/api/delegations", headers=mgr, json={"delegate": "erin"}).status_code == 422
    assert c.post("/api/delegations", headers=mgr, json={**body, "end": "nope"}).status_code == 422
    assert [d["delegate"] for d in c.get("/api/delegations").json()] == ["erin"]
    eid = svc.create(ALICE, "50", "USD", "V", today, receipt_sha256="ab" * 32)["id"]
    svc.submit(ALICE, eid)
    ok = c.post(f"/api/expenses/{eid}/approve", headers={"X-Yoraito-User": "erin"}, json={})
    assert ok.status_code == 200 and ok.json()["approvals"][0]["on_behalf_of"] == "bob"
    gone = c.post(f"/api/delegations/{r.json()['delegation_id']}/revoke", headers=mgr)
    assert gone.status_code == 200 and gone.json()["status"] == "revoked"
    assert c.post("/api/delegations/missing/revoke", headers=mgr).status_code == 404
