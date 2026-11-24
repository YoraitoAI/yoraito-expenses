"""Teams: who reports to whom decides which manager sees an expense and takes its manager step."""

import io
import uuid
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from yoraito_expenses import policy as pol
from yoraito_expenses import receipts, users, visibility
from yoraito_expenses.daemon import create_app
from yoraito_expenses.service import Actor
from yoraito_expenses.users import AuthError, UserStore

PW = "correct horse battery staple"
PNG = b"\x89PNG\r\n\x1a\n" + b"ann receipt"


@pytest.fixture(autouse=True)
def cheap_scrypt(monkeypatch):
    monkeypatch.setattr(users, "SCRYPT", {"n": 2 ** 4, "r": 8, "p": 1, "dklen": 32})


@pytest.fixture
def store(tmp_path):
    events = []
    s = UserStore(tmp_path / "auth", b"p", audit=lambda *a: events.append(a))
    s.events = events
    for name, roles in (("root", ["admin"]), ("ann", []), ("bea", []), ("nomgr", []), ("mgr1", ["manager"]), ("mgr2", ["manager"]),
                        ("boss", ["manager"]), ("fin", ["finance"]), ("dee", [])):
        s.create(name, PW, roles, must_change=False)
    s.set_manager("ann", "mgr1")
    s.set_manager("mgr1", "boss")
    s.set_manager("bea", "mgr2")
    return s


# ── the account store ──

def test_the_chain_goes_up_nearest_first_and_is_empty_for_someone_with_no_manager(store):
    assert store.chain_of("ann") == ["mgr1", "boss"] and store.chain_of("bea") == ["mgr2"]
    assert store.chain_of("nomgr") == [] and store.chain_of("boss") == [] and store.chain_of("nobody-at-all") == []
    assert store.get("ann").manager == "mgr1" and store.get("ann").public()["manager"] == "mgr1"


@pytest.mark.parametrize("who,boss,word", [("ann", "ann", "own manager"), ("boss", "mgr1", "through the chain"), ("boss", "boss", "own manager"),
                                           ("ann", "bea", "cannot approve"), ("ann", "ghost", "not an enabled"), ("ghost", "mgr1", "No account")])
def test_a_manager_must_be_real_able_to_approve_and_never_loop_back(store, who, boss, word):
    with pytest.raises(AuthError, match=word):
        store.set_manager(who, boss)


def test_a_disabled_manager_is_passed_over_and_cannot_be_chosen(store):
    store.set_disabled("mgr1", True)
    assert store.chain_of("ann") == ["boss"]                       # their own manager still counts
    with pytest.raises(AuthError, match="not an enabled"):
        store.set_manager("nomgr", "mgr1")


def test_a_manager_who_lost_the_role_is_passed_over_but_the_link_stays_for_when_they_get_it_back(store):
    store.set_roles("mgr1", [])
    assert store.chain_of("ann") == ["boss"]
    store.set_roles("mgr1", ["manager"])
    assert store.chain_of("ann") == ["mgr1", "boss"]


def test_a_loop_in_the_file_cannot_hang_the_chain(store):
    store._mutate_users(lambda d: d["users"]["boss"].update(manager="ann"))        # a hand-edited file
    assert store.chain_of("ann") == ["mgr1", "boss"]


def test_clearing_and_the_audit_trail(store):
    store.set_manager("ann", None, by="root")
    assert store.chain_of("ann") == [] and store.get("ann").manager is None
    changes = [(e[0], e[1], e[2], e[3]) for e in store.events if e[0] == "user.manager_set"]
    assert changes[-1] == ("user.manager_set", "ann", "root", {"from": "mgr1", "to": None})


# ── what a reader may see ──

def exp(owner, status="submitted"):
    return {"owner": owner, "status": status}


def test_a_manager_sees_their_team_down_the_chain_and_not_other_teams(store):
    team = lambda who: visibility.Team(store.chain_of, {who})                       # noqa: E731
    can = lambda who, roles, e: visibility.can_see(who, roles, e, team(who))        # noqa: E731
    assert can("mgr1", ["manager"], exp("ann")) and can("boss", ["manager"], exp("ann"))   # direct, and a skip level
    assert not can("mgr2", ["manager"], exp("ann")) and not can("mgr1", ["manager"], exp("bea"))
    assert can("mgr2", ["manager"], exp("nomgr")) and can("mgr1", ["manager"], exp("nomgr"))   # nobody assigned: as before
    assert not can("mgr1", ["manager"], exp("ann", "draft"))                        # a draft is still private
    assert can("fin", ["finance"], exp("ann")) and can("root", ["admin"], exp("ann")) and can("ann", [], exp("ann", "draft"))
    assert not can("dee", [], exp("ann"))                                           # an employee with no authority sees nothing of it


