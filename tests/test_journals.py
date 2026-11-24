"""Accounting journals: balanced, posted once, never to a guessed account, and safe to open in a spreadsheet or import."""

import uuid
from datetime import date
from decimal import Decimal

import pytest
from conftest import ALICE, BOB, CAROL
from fastapi.testclient import TestClient

from yoraito_expenses import journals, policy as pol
from yoraito_expenses.daemon import create_app
from yoraito_expenses.service import Actor

PAYABLE = "2100"
ROOT = Actor.of("root", "admin")


@pytest.fixture
def books(svc):
    svc.set_category(CAROL, "meals", "Meals", gl_account_code="6100")
    svc.set_category(CAROL, "travel", "Travel", gl_account_code="6200")
    svc.set_category(CAROL, "misc", "Misc")  # no GL account
    return svc


def approved(svc, amount="100", vendor="Cafe", category="meals", on=date(2026, 11, 10), who=ALICE, **kw):
    e = svc.create(who, amount, kw.pop("currency", "USD"), vendor, on, category_id=category, receipt_sha256=uuid.uuid4().hex * 2, **kw)["id"]
    svc.submit(who, e)
    while svc.get(e)["status"] == "submitted":
        step = svc.get(e)["levels"][len(svc.get(e)["approvals"])]
        svc.approve(Actor.of({"manager": "bob", "finance": "carol", "cfo": "dan"}[step], step), e)
    return e


def lines_of(journal):
    return [ln for e in journal["entries"] for ln in e["lines"]]


def make(svc, fmt="csv", **kw):
    meta = svc.create_journal(CAROL, fmt, PAYABLE, **kw)
    return meta, svc.journals()[meta["journal_id"]]


# ── the entries ──

def test_each_expense_is_a_balanced_entry_debiting_its_category_and_crediting_payable(books):
    approved(books, "40.50", "Blue Bottle", "meals")
    approved(books, "200", "Hotel", "travel")
    meta, j = make(books)
    assert meta["count"] == 2 and meta["total"] == "240.50"
    for e in j["entries"]:
        assert sum(Decimal(l["debit"]) for l in e["lines"]) == sum(Decimal(l["credit"]) for l in e["lines"])
        assert e["lines"][-1] == {"account": PAYABLE, "debit": "0", "credit": e["lines"][-1]["credit"]}
    assert {l["account"] for l in lines_of(j) if Decimal(l["debit"])} == {"6100", "6200"}


def test_a_split_expense_debits_each_category_and_still_balances_to_the_cent(books):
    e = books.create(ALICE, "100.00", "USD", "Conference", date(2026, 11, 10), receipt_sha256="cd" * 32,
                     splits=[{"category_id": "meals", "amount": "33.33"}, {"category_id": "travel", "amount": "66.67"}])["id"]
    books.submit(ALICE, e)
    books.approve(BOB, e)
    while books.get(e)["status"] == "submitted":
        books.approve(CAROL, e)
    _, j = make(books)
    debits = [(l["account"], l["debit"]) for l in j["entries"][0]["lines"] if Decimal(l["debit"])]
    assert debits == [("6100", "33.33"), ("6200", "66.67")]


def test_a_foreign_currency_expense_posts_in_the_base_currency(books):
    approved(books, "100", "Taxi Berlin", "travel", currency="EUR", fx_rate="1.10")
    _, j = make(books)
    assert j["entries"][0]["currency"] == "USD" and j["entries"][0]["lines"][0]["debit"] == "110.00"


def test_only_approved_scheduled_or_paid_expenses_are_exported(books):
    approved(books, "10")
    books.create(ALICE, "20", "USD", "Draft", date(2026, 11, 10), category_id="meals")           # draft
    pending = books.create(ALICE, "30", "USD", "Pending", date(2026, 11, 10), category_id="meals", receipt_sha256="ef" * 32)["id"]
    books.submit(ALICE, pending)                                                                   # submitted, not approved
    gone = books.create(ALICE, "40", "USD", "Voided", date(2026, 11, 10), category_id="meals")["id"]
    books.void(ALICE, gone)
    assert make(books)[0]["count"] == 1


# ── once, and never guessed ──

def test_an_expense_goes_into_one_journal_only(books):
    approved(books, "10", "First")
    make(books)
    with pytest.raises(ValueError, match="nothing to export"):
        make(books)
    approved(books, "20", "Second")
    meta, j = make(books)
    assert meta["count"] == 1 and "Second" in j["entries"][0]["narration"]


