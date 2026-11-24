"""Corporate-card statements: parsed strictly, matched only by a person, and visible only to the cardholder and finance."""

import io
from datetime import date

import pytest
from conftest import ALICE, BOB, CAROL
from fastapi.testclient import TestClient

from yoraito_expenses import cards, policy as pol
from yoraito_expenses.daemon import create_app
from yoraito_expenses.service import Actor

NOV = date(2026, 11, 20)
CSV = (b"Date,Description,Amount\n2026-11-20,BLUE BOTTLE COFFEE 4417,-4.50\n2026-11-21,AMZN Mktp US*2K,-31.00\n"
       b"2026-11-22,REFUND ACME,12.00\n2026-11-23,UNKNOWN GADGETS,-99.99\n")


# ── reading ──

def test_csv_with_negative_charges_is_normalised_so_a_charge_is_positive_and_a_refund_negative():
    lines = cards.parse(CSV)
    assert [(ln["description"], ln["amount"]) for ln in lines] == [("BLUE BOTTLE COFFEE 4417", "4.50"), ("AMZN Mktp US*2K", "31.00"),
                                                                   ("REFUND ACME", "-12.00"), ("UNKNOWN GADGETS", "99.99")]


def test_a_file_that_signs_charges_positively_is_read_the_same_way():
    lines = cards.parse(b"Date,Merchant,Amount\n2026-11-20,Cafe,4.50\n2026-11-21,Taxi,20.00\n2026-11-22,Return,-3.00\n")
    assert [ln["amount"] for ln in lines] == ["4.50", "20.00", "-3.00"]


def test_debit_and_credit_columns_and_a_semicolon_with_decimal_commas():
    lines = cards.parse("Date;Description;Debit;Credit\n20.11.2026;Cafe;4,50;\n21.11.2026;Refund;;3,00\n".encode())
    assert [ln["amount"] for ln in lines] == ["4.50", "-3.00"] and lines[0]["date"] == "2026-11-20"


def test_ambiguous_dates_must_be_stated_not_guessed():
    data = b"Date,Description,Amount\n03/04/2026,Cafe,-4.50\n"
    with pytest.raises(cards.StatementError, match="day/month or month/day"):
        cards.parse(data)
    assert cards.parse(data, dayfirst=True)[0]["date"] == "2026-04-03"
    assert cards.parse(data, dayfirst=False)[0]["date"] == "2026-03-04"
    assert cards.parse(b"Date,Description,Amount\n25/04/2026,Cafe,-4.50\n")[0]["date"] == "2026-04-25"  # obvious from the file


def test_ofx_without_closing_tags_is_read():
    ofx = (b"<OFX><CURDEF>EUR<STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20261120120000<TRNAMT>-8.40<FITID>A1<NAME>Blue Bottle"
           b"<STMTTRN><DTPOSTED>20261121<TRNAMT>-3.00<FITID>A2<MEMO>Cafe</OFX>")
    lines = cards.parse(ofx)
    assert [(ln["amount"], ln["currency"], ln["reference"]) for ln in lines] == [("8.40", "EUR", "A1"), ("3.00", "EUR", "A2")]


@pytest.mark.parametrize("data,word", [(b"", "empty"), (b"Date,Description\n2026-11-20,x\n", "columns"), (b"Date,Description,Amount\n", "no lines"),
                                        (b"Date,Description,Amount\nsoon,Cafe,-1\n", "not a date"), (b"Date,Description,Amount\n2026-11-20,Cafe,lots\n", "not an amount"),
                                        (b"<OFX><STMTTRN><DTPOSTED>20261120<STMTTRN></OFX>", "no date or amount")])
def test_bad_files_are_refused_with_a_clear_message(data, word):
    with pytest.raises(cards.StatementError, match=word):
        cards.parse(data)


def test_size_and_line_limits(monkeypatch):
    monkeypatch.setattr(cards, "MAX_LINES", 2)
    with pytest.raises(cards.StatementError, match="more than 2 lines"):
        cards.parse(b"Date,Description,Amount\n" + b"2026-11-20,Cafe,-1\n" * 3)
    monkeypatch.setattr(cards, "MAX_BYTES", 10)
    with pytest.raises(cards.StatementError, match="larger"):
        cards.parse(CSV)