def test_a_delegate_sees_what_the_manager_they_stand_in_for_sees():
    chain = {"ann": ["mgr1"]}.get
    team = visibility.Team(lambda o: chain(o, []), {"dee", "mgr1"})                  # dee holds mgr1's manager role right now
    assert visibility.can_see("dee", ["employee", "manager"], exp("ann"), team)
    assert not visibility.can_see("dee", ["employee", "manager"], exp("ann"), visibility.Team(lambda o: chain(o, []), {"dee"}))


def test_with_no_team_given_a_manager_sees_everyone_as_before():
    assert visibility.can_see("mgr2", ["manager"], exp("ann"))                      # headers mode, and every older caller


# ── who may take the manager step ──

@pytest.fixture
def books(svc, store):
    svc.chain_of = store.chain_of
    return svc


def submitted(svc, owner="ann", amount="40"):
    who = Actor.of(owner)
    e = svc.create(who, amount, "USD", "Cafe", date.today(), receipt_sha256=uuid.uuid4().hex * 2)["id"]
    svc.submit(who, e)
    assert svc.get(e)["levels"][0] == "manager"
    return e


def mgr(name):
    return Actor.of(name, "manager")


def test_only_the_owners_managers_or_an_admin_take_the_manager_step(books):
    e = submitted(books)
    with pytest.raises(pol.PolicyError, match="reports to mgr1"):
        books.approve(mgr("mgr2"), e)
    with pytest.raises(pol.PolicyError, match="reports to mgr1"):
        books.reject(mgr("mgr2"), e, "no")
    assert books.get(e)["approvals"] == []
    books.approve(mgr("boss"), e)                                                     # a skip-level manager may
    assert books.get(e)["approvals"][0]["approver"] == "boss"
    e2 = submitted(books)
    books.approve(Actor.of("root", "admin"), e2)                                      # and an admin always may
    e3 = submitted(books)
    books.approve(mgr("mgr1"), e3)
    assert [a["approver"] for a in books.get(e3)["approvals"]] == ["mgr1"]


def test_someone_with_no_manager_is_handled_as_before(books):
    e = submitted(books, owner="nomgr")
    books.approve(mgr("mgr2"), e)
    assert books.get(e)["approvals"][0]["approver"] == "mgr2"


def test_the_finance_step_is_not_about_teams(books):
    e = submitted(books, amount="4000")
    levels = books.get(e)["levels"]
    assert "finance" in levels
    books.approve(mgr("mgr1"), e)
    books.approve(Actor.of("fin", "finance"), e)
    assert books.get(e)["status"] in ("approved", "submitted")
    assert [a["approver"] for a in books.get(e)["approvals"]][:2] == ["mgr1", "fin"]


def test_a_delegate_may_take_the_step_only_for_a_delegator_in_the_chain(books):
    e = submitted(books)
    start, end = date.today(), date.today() + timedelta(days=3)
    books.delegate(mgr("mgr2"), "dee", "manager", start, end)
    with pytest.raises(pol.PolicyError, match="reports to mgr1"):
        books.approve(Actor.of("dee"), e)                                              # mgr2's authority does not reach ann
    books.delegate(mgr("boss"), "dee", "manager", start, end)
    books.approve(Actor.of("dee"), e)
    approval = books.get(e)["approvals"][0]
    assert approval["approver"] == "dee" and approval["on_behalf_of"] == "boss"


def test_nobody_approves_their_own_expense_even_when_it_is_their_teams(books):
    e = submitted(books, owner="mgr1")                                                # mgr1's own expense; their manager is boss
    with pytest.raises(pol.PolicyError, match="own expense"):
        books.approve(mgr("mgr1"), e)
    with pytest.raises(pol.PolicyError, match="reports to boss"):
        books.approve(mgr("mgr2"), e)
    books.approve(mgr("boss"), e)


# ── through the API, signed in ──

@pytest.fixture
def world(svc, store, tmp_path, monkeypatch):
    monkeypatch.setattr(receipts, "receipts_dir", lambda: tmp_path / "r")
    monkeypatch.setattr("yoraito_expenses.paths.previews_dir", lambda: tmp_path / "pv")
    app = create_app(svc, port=8787, users=store)
    clients = {}

    def client(who):
        if who not in clients:
            c = TestClient(app, base_url="http://127.0.0.1:8787")
            assert c.post("/api/auth/login", json={"user": who, "password": PW}).status_code == 200
            clients[who] = c
        return clients[who]

    return svc, store, client