def test_an_expense_with_no_gl_account_is_left_out_reported_and_stays_waiting(books):
    approved(books, "10", "Coded", "meals")
    uncoded = approved(books, "25", "Mystery", "misc")
    meta, j = make(books)
    assert meta["count"] == 1 and [s["id"] for s in meta["skipped"]] == [uncoded]
    assert "no GL account" in meta["skipped"][0]["reason"]
    books.set_category(CAROL, "misc", "Misc", gl_account_code="6900")                              # now it can be posted
    again, j2 = make(books)
    assert again["count"] == 1 and j2["entries"][0]["lines"][0]["account"] == "6900"


def test_the_date_range_limits_what_is_exported(books):
    approved(books, "10", "Early", on=date(2026, 10, 5))
    approved(books, "20", "Late", on=date(2026, 11, 20))
    meta, j = make(books, start=date(2026, 11, 1), end=date(2026, 11, 30))
    assert meta["count"] == 1 and "Late" in j["entries"][0]["narration"]
    with pytest.raises(ValueError, match="start is after end"):
        make(books, start=date(2026, 12, 1), end=date(2026, 11, 1))


def test_the_payable_account_must_be_set_and_safe(books):
    approved(books)
    with pytest.raises(ValueError, match="payable account is not set"):
        books.create_journal(CAROL, "csv", None)
    with pytest.raises(ValueError, match="GL account code"):
        books.create_journal(CAROL, "csv", "2100\t666")


def test_only_finance_exports(books):
    approved(books)
    for who in (ALICE, BOB):
        with pytest.raises(pol.PolicyError):
            books.create_journal(who, "csv", PAYABLE)
    assert books.create_journal(ROOT, "csv", PAYABLE)["count"] == 1


def test_an_old_journal_is_reproduced_exactly_after_a_category_is_recoded(books):
    approved(books, "10", "Cafe", "meals")
    meta, j = make(books)
    before = journals.render(j, "csv")
    books.set_category(CAROL, "meals", "Meals", gl_account_code="7777")
    assert journals.render(books.journals()[meta["journal_id"]], "csv") == before and "6100" in before and "7777" not in before


def test_the_export_is_in_the_audit_trail(books):
    approved(books)
    make(books)
    assert [(e["type"], e["actor"]) for e in books.log.read() if e["type"] == "journal.exported"] == [("journal.exported", "carol")]


# ── formats ──

def test_csv_has_one_line_per_posting_with_a_debit_or_credit(books):
    approved(books, "40.50", "Blue Bottle")
    _, j = make(books)
    rows = journals.render(j, "csv").strip().split("\r\n")
    assert rows[0] == "journal_id,date,account,debit,credit,narration,reference,currency" and len(rows) == 3
    assert rows[1].split(",")[2:5] == ["6100", "40.50", "0"] and rows[2].split(",")[2:5] == [PAYABLE, "0", "40.50"]


def test_xero_amounts_are_signed_the_template_columns_are_used_and_dates_follow_the_chosen_style(books):
    approved(books, "40.50", "Blue Bottle", on=date(2026, 11, 9))
    _, j = make(books, "xero")
    out = journals.render(j, "xero").strip().split("\r\n")
    assert out[0] == "*Narration,*Date,Description,*AccountCode,*TaxRate,*Amount"
    cells = [r.split(",") for r in out[1:]]
    assert [c[3] for c in cells] == ["6100", PAYABLE] and [c[5] for c in cells] == ["40.50", "-40.50"] and cells[0][1] == "09/11/2026"
    assert journals.render(j, "xero", "iso").split("\r\n")[1].split(",")[1] == "2026-11-09"
    assert journals.render(j, "xero", "mdy").split("\r\n")[1].split(",")[1] == "11/09/2026"
    with pytest.raises(ValueError, match="date_format"):
        journals.render(j, "xero", "banana")


def test_quickbooks_iif_has_a_transaction_per_expense_whose_lines_sum_to_zero(books):
    approved(books, "40.50", "Blue Bottle")
    approved(books, "75", "Hotel", "travel")
    _, j = make(books, "quickbooks")
    rows = [r.split("\t") for r in journals.render(j, "quickbooks").strip().split("\r\n")]
    assert [r[0] for r in rows[:3]] == ["!TRNS", "!SPL", "!ENDTRNS"] and all(len(r) == 10 for r in rows[:2])
    body, total, kinds = rows[3:], Decimal(0), []
    for r in body:
        kinds.append(r[0])
        if r[0] == "ENDTRNS":
            assert total == 0
            total = Decimal(0)
        else:
            assert len(r) == 10
            total += Decimal(r[7])
    assert kinds == ["TRNS", "SPL", "ENDTRNS"] * 2


