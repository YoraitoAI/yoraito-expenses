import io
import json
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from yoraito_expenses import receipts, users, visibility
from yoraito_expenses.daemon import create_app
from yoraito_expenses.users import UserStore

PW = "correct horse battery staple"
PNG_A = b"\x89PNG\r\n\x1a\n" + b"alice receipt"
PNG_E = b"\x89PNG\r\n\x1a\n" + b"erin receipt"
TODAY = datetime.now(timezone.utc).date()


@pytest.fixture(autouse=True)
def cheap_scrypt(monkeypatch):
    monkeypatch.setattr(users, "SCRYPT", {"n": 2 ** 4, "r": 8, "p": 1, "dklen": 32})


class FakeScans:
    """The OCR service, without the OCR: uploads are 'done' and have no result."""

    def submit(self, stored):
        return "done"

    def status(self, sha):
        return {"status": "processing"}

    def result(self, sha):
        return None


@pytest.fixture
def world(svc, tmp_path, monkeypatch):
    monkeypatch.setattr(receipts, "receipts_dir", lambda: tmp_path / "r")
    monkeypatch.setattr("yoraito_expenses.paths.previews_dir", lambda: tmp_path / "pv")
    store = UserStore(tmp_path / "auth", b"p", audit=lambda kind, subject, actor, payload: svc.log.append(kind, f"user:{subject}", actor, payload))
    for name, roles in (("root", ["admin"]), ("alice", []), ("erin", []), ("bob", ["manager"]), ("carol", ["finance"]), ("dan", ["cfo"]), ("fred", [])):
        store.create(name, PW, roles, must_change=False)
    app = create_app(svc, port=8787, users=store, scans=FakeScans())
    clients = {}

    def client(who):
        if who not in clients:
            c = TestClient(app, base_url="http://127.0.0.1:8787")
            assert c.post("/api/auth/login", json={"user": who, "password": PW}).status_code == 200
            clients[who] = c
        return clients[who]

    return svc, store, client


def post_expense(c, vendor, amount="40.00", **extra):
    r = c.post("/api/expenses", json={"amount": amount, "currency": "USD", "vendor": vendor, "date": "2026-11-10", **extra})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def upload(c, data):
    r = c.post("/api/receipts", files={"file": ("r.png", io.BytesIO(data), "image/png")})
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture
def seeded(world):
    svc, store, client = world
    alice, erin, bob = client("alice"), client("erin"), client("bob")
    shot = upload(alice, PNG_A)["sha256"]
    ids = {
        "alice_draft": post_expense(alice, "Alice private clinic"),
        "alice_sub": post_expense(alice, "Alice taxi", "55.00", receipt_sha256=shot),
        "erin_sub": post_expense(erin, "Erin hotel", "90.00"),
        "bob_draft": post_expense(bob, "Bob draft"),
    }
    alice.post(f"/api/expenses/{ids['alice_sub']}/submit")
    erin.post(f"/api/expenses/{ids['erin_sub']}/submit")
    return svc, store, client, ids, shot


def vendors(rows):
    return sorted(r["vendor"] for r in rows)


# ── the rules, as pure functions ────────────────────────────────────────────────────────────────────────────────

def exp(owner="alice", status="submitted", sha=None):
    return {"owner": owner, "status": status, "receipt_sha256": sha}


def test_you_always_see_your_own_including_drafts():
    for status in ("draft", "submitted", "approved", "rejected", "paid", "void"):
        assert visibility.can_see("alice", {"employee"}, exp("alice", status))


def test_nobody_else_sees_a_draft_whatever_their_role():
    for roles in ({"employee"}, {"manager"}, {"finance"}, {"cfo"}, {"admin"}, {"manager", "finance", "cfo", "admin"}):
        assert not visibility.can_see("zed", roles, exp("alice", "draft"))


def test_others_submitted_expenses_need_a_role_that_handles_them():
    assert not visibility.can_see("zed", {"employee"}, exp("alice", "submitted"))
    for role in ("manager", "finance", "cfo", "admin"):
        for status in ("submitted", "approved", "rejected", "scheduled", "paid", "void"):
            assert visibility.can_see("zed", {"employee", role}, exp("alice", status)), (role, status)


def test_visible_filters_a_list_and_sees_budgets_and_payments_follow_roles():
    rows = [exp("a", "draft"), exp("a", "submitted"), exp("z", "draft")]
    assert len(visibility.visible("z", {"employee"}, rows)) == 1 and len(visibility.visible("z", {"manager"}, rows)) == 2
    assert [visibility.sees_budgets({r}) for r in ("employee", "manager", "finance", "cfo", "admin")] == [False, True, True, True, True]
    assert [visibility.sees_payments({r}) for r in ("employee", "manager", "finance", "cfo", "admin")] == [False, False, True, True, True]