def post(c, vendor, amount="40.00"):
    r = c.post("/api/expenses", json={"amount": amount, "currency": "USD", "vendor": vendor, "date": date.today().isoformat()})
    assert r.status_code == 200, r.text
    c.post(f"/api/expenses/{r.json()['id']}/submit")
    return r.json()["id"]


def vendors(c):
    return sorted(e["vendor"] for e in c.get("/api/expenses").json())


def test_each_manager_lists_only_their_teams_expenses(world):
    _, _, client = world
    post(client("ann"), "Ann's lunch")
    post(client("bea"), "Bea's taxi")
    post(client("nomgr"), "Nomgr's hotel")
    assert vendors(client("mgr1")) == ["Ann's lunch", "Nomgr's hotel"]       # their report, and someone with no manager
    assert vendors(client("mgr2")) == ["Bea's taxi", "Nomgr's hotel"]
    assert vendors(client("boss")) == ["Ann's lunch", "Nomgr's hotel"]       # ann is under boss through mgr1
    assert vendors(client("fin")) == ["Ann's lunch", "Bea's taxi", "Nomgr's hotel"]
    assert vendors(client("ann")) == ["Ann's lunch"]


def test_another_teams_expense_is_a_404_and_cannot_be_approved(world):
    _, _, client = world
    e = post(client("ann"), "Ann's lunch")
    assert client("mgr2").get(f"/api/expenses/{e}").status_code == 404
    assert client("mgr2").post(f"/api/expenses/{e}/approve").status_code in (404, 409)
    assert client("mgr1").get(f"/api/expenses/{e}").status_code == 200
    assert client("mgr1").post(f"/api/expenses/{e}/approve").status_code == 200


def test_totals_and_exports_leave_out_what_the_reader_cannot_see(world):
    _, _, client = world
    post(client("ann"), "AnnVendor", "40.00")
    post(client("bea"), "BeaVendor", "900.00")
    csv = client("mgr1").get("/api/exports/expenses.csv").text
    assert "AnnVendor" in csv and "BeaVendor" not in csv
    # the spend report adds up only what the reader may see: approve both, then compare what each manager's total is
    for owner, boss in (("ann", "mgr1"), ("bea", "mgr2")):
        for e in client(owner).get("/api/expenses").json():
            client(boss).post(f"/api/expenses/{e['id']}/approve")
    spend = lambda who: client(who).get("/api/reports/summary", params={"group_by": "status", "statuses": "submitted,approved"}).json()  # noqa: E731
    assert float(spend("mgr1")["total"]) < 900 and float(spend("fin")["total"]) >= 940


def test_a_receipt_is_readable_by_the_owners_manager_and_not_another_teams(world):
    _, _, client = world
    up = client("ann").post("/api/receipts", files={"file": ("r.png", io.BytesIO(PNG), "image/png")}).json()["sha256"]
    r = client("ann").post("/api/expenses", json={"amount": "40.00", "currency": "USD", "vendor": "x", "date": date.today().isoformat(), "receipt_sha256": up})
    client("ann").post(f"/api/expenses/{r.json()['id']}/submit")
    assert client("mgr1").get(f"/api/receipts/{up}/file").status_code == 200
    assert client("mgr2").get(f"/api/receipts/{up}/file").status_code == 404


def test_a_delegate_sees_the_delegating_managers_team(world):
    svc, _, client = world
    post(client("ann"), "Ann's lunch")
    assert vendors(client("dee")) == []
    svc.delegate(mgr("boss"), "dee", "manager", date.today(), date.today() + timedelta(days=2))
    assert vendors(client("dee")) == ["Ann's lunch"]


def test_only_an_admin_sets_a_manager_and_mistakes_are_explained(world):
    _, store, client = world
    assert client("ann").post("/api/users/bea/manager", json={"manager": "mgr1"}).status_code == 409
    root = client("root")
    assert root.post("/api/users/nomgr/manager", json={"manager": "mgr2"}).json()["user"]["manager"] == "mgr2"
    assert store.chain_of("nomgr") == ["mgr2"]
    assert root.post("/api/users/nomgr/manager", json={"manager": "nomgr"}).status_code == 422
    assert root.post("/api/users/nomgr/manager", json={"manager": "ann"}).status_code == 422       # ann cannot approve
    assert root.post("/api/users/ghost/manager", json={"manager": "mgr1"}).status_code == 404
    assert root.post("/api/users/nomgr/manager", json={"manager": None}).json()["user"]["manager"] is None
    listed = {u["user_id"]: u["manager"] for u in root.get("/api/users").json()["users"]}
    assert listed["ann"] == "mgr1" and listed["nomgr"] is None
