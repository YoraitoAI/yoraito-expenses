import csv
import io
import json
import zipfile
from datetime import date

import pytest
from conftest import ALICE, BOB, CAROL
from fastapi.testclient import TestClient

from yoraito_expenses import categories as cat
from yoraito_expenses import evidence
from yoraito_expenses.daemon import create_app

NOV = date(2026, 11, 10)
FIN = {"X-Yoraito-User": "carol", "X-Yoraito-Roles": "finance"}


def chart(svc):
    svc.set_category(CAROL, "travel", "Travel", gl_account_code="6200")
    svc.set_category(CAROL, "taxi", "Taxi", parent_id="travel")  # no code of its own: books to Travel's
    svc.set_category(CAROL, "air", "Air", parent_id="travel", gl_account_code="6210")
    svc.set_category(CAROL, "misc", "Misc")  # uncoded all the way up


def spend(svc, category_id, amount):
    eid = svc.create(ALICE, amount, "USD", "V", NOV, category_id=category_id, receipt_sha256="ab" * 32)["id"]
    svc.submit(ALICE, eid)
    return eid


def test_a_subcategory_books_to_its_own_code_else_its_parents(svc):
    chart(svc)
    assert [svc.gl_account(c) for c in ("travel", "taxi", "air", "misc")] == ["6200", "6200", "6210", None]
    assert svc.gl_account(None) is None and svc.gl_account("unknown") is None


def test_inheritance_reaches_through_several_levels(svc):
    svc.set_category(CAROL, "a", "A", gl_account_code="1000")
    svc.set_category(CAROL, "b", "B", parent_id="a")
    svc.set_category(CAROL, "c", "C", parent_id="b")
    assert svc.gl_account("c") == "1000"


def test_gl_codes_are_trimmed_and_validated(svc):
    assert svc.set_category(CAROL, "x", "X", gl_account_code="  6200-100 ")["gl_account_code"] == "6200-100"
    assert svc.set_category(CAROL, "y", "Y", gl_account_code="   ")["gl_account_code"] is None
    assert svc.set_category(CAROL, "w", "W", gl_account_code="6200\n")["gl_account_code"] == "6200"  # trimmed, not refused
    for bad in ("=1+1", "-5", "+1", "@sum", "62 00", "6200;", "x" * 33):
        with pytest.raises(ValueError, match="GL account code"):
            svc.set_category(CAROL, "z", "Z", gl_account_code=bad)
    assert "z" not in svc.categories()  # refused, nothing recorded


def test_check_gl_code_accepts_real_account_numbers():
    for ok in ("6200", "6200.10", "6200-100", "EXP:TRAVEL", "5000/01", "a" * 32):
        assert cat.check_gl_code(ok) == ok


def test_with_gl_account_does_not_touch_the_stored_expense(svc):
    chart(svc)
    eid = spend(svc, "taxi", "30")
    (row,) = svc.with_gl_account([svc.get(eid)])
    assert row["gl_account"] == "6200" and "gl_account" not in svc.get(eid)


def test_recoding_a_category_recodes_history_in_the_next_report(svc):
    chart(svc)
    eid = spend(svc, "taxi", "30")
    svc.set_category(CAROL, "travel", "Travel", gl_account_code="6300")
    assert svc.with_gl_account([svc.get(eid)])[0]["gl_account"] == "6300"


def test_csv_and_evidence_pack_have_a_gl_account_column(svc, tmp_path):
    chart(svc)
    spend(svc, "taxi", "30")
    spend(svc, "misc", "5")
    c = TestClient(create_app(svc, guard=False))
    rows = list(csv.DictReader(io.StringIO(c.get("/api/exports/expenses.csv").content.decode("utf-8-sig"), newline="")))
    assert sorted((r["category"], r["gl_account"]) for r in rows) == [("Misc", ""), ("Taxi", "6200")]
    zf = zipfile.ZipFile(io.BytesIO(c.get("/api/exports/evidence.zip", headers=FIN).content))
    packed = list(csv.DictReader(io.StringIO(zf.read("expenses.csv").decode("utf-8"), newline="")))
    assert sorted(r["gl_account"] for r in packed) == ["", "6200"]
    assert json.loads(zf.read("manifest.json"))["expenses"] == 2


def test_evidence_build_without_enrichment_still_works(svc):
    spend(svc, None, "5")  # callers that pass plain expenses get an empty column, not a crash
    buf = io.BytesIO()
    evidence.build(buf, list(svc.all().values()), svc.log.read(), log_intact=True, first_break_line=None)
    assert zipfile.ZipFile(io.BytesIO(buf.getvalue())).testzip() is None


def test_report_by_gl_account_adds_up_and_names_the_uncoded(svc):
    chart(svc)
    for category, amount in (("taxi", "30"), ("travel", "20"), ("air", "400"), ("misc", "5")):
        svc.approve(BOB, spend(svc, category, amount))
    c = TestClient(create_app(svc, guard=False))
    r = c.get("/api/reports/summary?group_by=gl_account").json()
    assert {row["key"]: (row["total"], row["count"]) for row in r["rows"]} == {
        "6210": ("400.00", 1), "6200": ("50.00", 2), "(none)": ("5.00", 1)}
    assert r["total"] == "455.00" and sum(row["count"] for row in r["rows"]) == r["count"] == 4


def test_unknown_report_group_still_refused(svc):
    c = TestClient(create_app(svc, guard=False))
    assert c.get("/api/reports/summary?group_by=nope").status_code == 422