def test_identical_charges_get_distinct_ids_and_the_same_charge_gets_the_same_id_again():
    two = cards.with_ids(cards.parse(b"Date,Description,Amount\n2026-11-20,Cafe,-4.50\n2026-11-20,Cafe,-4.50\n"))
    assert two[0]["line_id"] != two[1]["line_id"]
    again = cards.with_ids(cards.parse(b"Date,Description,Amount\n2026-11-20,Cafe,-4.50\n"))
    assert again[0]["line_id"] == two[0]["line_id"]


# ── the rules ──

def make_expense(svc, who, vendor, amount, on=NOV, **kw):
    return svc.create(who, amount, "USD", vendor, on, **kw)["id"]


def test_only_finance_imports_and_the_same_statement_twice_adds_nothing(svc):
    with pytest.raises(pol.PolicyError):
        svc.import_statement(ALICE, "alice", CSV)
    first = svc.import_statement(CAROL, "alice", CSV, filename="nov.csv")
    assert first["imported"] == 4 and first["credits"] == 1
    again = svc.import_statement(CAROL, "alice", CSV)
    assert again["imported"] == 0 and again["already_imported"] == 4 and again["statement_id"] is None
    assert len(svc.card_lines()) == 4


def test_suggestions_need_the_exact_amount_and_a_close_date_and_rank_by_vendor(svc):
    svc.import_statement(CAROL, "alice", CSV)
    right = make_expense(svc, ALICE, "Blue Bottle", "4.50")
    make_expense(svc, ALICE, "Other cafe", "4.50", on=date(2026, 11, 2))      # right amount, wrong month
    make_expense(svc, ALICE, "Blue Bottle", "4.60")                            # right vendor, wrong amount
    line = next(ln for ln in svc.card_lines().values() if "BLUE" in ln["description"])
    got = cards.suggest(line, list(svc.all().values()), set())
    assert [g["expense_id"] for g in got] == [right] and got[0]["strong"]


def test_a_match_is_made_by_a_person_and_each_side_can_be_matched_once(svc):
    svc.import_statement(CAROL, "alice", CSV)
    e = make_expense(svc, ALICE, "Blue Bottle", "4.50")
    line = next(ln["line_id"] for ln in svc.card_lines().values() if "BLUE" in ln["description"])
    with pytest.raises(pol.PolicyError):
        svc.match_card_line(BOB, line, e)  # not the cardholder, not finance
    svc.match_card_line(ALICE, line, e)
    assert svc.card_lines()[line]["expense_id"] == e
    other = next(ln["line_id"] for ln in svc.card_lines().values() if "AMZN" in ln["description"])
    with pytest.raises(ValueError, match="already matched to another"):
        svc.match_card_line(ALICE, other, e)
    with pytest.raises(ValueError, match="already matched; undo"):
        svc.match_card_line(ALICE, line, e)
    svc.unmatch_card_line(ALICE, line)
    assert svc.card_lines()[line]["expense_id"] is None


def test_a_charge_cannot_be_matched_to_someone_elses_expense_or_a_refund_to_anything(svc):
    svc.import_statement(CAROL, "alice", CSV)
    bobs = make_expense(svc, BOB, "Blue Bottle", "4.50")
    line = next(ln["line_id"] for ln in svc.card_lines().values() if "BLUE" in ln["description"])
    with pytest.raises(ValueError, match="of the cardholder"):
        svc.match_card_line(ALICE, line, bobs)
    refund = next(ln["line_id"] for ln in svc.card_lines().values() if "REFUND" in ln["description"])
    mine = make_expense(svc, ALICE, "Acme", "12.00")
    with pytest.raises(ValueError, match="refund"):
        svc.match_card_line(ALICE, refund, mine)


def test_a_voided_expense_cannot_be_matched(svc):
    svc.import_statement(CAROL, "alice", CSV)
    e = make_expense(svc, ALICE, "Blue Bottle", "4.50")
    svc.void(ALICE, e)
    line = next(ln["line_id"] for ln in svc.card_lines().values() if "BLUE" in ln["description"])
    with pytest.raises(ValueError, match="voided"):
        svc.match_card_line(ALICE, line, e)


