from datetime import date
from decimal import Decimal as D

import pytest
from conftest import ALICE, BOB, CAROL
from fastapi.testclient import TestClient

from yoraito_expenses import reports
from yoraito_expenses.daemon import create_app


def approved(svc, amount, vendor, day, currency="USD", rate=None, **kw):
    eid = svc.create(ALICE, amount, currency, vendor, day, fx_rate=rate, **kw)["id"]
    svc.submit(ALICE, eid)
    svc.approve(BOB, eid)
    return eid


@pytest.fixture
def books(svc):
    approved(svc, "100.10", "Cafe", date(2026, 10, 5), category_id="meals", department="eng")
    approved(svc, "200.20", "Cafe", date(2026, 11, 5), category_id="meals", department="eng")
    approved(svc, "50.05", "Delta", date(2026, 11, 9), category_id="travel")
    paid = approved(svc, "10.00", "Cafe", date(2026, 11, 20), category_id="meals", department="ops")
    svc.schedule(CAROL, [paid], "ach", date(2026, 11, 30))
    svc.pay(CAROL, paid, date(2026, 11, 30))
    svc.create(ALICE, "999", "USD", "Draft Co", date(2026, 11, 1), category_id="meals")  # a draft: not spend
    pending = svc.create(ALICE, "888", "USD", "Pending Co", date(2026, 11, 1), category_id="meals")["id"]
    svc.submit(ALICE, pending)
    return svc


def by_key(report):
    return {r["key"]: r for r in report["rows"]}


def test_only_committed_money_counts_by_default(books):
    out = reports.summarize(list(books.all().values()), "category_id")
    rows = by_key(out)
    assert rows["meals"]["total"] == D("310.30") and rows["meals"]["count"] == 3  # no draft, no pending
    assert rows["travel"]["total"] == D("50.05")
    assert out["total"] == D("360.35") and out["count"] == 4 and out["base_currency"] == "USD"


def test_the_total_is_exactly_the_sum_of_the_rows(books):
    for group in reports.GROUPS:
        out = reports.summarize(list(books.all().values()), group, statuses=reports.ALL_STATUSES)
        assert out["total"] == sum((r["total"] for r in out["rows"]), D(0))
        assert out["count"] == sum(r["count"] for r in out["rows"])


def test_rows_are_largest_first_and_missing_values_are_labelled(books):
    out = reports.summarize(list(books.all().values()), "department")
    totals = [r["total"] for r in out["rows"]]
    assert totals == sorted(totals, reverse=True)
    assert out["rows"][0]["key"] == "eng" and out["rows"][0]["total"] == D("300.30")
    assert reports.NONE_LABEL in by_key(out)  # the travel expense has no department


def test_period_filter_is_inclusive_and_month_grouping_works(books):
    out = reports.summarize(list(books.all().values()), "month", start=date(2026, 11, 1), end=date(2026, 11, 20))
    assert list(by_key(out)) == ["2026-11"] and out["total"] == D("260.25")
    edge = reports.summarize(list(books.all().values()), "month", start=date(2026, 11, 20), end=date(2026, 11, 20))
    assert edge["total"] == D("10.00")


def test_statuses_can_be_widened_to_see_pending_and_drafts(books):
    out = reports.summarize(list(books.all().values()), "status", statuses=reports.ALL_STATUSES)
    rows = by_key(out)
    assert rows["draft"]["total"] == D("999.00") and rows["submitted"]["total"] == D("888.00")


def test_foreign_currency_is_summed_in_the_base_currency_at_the_stored_rate(svc):
    approved(svc, "100", "Hotel", date(2026, 11, 2), currency="EUR", rate="1.0825")
    approved(svc, "10", "Taxi", date(2026, 11, 3))
    out = reports.summarize(list(svc.all().values()), "vendor")
    assert by_key(out)["Hotel"]["total"] == D("108.25") and out["total"] == D("118.25")


def test_bad_arguments_are_refused(books):
    expenses = list(books.all().values())
    for bad in ({"group_by": "nonsense"}, {"group_by": "vendor", "statuses": ("approved", "wat")},
                {"group_by": "vendor", "start": date(2026, 12, 1), "end": date(2026, 1, 1)}):
        with pytest.raises(ValueError):
            reports.summarize(expenses, **bad)


def test_empty_books_give_an_empty_report(svc):
    out = reports.summarize([], "vendor")
    assert out["rows"] == [] and out["total"] == D(0) and out["count"] == 0


def test_report_api(books):
    c = TestClient(create_app(books, guard=False))
    out = c.get("/api/reports/summary", params={"group_by": "category_id"}).json()
    assert out["total"] == "360.35" and out["rows"][0]["key"] == "meals" and out["rows"][0]["total"] == "310.30"
    month = c.get("/api/reports/summary", params={"group_by": "month", "start": "2026-11-01", "end": "2026-11-30"}).json()
    assert month["total"] == "260.25"
    wide = c.get("/api/reports/summary", params={"group_by": "status", "statuses": "draft,submitted"}).json()
    assert wide["total"] == "1887.00"
    assert c.get("/api/reports/summary", params={"group_by": "bogus"}).status_code == 422
    assert c.get("/api/reports/summary", params={"start": "not-a-date"}).status_code == 422
    assert c.get("/api/reports/summary", params={"statuses": "wat"}).status_code == 422