@pytest.mark.parametrize("fmt", ["csv", "xero", "quickbooks"])
def test_hostile_text_cannot_inject_a_formula_a_column_or_a_line(books, fmt):
    approved(books, "10", "=HYPERLINK(\"http://evil\",\"x\")\t\r\nFAKE\tROW")
    _, j = make(books, fmt)
    text = journals.render(j, fmt)
    if fmt == "quickbooks":
        assert all(len(r.split("\t")) in (1, 10) for r in text.strip().split("\r\n"))   # no stray tab made a new column
    assert "\nFAKE" not in text and "\rFAKE" not in text
    narration = j["entries"][0]["narration"]
    assert "\t" not in narration and "\n" not in narration and not narration.startswith(("=", "+", "-", "@"))


def test_account_codes_cannot_carry_a_delimiter(books):
    with pytest.raises(ValueError, match="GL account code"):
        books.set_category(CAROL, "bad", "Bad", gl_account_code='6100,"x"')


# ── through the API ──

def test_the_api_is_finance_only_and_downloads_the_exact_file(books, monkeypatch):
    monkeypatch.setenv("YORAITO_GL_PAYABLE", PAYABLE)
    approved(books, "40.50", "Blue Bottle")
    c = TestClient(create_app(books, guard=False))
    h = lambda who, roles: {"X-Yoraito-User": who, "X-Yoraito-Roles": roles}  # noqa: E731
    assert c.get("/api/journals", headers=h("alice", "employee")).status_code == 409
    assert c.post("/api/journals", headers=h("alice", "employee"), json={"format": "csv"}).status_code == 409
    listing = c.get("/api/journals", headers=h("carol", "finance")).json()
    assert listing["waiting"]["count"] == 1 and listing["payable_account"] == PAYABLE and listing["journals"] == []
    made = c.post("/api/journals", headers=h("carol", "finance"), json={"format": "xero"})
    assert made.status_code == 200 and made.json()["count"] == 1
    jid = made.json()["journal_id"]
    assert c.post("/api/journals", headers=h("carol", "finance"), json={"format": "xero"}).status_code == 422   # nothing left
    assert c.get(f"/api/journals/{jid}/download", headers=h("alice", "employee")).status_code == 409
    got = c.get(f"/api/journals/{jid}/download", headers=h("carol", "finance"))
    assert got.status_code == 200 and "*Narration" in got.text and 'filename="%s-xero.csv"' % jid in got.headers["content-disposition"]
    assert c.get("/api/journals/journal-nope/download", headers=h("carol", "finance")).status_code == 404
    assert c.post("/api/journals", headers=h("carol", "finance"), json={"start": "soon"}).status_code == 422


def test_the_api_says_clearly_when_the_payable_account_is_not_set(books, monkeypatch):
    monkeypatch.delenv("YORAITO_GL_PAYABLE", raising=False)
    approved(books)
    c = TestClient(create_app(books, guard=False))
    r = c.post("/api/journals", headers={"X-Yoraito-User": "carol", "X-Yoraito-Roles": "finance"}, json={"format": "csv"})
    assert r.status_code == 422 and "YORAITO_GL_PAYABLE" in r.json()["error"]


def test_a_foreign_currency_split_is_allocated_from_the_base_amount_so_the_entry_balances(books):
    """EUR 100.00 at 1.10 is 110.00 USD. Splits are in EUR, so each is converted by sharing the base amount, not rounded alone."""
    e = books.create(ALICE, "100.00", "EUR", "Conference", date(2026, 11, 10), receipt_sha256="12" * 32, fx_rate="1.10",
                     splits=[{"category_id": "meals", "amount": "33.33"}, {"category_id": "travel", "amount": "66.67"}])["id"]
    books.submit(ALICE, e)
    while books.get(e)["status"] == "submitted":
        step = books.get(e)["levels"][len(books.get(e)["approvals"])]
        books.approve(Actor.of({"manager": "bob", "finance": "carol", "cfo": "dan"}[step], step), e)
    _, j = make(books)
    debits = [Decimal(l["debit"]) for l in j["entries"][0]["lines"] if Decimal(l["debit"])]
    assert sum(debits) == Decimal("110.00")                       # balances to the base amount exactly
    assert Decimal(j["entries"][0]["lines"][-1]["credit"]) == Decimal("110.00")
    assert debits != [Decimal("33.33"), Decimal("66.67")]         # not the receipt's own (foreign) split amounts


def test_text_that_starts_like_a_formula_is_neutralised():
    assert journals.clean("=1+1") == "'=1+1" and journals.clean("@SUM(A1)") == "'@SUM(A1)" and journals.clean("-5") == "'-5"
    assert journals.clean("Lunch") == "Lunch" and journals.clean("a\tb\r\nc") == "a b c"