def test_dismissing_needs_a_reason_and_can_be_undone(svc):
    svc.import_statement(CAROL, "alice", CSV)
    line = next(iter(svc.card_lines()))
    with pytest.raises(ValueError, match="why"):
        svc.dismiss_card_line(ALICE, line, "  ")
    svc.dismiss_card_line(ALICE, line, "personal, repaying")
    assert svc.card_lines()[line]["dismissed"]["note"] == "personal, repaying"
    svc.restore_card_line(ALICE, line)
    assert svc.card_lines()[line]["dismissed"] is None


def test_decisions_are_in_the_audit_trail(svc):
    svc.import_statement(CAROL, "alice", CSV)
    e = make_expense(svc, ALICE, "Blue Bottle", "4.50")
    line = next(ln["line_id"] for ln in svc.card_lines().values() if "BLUE" in ln["description"])
    svc.match_card_line(ALICE, line, e)
    kinds = [(ev["type"], ev["actor"]) for ev in svc.log.read() if ev["type"].startswith("card.")]
    assert kinds == [("card.imported", "carol"), ("card.matched", "alice")]


# ── through the API ──

@pytest.fixture
def api(svc):
    app = create_app(svc, guard=False)
    c = TestClient(app)

    def call(who, roles, method, path, **kw):
        return c.request(method, path, headers={"X-Yoraito-User": who, "X-Yoraito-Roles": roles}, **kw)

    return svc, call


def test_import_and_read_through_the_api(api):
    svc, call = api
    r = call("carol", "finance", "POST", "/api/cards/import", files={"file": ("nov.csv", io.BytesIO(CSV), "text/csv")},
             data={"cardholder": "alice", "card_label": "Visa 4242"})
    assert r.status_code == 200 and r.json()["imported"] == 4
    assert call("alice", "employee", "POST", "/api/cards/import", files={"file": ("n.csv", io.BytesIO(CSV), "text/csv")},
                data={"cardholder": "alice"}).status_code == 409
    bad = call("carol", "finance", "POST", "/api/cards/import", files={"file": ("n.csv", io.BytesIO(b"nope"), "text/csv")}, data={"cardholder": "alice"})
    assert bad.status_code == 422 and "columns" in bad.json()["error"] or "no lines" in bad.json()["error"]
    view = call("alice", "employee", "GET", "/api/cards/lines").json()
    assert view["counts"]["unmatched"] == 3 and view["counts"]["credit"] == 1 and view["counts"]["missing_receipt"] == 3


def test_suggest_match_and_missing_receipts_end_to_end(api):
    svc, call = api
    call("carol", "finance", "POST", "/api/cards/import", files={"file": ("n.csv", io.BytesIO(CSV), "text/csv")}, data={"cardholder": "alice"})
    e = make_expense(svc, ALICE, "Blue Bottle Coffee", "4.50")
    view = call("alice", "employee", "GET", "/api/cards/lines").json()
    line = next(ln for ln in view["lines"] if "BLUE" in ln["description"])
    assert line["state"] == "suggested" and line["suggestions"][0]["expense_id"] == e
    done = call("alice", "employee", "POST", f"/api/cards/lines/{line['line_id']}/match", json={"expense_id": e}).json()
    row = next(ln for ln in done["lines"] if ln["line_id"] == line["line_id"])
    assert row["state"] == "matched" and row["match"]["has_receipt"] is False and row["missing_receipt"] is True
    svc.update(ALICE, e, receipt_sha256="ab" * 32)
    row = next(ln for ln in call("alice", "employee", "GET", "/api/cards/lines").json()["lines"] if ln["line_id"] == line["line_id"])
    assert row["missing_receipt"] is False


