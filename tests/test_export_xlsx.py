import io
from datetime import date
from decimal import Decimal as D

import pytest
from conftest import ALICE, CAROL
from fastapi.testclient import TestClient

openpyxl = pytest.importorskip("openpyxl")

from yoraito_expenses import export  # noqa: E402
from yoraito_expenses.daemon import create_app  # noqa: E402

NOV = date(2026, 11, 10)


def book(svc, **kw):
    data = export.expenses_xlsx(svc.with_gl_account(list(svc.all().values())), kw.pop("names", {}), **kw)
    return openpyxl.load_workbook(io.BytesIO(data))


def table(sheet):
    rows = list(sheet.iter_rows(values_only=True))
    return [dict(zip(rows[0], r)) for r in rows[1:]]


def make(svc, amount, vendor="V", category_id=None, on=NOV, **kw):
    return svc.create(ALICE, amount, "USD", vendor, on, category_id=category_id, **kw)["id"]


def test_two_sheets_with_the_same_columns_as_the_csv(svc):
    make(svc, "30.00")
    wb = book(svc)
    assert wb.sheetnames == ["Expenses", "Totals"]
    assert tuple(c.value for c in wb["Expenses"][1]) == export.COLUMNS


def test_amounts_are_numbers_that_sum_and_keep_the_cents(svc):
    make(svc, "0.10")
    make(svc, "0.20")
    make(svc, "1234567.89")
    sheet = book(svc)["Expenses"]
    values = [r["amount"] for r in table(sheet)]
    assert all(isinstance(v, (int, float)) for v in values)
    assert sorted(D(str(v)) for v in values) == [D("0.10"), D("0.20"), D("1234567.89")]
    assert D(str(sum(D(str(v)) for v in values))) == D("1234568.19")  # what a SUM() in the sheet would show
    col = [c.value for c in sheet[1]].index("amount") + 1
    assert sheet.cell(row=2, column=col).number_format == "#,##0.00"


def test_text_that_would_run_as_a_formula_stays_text(svc):
    make(svc, "5", vendor='=HYPERLINK("http://evil","x")', description="@SUM(A1)")
    wb = book(svc)
    (row,) = table(wb["Expenses"])
    assert row["vendor"].startswith("'=") and row["description"] == "'@SUM(A1)"
    for sheet in wb:
        assert not any(c.data_type == "f" for r in sheet.iter_rows() for c in r)  # no live formula anywhere


def test_totals_by_category_and_gl_account_add_up(svc):
    svc.set_category(CAROL, "travel", "Travel", gl_account_code="6200")
    svc.set_category(CAROL, "taxi", "Taxi", parent_id="travel")
    make(svc, "30.00", category_id="taxi")
    make(svc, "20.00", category_id="taxi")
    make(svc, "5.00")
    totals = table(book(svc, names={"travel": "Travel", "taxi": "Taxi"})["Totals"])
    assert [(r["category"], r["gl_account"], r["expenses"], D(str(r["total"]))) for r in totals] == [
        ("Taxi", "6200", 2, D("50.00")), ("(none)", "(none)", 1, D("5.00"))]
    assert sum(D(str(r["total"])) for r in totals) == D("55.00")


def test_filters_match_the_csv(svc):
    make(svc, "1", vendor="A", on=date(2026, 11, 1))
    eid = make(svc, "2", vendor="B", on=date(2026, 11, 15))
    svc.submit(ALICE, eid)
    wb = book(svc, statuses=("submitted",))
    assert [r["vendor"] for r in table(wb["Expenses"])] == ["B"]
    wb = book(svc, start=date(2026, 11, 10), end=date(2026, 11, 30))
    assert [r["vendor"] for r in table(wb["Expenses"])] == ["B"]


def test_an_empty_export_is_still_a_valid_workbook(svc):
    wb = book(svc)
    assert table(wb["Expenses"]) == [] and table(wb["Totals"]) == []


def test_api(svc):
    c = TestClient(create_app(svc, guard=False))
    make(svc, "9.99", vendor="Café")
    r = c.get("/api/exports/expenses.xlsx")
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/vnd.openxmlformats")
    assert "expenses.xlsx" in r.headers["content-disposition"] and r.content[:2] == b"PK"
    assert table(openpyxl.load_workbook(io.BytesIO(r.content))["Expenses"])[0]["vendor"] == "Café"
    assert c.get("/api/exports/expenses.xlsx?start=nope").status_code == 422


def test_without_openpyxl_the_api_says_how_to_get_it(svc, monkeypatch):
    def missing(*a, **k):
        raise ImportError("excel needs openpyxl: pip install 'yoraito-expenses[excel]'")

    monkeypatch.setattr(export, "expenses_xlsx", missing)
    r = TestClient(create_app(svc, guard=False)).get("/api/exports/expenses.xlsx")
    assert r.status_code == 501
    assert "pip install 'yoraito-expenses[excel]'" in r.json()["detail"]