def test_a_receipt_is_for_its_uploader_and_for_anyone_who_may_read_an_expense_using_it():
    mine, theirs = exp("alice", "submitted", "sha1"), exp("alice", "draft", "sha2")
    assert visibility.can_see_receipt("alice", {"employee"}, "sha1", [], [mine])
    assert visibility.can_see_receipt("erin", {"employee"}, "shaX", ["erin"], [])  # uploaded, not yet on an expense
    assert not visibility.can_see_receipt("erin", {"employee"}, "sha1", [], [mine])
    assert visibility.can_see_receipt("bob", {"manager"}, "sha1", [], [mine])
    assert not visibility.can_see_receipt("bob", {"manager"}, "sha2", [], [theirs])  # a draft's receipt stays private too


# ── the expense list, the detail, the totals ────────────────────────────────────────────────────────────────────

def test_an_employee_sees_only_their_own_expenses(seeded):
    _, _, client, _, _ = seeded
    assert vendors(client("erin").get("/api/expenses").json()) == ["Erin hotel"]
    assert vendors(client("alice").get("/api/expenses").json()) == ["Alice private clinic", "Alice taxi"]


def test_managers_finance_cfo_and_admin_see_submitted_expenses_but_never_others_drafts(seeded):
    _, _, client, _, _ = seeded
    for who in ("bob", "carol", "dan", "root"):
        got = vendors(client(who).get("/api/expenses").json())
        assert "Alice taxi" in got and "Erin hotel" in got, who
        assert "Alice private clinic" not in got, who  # a draft is private to its owner, even from the CFO
    assert "Bob draft" in vendors(client("bob").get("/api/expenses").json())  # their own draft they do see
    assert "Bob draft" not in vendors(client("carol").get("/api/expenses").json())


def test_the_detail_of_an_expense_you_may_not_read_looks_exactly_like_one_that_does_not_exist(seeded):
    _, _, client, ids, _ = seeded
    erin = client("erin")
    hidden = erin.get(f"/api/expenses/{ids['alice_sub']}")
    missing = erin.get("/api/expenses/00000000-0000-0000-0000-000000000000")
    assert hidden.status_code == missing.status_code == 404
    assert set(hidden.json()) == set(missing.json())  # nothing tells her whether it exists
    assert client("bob").get(f"/api/expenses/{ids['alice_sub']}").status_code == 200
    assert client("bob").get(f"/api/expenses/{ids['alice_draft']}").status_code == 404
    assert client("alice").get(f"/api/expenses/{ids['alice_draft']}").status_code == 200


def test_the_status_filter_cannot_be_used_to_peek(seeded):
    _, _, client, _, _ = seeded
    assert client("erin").get("/api/expenses?status=submitted").json()[0]["vendor"] == "Erin hotel"
    assert client("erin").get("/api/expenses?status=draft").json() == []


def test_the_headline_numbers_count_only_what_you_may_see(seeded):
    _, _, client, _, _ = seeded
    employee = client("erin").get("/api/summary").json()
    manager = client("bob").get("/api/summary").json()
    assert employee["awaiting_approval"]["count"] == 1 and manager["awaiting_approval"]["count"] == 2
    assert client("erin").get("/api/summary").json()["budget"] is None


def test_the_spend_report_and_every_export_are_computed_from_what_you_may_see(seeded):
    _, _, client, _, _ = seeded
    for who, expected in (("erin", {"Erin hotel"}), ("bob", {"Alice taxi", "Erin hotel", "Bob draft"})):
        report = client(who).get("/api/reports/summary?group_by=vendor&statuses=draft,submitted").json()
        assert {r["key"] for r in report["rows"]} == expected, who
        csv = client(who).get("/api/exports/expenses.csv").content.decode("utf-8-sig")
        assert all(v in csv for v in expected) and "Alice private clinic" not in csv, who
    assert "Alice taxi" not in client("erin").get("/api/exports/expenses.csv").content.decode("utf-8-sig")
    assert float(client("erin").get("/api/reports/summary?statuses=submitted").json()["total"]) == 90.0  # a total cannot leak a hidden row


def test_the_excel_export_is_scoped_too(seeded):
    pytest.importorskip("openpyxl")
    import openpyxl

    _, _, client, _, _ = seeded
    book = openpyxl.load_workbook(io.BytesIO(client("erin").get("/api/exports/expenses.xlsx").content))
    sheet = [r for r in book["Expenses"].iter_rows(values_only=True)]
    assert len(sheet) == 2 and "Erin hotel" in sheet[1] and not any("Alice" in str(c) for r in sheet for c in r)


