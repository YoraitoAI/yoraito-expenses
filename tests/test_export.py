import csv
import io
from datetime import date

from conftest import ALICE, BOB, CAROL
from fastapi.testclient import TestClient

from yoraito_expenses.daemon import create_app
from yoraito_expenses.export import COLUMNS, expenses_csv, safe_text

NOV = date(2026, 11, 10)


def parse(text: str) -> list[dict]:
    return list(csv.DictReader(io.StringIO(text.lstrip("﻿"), newline="")))


def make(svc, owner, amount, vendor="V", on=NOV, **kw):
    return svc.create(owner, amount, "USD", vendor, on, **kw)["id"]


def test_one_row_per_expense_with_exact_amounts_and_a_header(svc):
    make(svc, ALICE, "1234567.50", vendor="Big Co")
    make(svc, ALICE, "0.10")
    text = expenses_csv(list(svc.all().values()))
    assert text.splitlines()[0] == ",".join(COLUMNS)
    rows = parse(text)
    assert sorted(r["amount"] for r in rows) == ["0.10", "1234567.50"]  # plain decimals: no separators, no float
    assert all(r["base_currency"] == "USD" and r["status"] == "draft" for r in rows)


def test_approvers_payment_and_flags_are_included(svc):
    eid = make(svc, ALICE, "10", receipt_sha256="ab" * 32)
    svc.submit(ALICE, eid)
    svc.approve(BOB, eid)
    batch = svc.schedule(CAROL, [eid], "ach", date(2026, 11, 30))["batch_id"]
    svc.pay_batch(CAROL, batch, date(2026, 11, 30), "ACH-1")
    (row,) = parse(expenses_csv(list(svc.all().values())))
    assert (row["approved_by"], row["batch_id"], row["paid_date"], row["payment_reference"]) == ("bob", batch, "2026-11-30", "ACH-1")
    assert row["receipt_sha256"] == "ab" * 32


def test_cells_that_would_run_as_formulas_are_neutralised(svc):
    for bad in ("=HYPERLINK(\"http://evil\",\"x\")", "+1+1", "-2", "@SUM(A1)", "\tx", "\rx"):
        assert safe_text(bad).startswith("'" + bad[0])
    assert safe_text("Blue Bottle") == "Blue Bottle" and safe_text(None) == "" and safe_text("a=b") == "a=b"
    make(svc, ALICE, "5", vendor="=cmd|' /C calc'!A0", description="@x")
    (row,) = parse(expenses_csv(list(svc.all().values())))
    assert row["vendor"].startswith("'=") and row["description"] == "'@x"


def test_commas_quotes_and_newlines_survive_a_round_trip(svc):
    make(svc, ALICE, "5", vendor='Smith, "Jones" & Co', description="line one\nline two")
    (row,) = parse(expenses_csv(list(svc.all().values())))
    assert row["vendor"] == 'Smith, "Jones" & Co' and row["description"] == "line one\nline two"


def test_filters_by_status_and_dates_inclusive_oldest_first(svc):
    make(svc, ALICE, "1", vendor="A", on=date(2026, 11, 1))
    b = make(svc, ALICE, "2", vendor="B", on=date(2026, 11, 15))
    make(svc, ALICE, "3", vendor="C", on=date(2026, 12, 1))
    svc.submit(ALICE, b)
    everything = list(svc.all().values())
    assert [r["vendor"] for r in parse(expenses_csv(everything))] == ["A", "B", "C"]
    assert [r["vendor"] for r in parse(expenses_csv(everything, statuses=("submitted",)))] == ["B"]
    assert [r["vendor"] for r in parse(expenses_csv(everything, start=date(2026, 11, 1), end=date(2026, 11, 15)))] == ["A", "B"]
    assert parse(expenses_csv([])) == []


def test_empty_export_is_just_the_header(svc):
    assert expenses_csv([]) == ",".join(COLUMNS) + "\r\n"


def test_export_api(svc):
    c = TestClient(create_app(svc, guard=False))
    make(svc, ALICE, "9.99", vendor="Café")
    r = c.get("/api/exports/expenses.csv")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert "attachment" in r.headers["content-disposition"]
    assert r.content.startswith(b"\xef\xbb\xbf")  # UTF-8 BOM so Excel keeps the accent
    assert parse(r.content.decode("utf-8"))[0]["vendor"] == "Café"
    assert parse(c.get("/api/exports/expenses.csv?status=paid").content.decode("utf-8")) == []
    assert c.get("/api/exports/expenses.csv?start=nope").status_code == 422