def test_signed_in_an_unrelated_employee_sees_nothing_and_cannot_touch_a_line(svc, tmp_path, monkeypatch):
    from yoraito_expenses import users as users_mod
    from yoraito_expenses.users import UserStore

    monkeypatch.setattr(users_mod, "SCRYPT", {"n": 2 ** 4, "r": 8, "p": 1, "dklen": 32})
    store = UserStore(tmp_path / "auth", b"p")
    pw = "correct horse battery staple"
    for name, roles in (("root", ["admin"]), ("alice", []), ("bob", []), ("carol", ["finance"])):
        store.create(name, pw, roles, must_change=False)
    app = create_app(svc, port=8787, users=store)

    def client(who):
        c = TestClient(app, base_url="http://127.0.0.1:8787")
        assert c.post("/api/auth/login", json={"user": who, "password": pw}).status_code == 200
        return c

    carol, alice, bob = client("carol"), client("alice"), client("bob")
    r = carol.post("/api/cards/import", files={"file": ("n.csv", io.BytesIO(CSV), "text/csv")}, data={"cardholder": "alice"})
    assert r.status_code == 200
    assert len(alice.get("/api/cards/lines").json()["lines"]) == 4 and len(carol.get("/api/cards/lines").json()["lines"]) == 4
    assert bob.get("/api/cards/lines").json()["lines"] == []
    line = next(iter(svc.card_lines()))
    assert bob.post(f"/api/cards/lines/{line}/dismiss", json={"note": "x"}).status_code == 404
    assert bob.post("/api/cards/lines/cardline-nope/dismiss", json={"note": "x"}).status_code == 404  # same answer
    assert alice.post("/api/cards/import", files={"file": ("n.csv", io.BytesIO(CSV), "text/csv")}, data={"cardholder": "alice"}).status_code == 409


def test_a_suggestion_never_names_an_expense_the_viewer_cannot_read(svc, tmp_path, monkeypatch):
    """Finance sees a cardholder's submitted expenses but not their private drafts, so a draft is never suggested to them."""
    from yoraito_expenses import users as users_mod
    from yoraito_expenses.users import UserStore

    monkeypatch.setattr(users_mod, "SCRYPT", {"n": 2 ** 4, "r": 8, "p": 1, "dklen": 32})
    store = UserStore(tmp_path / "auth", b"p")
    pw = "correct horse battery staple"
    for name, roles in (("root", ["admin"]), ("alice", []), ("carol", ["finance"])):
        store.create(name, pw, roles, must_change=False)
    app = create_app(svc, port=8787, users=store)

    def client(who):
        c = TestClient(app, base_url="http://127.0.0.1:8787")
        c.post("/api/auth/login", json={"user": who, "password": pw})
        return c

    carol, alice = client("carol"), client("alice")
    carol.post("/api/cards/import", files={"file": ("n.csv", io.BytesIO(CSV), "text/csv")}, data={"cardholder": "alice"})
    draft = make_expense(svc, ALICE, "Blue Bottle Coffee", "4.50")  # still a private draft
    pick = lambda c: next(ln for ln in c.get("/api/cards/lines").json()["lines"] if "BLUE" in ln["description"])  # noqa: E731
    assert [s["expense_id"] for s in pick(alice)["suggestions"]] == [draft]
    assert pick(carol)["suggestions"] == []
    assert carol.post(f"/api/cards/lines/{pick(carol)['line_id']}/match", json={"expense_id": draft}).status_code == 404


def test_a_receipt_can_be_attached_to_a_draft_so_the_missing_receipt_prompt_can_be_cleared(svc, tmp_path, monkeypatch):
    from yoraito_expenses import receipts as receipts_mod

    monkeypatch.setattr(receipts_mod, "receipts_dir", lambda: tmp_path / "r")
    png = b"\x89PNG\r\n\x1a\n" + b"receipt for the coffee"
    app = create_app(svc, guard=False)
    c = TestClient(app)
    h = {"X-Yoraito-User": "alice", "X-Yoraito-Roles": "employee"}
    sha = c.post("/api/receipts", headers=h, files={"file": ("r.png", io.BytesIO(png), "image/png")}).json()["sha256"]
    e = make_expense(svc, ALICE, "Blue Bottle", "4.50")
    got = c.post(f"/api/expenses/{e}/receipt", headers=h, json={"sha256": sha})
    assert got.status_code == 200 and got.json()["receipt_sha256"] == sha
    assert c.post(f"/api/expenses/{e}/receipt", headers=h, json={"sha256": "0" * 64}).status_code == 404  # no such receipt
    bob = {"X-Yoraito-User": "bob", "X-Yoraito-Roles": "manager"}
    assert c.post(f"/api/expenses/{e}/receipt", headers=bob, json={"sha256": sha}).status_code == 409  # not the owner
    svc.submit(ALICE, e)
    assert c.post(f"/api/expenses/{e}/receipt", headers=h, json={"sha256": sha}).status_code == 409  # only drafts are editable
