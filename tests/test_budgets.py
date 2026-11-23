from datetime import date
from decimal import Decimal as D

import pytest
from conftest import ALICE, BOB, CAROL
from fastapi.testclient import TestClient
from yoraito_core.storage import SnapshotStore

from yoraito_expenses import budgets, snapshots
from yoraito_expenses.daemon import create_app
from yoraito_expenses.policy import Policy, PolicyError
from yoraito_expenses.service import ExpenseService

NOV = date(2026, 11, 10)


@pytest.mark.parametrize("period,start,end", [
    ("2026", date(2026, 1, 1), date(2026, 12, 31)),
    ("2026-Q4", date(2026, 10, 1), date(2026, 12, 31)),
    ("2026-Q1", date(2026, 1, 1), date(2026, 3, 31)),
    ("2026-11", date(2026, 11, 1), date(2026, 11, 30)),
    ("2026-12", date(2026, 12, 1), date(2026, 12, 31)),
    ("2028-02", date(2028, 2, 1), date(2028, 2, 29)),  # leap year
])
def test_periods(period, start, end):
    assert budgets.parse_period(period) == (start, end)


@pytest.mark.parametrize("bad", ["", "26-11", "2026-13", "2026-Q5", "2026-1", "November"])
def test_bad_periods_are_refused(bad):
    with pytest.raises(ValueError):
        budgets.parse_period(bad)


def approved(svc, amount, vendor="V", day=NOV, **kw):
    eid = svc.create(ALICE, amount, "USD", vendor, day, **kw)["id"]
    svc.submit(ALICE, eid)
    svc.approve(BOB, eid)
    return eid


def test_only_finance_sets_budgets(svc):
    with pytest.raises(PolicyError):
        svc.set_budget(ALICE, "2026-11", "1000")
    with pytest.raises(PolicyError):
        svc.set_budget(BOB, "2026-11", "1000")
    assert svc.set_budget(CAROL, "2026-11", "1000")["amount"] == D("1000.00")
    for bad in ("0", "-5"):
        with pytest.raises(ValueError):
            svc.set_budget(CAROL, "2026-11", bad)


def test_spent_is_computed_from_expenses_and_never_stored(svc):
    svc.set_budget(CAROL, "2026-11", "1000", category_id="travel")
    pos = lambda: svc.budget_positions()[0]  # noqa: E731
    assert pos()["committed"] == 0
    approved(svc, "100", category_id="travel")
    assert pos()["committed"] == D("100.00") and pos()["remaining"] == D("900.00")
    draft = svc.create(ALICE, "50", "USD", "V", NOV, category_id="travel")["id"]
    assert pos()["committed"] == D("100.00")  # a draft is not committed
    svc.submit(ALICE, draft)
    assert pos()["pending"] == D("50.00") and pos()["committed"] == D("100.00")  # submitted is pending only
    approved(svc, "70", category_id="meals")  # another category: not counted
    approved(svc, "70", category_id="travel", day=date(2026, 12, 2))  # another period: not counted
    assert pos()["committed"] == D("100.00")


def test_approved_but_unpaid_counts_as_committed_and_rejected_does_not(svc):
    svc.set_budget(CAROL, "2026-11", "1000")
    a = approved(svc, "100")
    svc.schedule(CAROL, [a], "ach", date(2026, 11, 30))
    svc.pay(CAROL, a, date(2026, 11, 30))
    r = svc.create(ALICE, "900", "USD", "V", NOV)["id"]
    svc.submit(ALICE, r)
    svc.reject(BOB, r, "no")
    assert svc.budget_positions()[0]["committed"] == D("100.00")


def test_scope_empty_means_any(svc):
    svc.set_budget(CAROL, "2026", "1000")  # company-wide for the year
    approved(svc, "100", category_id="x", department="eng")
    assert svc.budget_positions()[0]["committed"] == D("100.00")
    svc.set_budget(CAROL, "2026-11", "500", department="eng")
    by = {p["department"]: p for p in svc.budget_positions()}
    assert by["eng"]["committed"] == D("100.00")


def test_state_thresholds_follow_the_policy(svc):
    svc.set_budget(CAROL, "2026-11", "100")
    approved(svc, "79")
    assert svc.budget_positions()[0]["state"] == "ok"
    approved(svc, "1")
    assert svc.budget_positions()[0]["state"] == "warn"  # 80%
    last = svc.create(ALICE, "20", "USD", "V", NOV)["id"]
    assert svc.submit(ALICE, last)["levels"] == ["manager", "finance"]  # reaching 100% adds finance
    svc.approve(BOB, last)
    assert svc.budget_positions()[0]["committed"] == D("80.00")  # not committed until finance approves too
    svc.approve(CAROL, last)
    pos = svc.budget_positions()[0]
    assert pos["state"] == "over" and pos["pct"] == D("100.00")