def test_the_evidence_pack_holds_what_finance_may_see_and_no_one_elses_drafts(seeded):
    import zipfile

    _, _, client, _, _ = seeded
    assert client("erin").get("/api/exports/evidence.zip").status_code == 409
    data = client("carol").get("/api/exports/evidence.zip").content
    csv = zipfile.ZipFile(io.BytesIO(data)).read("expenses.csv").decode("utf-8")
    assert "Alice taxi" in csv and "Erin hotel" in csv and "Alice private clinic" not in csv and "Bob draft" not in csv


# ── money in aggregate ──────────────────────────────────────────────────────────────────────────────────────────

def test_budgets_are_for_managers_and_above(seeded):
    _, _, client, _, _ = seeded
    assert client("carol").post("/api/budgets", json={"period": "2026-11", "amount": "1000"}).status_code == 200
    assert client("erin").get("/api/budgets").json() == []
    assert len(client("bob").get("/api/budgets").json()) == 1 and len(client("carol").get("/api/budgets").json()) == 1


def test_payment_batches_are_for_finance_cfo_and_admin(seeded):
    svc, _, client, ids, _ = seeded
    assert client("bob").post(f"/api/expenses/{ids['alice_sub']}/approve").status_code == 200
    batch = client("carol").post("/api/batches", json={"expense_ids": [ids["alice_sub"]], "method": "ach", "scheduled_date": str(TODAY)}).json()["batch_id"]
    assert len(client("carol").get("/api/batches").json()) == 1 and client("dan").get("/api/batches").status_code == 200
    for who in ("alice", "erin", "bob"):
        assert client(who).get("/api/batches").json() == [], who
        assert client(who).get(f"/api/batches/{batch}").status_code == 404, who
    assert client("carol").get(f"/api/batches/{batch}").status_code == 200


def test_writing_analytics_snapshots_is_a_finance_job(seeded):
    _, _, client, _, _ = seeded
    assert client("erin").post("/api/snapshots/sync").status_code == 409
    assert client("carol").post("/api/snapshots/sync").status_code == 200


# ── delegations and proposals ───────────────────────────────────────────────────────────────────────────────────

def test_you_see_the_delegations_you_gave_or_received_and_finance_sees_all(seeded):
    _, _, client, _, _ = seeded
    start, end = str(TODAY), str(TODAY + timedelta(days=3))
    assert client("bob").post("/api/delegations", json={"delegate": "fred", "role": "manager", "start": start, "end": end}).status_code == 200
    assert len(client("bob").get("/api/delegations").json()) == 1 and len(client("fred").get("/api/delegations").json()) == 1
    assert client("erin").get("/api/delegations").json() == []
    assert len(client("carol").get("/api/delegations").json()) == 1 and len(client("root").get("/api/delegations").json()) == 1


def test_a_delegate_sees_what_the_delegated_role_sees_while_it_lasts(seeded):
    _, _, client, ids, _ = seeded
    fred = client("fred")
    assert vendors(fred.get("/api/expenses").json()) == []
    assert fred.get(f"/api/expenses/{ids['alice_sub']}").status_code == 404
    start, end = str(TODAY), str(TODAY + timedelta(days=3))
    delegation = client("bob").post("/api/delegations", json={"delegate": "fred", "role": "manager", "start": start, "end": end}).json()
    assert vendors(fred.get("/api/expenses").json()) == ["Alice taxi", "Erin hotel"]
    assert fred.get(f"/api/expenses/{ids['alice_sub']}").status_code == 200
    assert fred.get(f"/api/expenses/{ids['alice_draft']}").status_code == 404  # still no one's drafts
    client("bob").post(f"/api/delegations/{delegation['delegation_id']}/revoke")
    assert vendors(fred.get("/api/expenses").json()) == []


def test_proposals_are_yours_and_admins_see_all(seeded):
    svc, _, client, _, _ = seeded
    svc.propose("claude", "alice", "create_expense", {"amount": "5", "currency": "USD", "vendor": "A", "date": "2026-11-10"})
    svc.propose("claude", "erin", "create_expense", {"amount": "6", "currency": "USD", "vendor": "E", "date": "2026-11-10"})
    assert [p["on_behalf_of"] for p in client("alice").get("/api/proposals").json()] == ["alice"]
    assert [p["on_behalf_of"] for p in client("erin").get("/api/proposals").json()] == ["erin"]
    assert client("bob").get("/api/proposals").json() == []
    assert len(client("root").get("/api/proposals").json()) == 2


# ── receipts ────────────────────────────────────────────────────────────────────────────────────────────────────

def read_all(c, sha):
    return [c.get(f"/api/receipts/{sha}/{what}").status_code for what in ("scan", "file", "preview")]


def test_a_receipt_on_a_submitted_expense_is_readable_by_those_who_may_read_the_expense(seeded):
    _, _, client, _, shot = seeded
    assert read_all(client("alice"), shot) == [200, 200, 200]  # the owner
    assert read_all(client("bob"), shot) == [200, 200, 200]  # a manager, because the expense is submitted
    assert read_all(client("carol"), shot) == [200, 200, 200]
    assert read_all(client("erin"), shot) == [404, 404, 404]  # an unrelated employee


