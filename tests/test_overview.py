from datetime import date
from decimal import Decimal as D

from conftest import ALICE, BOB, CAROL
from fastapi.testclient import TestClient

from yoraito_expenses import reports
from yoraito_expenses.daemon import create_app

NOV = date(2026, 11, 10)
TODAY = date(2026, 11, 20)


def make(svc, amount, *, day=NOV, **kw):
    return svc.create(ALICE, amount, "USD", "V", day, **kw)["id"]


def approve(svc, eid):
    svc.submit(ALICE, eid)
    svc.approve(BOB, eid)


def books(svc):
    make(svc, "5")  # draft, no flag
    sub1 = make(svc, "42.50")
    svc.submit(ALICE, sub1)  # submitted, flagged only if it needs a receipt (over 25 with no receipt): yes
    sub2 = make(svc, "0.10", receipt_sha256="ab" * 32)
    svc.submit(ALICE, sub2)  # submitted, small, with a receipt: no flag
    sub3 = make(svc, "0.20", receipt_sha256="cd" * 32)
    svc.submit(ALICE, sub3)
    ok = make(svc, "100.00", receipt_sha256="ef" * 32)
    approve(svc, ok)  # approved, unpaid
    paid = make(svc, "60.00", receipt_sha256="01" * 32)
    approve(svc, paid)
    svc.schedule(CAROL, [paid], "ach", date(2026, 11, 30))
    svc.pay(CAROL, paid, date(2026, 11, 30))
    rej = make(svc, "300")
    svc.submit(ALICE, rej)
    svc.reject(BOB, rej, "no")
    return svc


def test_awaiting_and_unpaid_are_exact_sums(svc):
    out = reports.overview(list(books(svc).all().values()), [], TODAY)
    # submitted: 42.50, 0.10, 0.20 (the rejected one is no longer awaiting)
    assert out["awaiting_approval"]["count"] == 3 and out["awaiting_approval"]["total"] == D("42.80")
    assert out["approved_unpaid"]["count"] == 1 and out["approved_unpaid"]["total"] == D("100.00")


def test_sums_do_not_drift_like_floats(svc):
    for amount in ("0.10", "0.20"):
        eid = make(svc, amount, receipt_sha256="aa" * 32 if amount == "0.10" else "bb" * 32)
        svc.submit(ALICE, eid)
    out = reports.overview(list(svc.all().values()), [], TODAY)
    assert out["awaiting_approval"]["total"] == D("0.30")  # 0.1 + 0.2 is 0.30000000000000004 as floats


def test_paid_rejected_and_void_do_not_count_as_waiting_or_flagged(svc):
    out = reports.overview(list(books(svc).all().values()), [], TODAY)
    # flagged: only active expenses with a flag. 42.50 has none-receipt flag; the draft 5 does not (under 25).
    assert out["flagged"]["count"] == 1
    assert out["approved_unpaid"]["count"] == 1  # the paid one is gone


def test_a_flag_on_a_closed_expense_is_not_flagged_for_a_look(svc):
    rej = make(svc, "300")
    svc.submit(ALICE, rej)  # needs a receipt: flagged
    svc.reject(BOB, rej, "no")
    assert reports.overview(list(svc.all().values()), [], TODAY)["flagged"]["count"] == 0


def test_budget_is_the_most_used_one_covering_today(svc):
    svc.set_budget(CAROL, "2026-11", "1000")
    svc.set_budget(CAROL, "2026-11", "200", department="eng")
    svc.set_budget(CAROL, "2025", "10")  # a past year: ignored even though it is tiny
    approve(svc, make(svc, "150", department="eng", receipt_sha256="aa" * 32))
    out = reports.overview(list(svc.all().values()), svc.budget_positions(), TODAY)
    assert out["budget"]["amount"] == D("200.00") and out["budget"]["pct"] == D("75.00")


def test_no_budget_covering_today_gives_none(svc):
    svc.set_budget(CAROL, "2025", "100")
    assert reports.overview([], svc.budget_positions(), TODAY)["budget"] is None


def test_empty_books(svc):
    out = reports.overview([], [], TODAY)
    assert out["awaiting_approval"] == {"count": 0, "total": D(0)} and out["flagged"] == {"count": 0}
    assert out["base_currency"] is None and out["budget"] is None


def test_summary_and_config_api(svc, monkeypatch):
    c = TestClient(create_app(svc, guard=False))
    books(svc)
    out = c.get("/api/summary").json()
    assert out["base_currency"] == "USD" and out["awaiting_approval"]["total"] == "42.80"
    assert out["approved_unpaid"]["count"] == 1 and out["budget"] is None
    cfg = c.get("/api/config").json()
    assert cfg["budget_warn_pct"] == "80" and cfg["budget_block_pct"] == "100"


def test_summary_of_an_empty_system_still_names_the_currency(svc):
    out = TestClient(create_app(svc, guard=False)).get("/api/summary").json()
    assert out["base_currency"] == "USD" and out["awaiting_approval"] == {"count": 0, "total": "0"}