def test_breaching_a_budget_adds_the_finance_level_and_a_flag(svc):
    svc.set_budget(CAROL, "2026-11", "300")
    approved(svc, "200")
    eid = svc.create(ALICE, "150", "USD", "V", NOV)["id"]  # 200 + 150 = 117% of 300
    sub = svc.submit(ALICE, eid)
    assert sub["levels"] == ["manager", "finance"]
    assert any("budget at" in f and "extra approval" in f for f in sub["flags"])


def test_a_warning_adds_a_flag_but_no_level(svc):
    svc.set_budget(CAROL, "2026-11", "300")
    eid = svc.create(ALICE, "250", "USD", "V", NOV)["id"]  # 83%
    sub = svc.submit(ALICE, eid)
    assert sub["levels"] == ["manager"] and any("budget at 83" in f for f in sub["flags"])


def test_the_expense_is_not_counted_twice_when_it_is_already_submitted(svc):
    svc.set_budget(CAROL, "2026-11", "1000")
    eid = svc.create(ALICE, "100", "USD", "V", NOV)["id"]
    svc.submit(ALICE, eid)
    looked = svc.budget_lookup(svc.get(eid))
    assert looked.committed == D("100.00")  # itself once, not as pending plus candidate


def test_the_tightest_applicable_budget_wins(svc):
    svc.set_budget(CAROL, "2026", "100000")
    svc.set_budget(CAROL, "2026-11", "200", category_id="meals")
    eid = svc.create(ALICE, "190", "USD", "V", NOV, category_id="meals")["id"]
    assert svc.budget_lookup(svc.get(eid)).amount == D("200.00")


def test_changing_and_removing_a_budget_is_in_the_audit_trail(svc):
    b = svc.set_budget(CAROL, "2026-11", "100")["budget_id"]
    svc.set_budget(CAROL, "2026-11", "250", budget_id=b)
    assert svc.budgets()[b]["amount"] == D("250.00")
    svc.remove_budget(CAROL, b)
    assert svc.budgets() == {}
    assert [e["type"] for e in svc.log.read()] == ["budget.set", "budget.set", "budget.removed"]
    assert svc.log.verify() == (True, None)


def test_budgets_are_projected_to_parquet(svc, tmp_path):
    svc.set_budget(CAROL, "2026-Q4", "5000", department="eng")
    store = SnapshotStore(tmp_path / "storage")
    snapshots.sync(store, "t1", svc.log.read())
    row = store.sql("t1", "select period, amount, department, currency from expense_budgets").to_pylist()[0]
    assert (row["period"], str(row["amount"]), row["department"], row["currency"]) == ("2026-Q4", "5000.0000", "eng", "USD")


def test_budget_api(svc):
    c = TestClient(create_app(svc, guard=False))
    fin = {"X-Yoraito-User": "carol", "X-Yoraito-Roles": "finance"}
    alice = {"X-Yoraito-User": "alice"}
    assert c.post("/api/budgets", headers=alice, json={"period": "2026-11", "amount": "100"}).status_code == 409
    made = c.post("/api/budgets", headers=fin, json={"period": "2026-11", "amount": "100"}).json()
    assert c.post("/api/budgets", headers=fin, json={"amount": "100"}).status_code == 422
    assert c.post("/api/budgets", headers=fin, json={"period": "soon", "amount": "100"}).status_code == 422
    listed = c.get("/api/budgets").json()
    assert listed[0]["budget_id"] == made["budget_id"] and listed[0]["state"] == "ok"
    assert c.delete(f"/api/budgets/{made['budget_id']}", headers=fin).json()["removed"] == made["budget_id"]
    assert c.delete("/api/budgets/nope", headers=fin).status_code == 404
    assert c.get("/api/budgets").json() == []


def test_no_budget_means_no_budget_flags_or_levels(svc):
    eid = svc.create(ALICE, "100", "USD", "V", NOV)["id"]
    sub = svc.submit(ALICE, eid)
    assert sub["levels"] == ["manager"] and not any("budget" in f for f in sub["flags"])
    assert isinstance(ExpenseService(svc.log, Policy()).budget_positions(), list)