def test_an_uploaded_receipt_is_private_to_the_uploader_until_it_is_on_a_submitted_expense(seeded):
    _, _, client, _, _ = seeded
    sha = upload(client("erin"), PNG_E)["sha256"]
    assert read_all(client("erin"), sha) == [200, 200, 200]  # she can read what she just uploaded...
    for who in ("alice", "bob", "carol", "root"):
        assert read_all(client(who), sha) == [404, 404, 404], who  # ...and no one else can, not even finance
    eid = post_expense(client("erin"), "Erin lunch", receipt_sha256=sha)
    assert read_all(client("bob"), sha) == [404, 404, 404]  # still a draft
    client("erin").post(f"/api/expenses/{eid}/submit")
    assert read_all(client("bob"), sha) == [200, 200, 200]  # submitted: now it is the manager's to read
    assert read_all(client("alice"), sha) == [404, 404, 404]


def test_a_receipt_that_does_not_exist_and_one_you_may_not_read_look_alike(seeded):
    _, _, client, _, shot = seeded
    hidden = client("erin").get(f"/api/receipts/{shot}/file")
    missing = client("erin").get("/api/receipts/" + "ab" * 32 + "/file")
    assert hidden.status_code == missing.status_code == 404 and set(hidden.json()) == set(missing.json())


def test_uploads_are_recorded_once_per_person_and_never_disturb_expenses(seeded):
    svc, _, client, _, _ = seeded
    erin = client("erin")
    upload(erin, PNG_E)
    upload(erin, PNG_E)
    sha = receipts.store(PNG_E).sha256
    assert [e["actor"] for e in svc.log.read(sha) if e["type"] == "receipt.uploaded"] == ["erin"]
    assert len(svc.all()) == 4 and svc.log.verify() == (True, None)


def test_a_duplicate_receipt_is_still_caught_without_revealing_whose_expense_it_is(seeded):
    _, _, client, _, shot = seeded
    again = upload(client("erin"), PNG_A)  # erin uploads the very same file alice claimed
    assert again["duplicates"] == [] and again["hidden_duplicates"] == 1  # she is told it is a duplicate, not whose
    owner = upload(client("alice"), PNG_A)
    assert len(owner["duplicates"]) == 1 and owner["hidden_duplicates"] == 0  # alice sees her own
    manager = upload(client("bob"), PNG_A)
    assert len(manager["duplicates"]) == 1 and manager["hidden_duplicates"] == 0


# ── it is live, and headers mode is untouched ───────────────────────────────────────────────────────────────────

def test_a_role_change_changes_what_is_visible_on_the_very_next_request(seeded):
    _, store, client, _, _ = seeded
    bob = client("bob")
    assert "Alice taxi" in vendors(bob.get("/api/expenses").json())
    store.set_roles("bob", [])
    assert "Alice taxi" not in vendors(bob.get("/api/expenses").json())
    assert bob.get("/api/budgets").json() == []


def test_in_the_single_machine_headers_mode_everything_is_still_visible(svc):
    c = TestClient(create_app(svc, guard=False))
    svc.create(__import__("conftest").ALICE, "5", "USD", "Alice draft", date(2026, 11, 10))
    assert vendors(c.get("/api/expenses", headers={"X-Yoraito-User": "erin"}).json()) == ["Alice draft"]
    assert c.get("/api/budgets").status_code == 200 and c.get("/api/batches").status_code == 200
    assert c.get("/api/exports/expenses.csv").status_code == 200


def test_an_unsigned_request_sees_nothing_even_with_the_guard_out_of_the_way(svc, tmp_path):
    store = UserStore(tmp_path / "auth", b"p")
    store.create("root", PW, ["admin"])
    bare = TestClient(create_app(svc, port=8787, guard=False, users=store), base_url="http://127.0.0.1:8787")
    for path in ("/api/expenses", "/api/summary", "/api/reports/summary", "/api/exports/expenses.csv", "/api/budgets", "/api/batches",
                 "/api/delegations", "/api/proposals"):
        assert bare.get(path).status_code == 401, path
    assert bare.post("/api/snapshots/sync").status_code == 401


def test_a_stored_receipt_can_be_described_only_to_those_who_may_read_it(world):
    svc, store, client = world
    sha = upload(client("alice"), PNG_A)["sha256"]
    mine = client("alice").get(f"/api/receipts/{sha}")
    assert mine.status_code == 200 and mine.json()["media_type"] == "image/png" and mine.json()["sha256"] == sha
    assert client("erin").get(f"/api/receipts/{sha}").status_code == 404
    assert client("erin").get("/api/receipts/" + "0" * 64).status_code == 404  # same answer as a receipt that does not exist
