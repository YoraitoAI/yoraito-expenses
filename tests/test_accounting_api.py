"""The accounting link through the daemon: finance only, read only, and an honest answer when the books cannot be read."""

import uuid
from datetime import date

import httpx
import pytest
from conftest import ALICE, CAROL
from fake_xero import FakeXero
from fastapi.testclient import TestClient
from yoraito_core.connectors.xero.client import XeroClient
from yoraito_core.connectors.xero.connector import XeroConnector
from yoraito_core.ratelimit import RateLimiter
from yoraito_core.storage import SnapshotStore

from yoraito_expenses import accounting_link as al, journals
from yoraito_expenses.daemon import create_app
from yoraito_expenses.service import Actor

TENANT = "00000000-0000-0000-0000-0000000000a1"
FINANCE = {"X-Yoraito-User": "carol", "X-Yoraito-Roles": "finance"}
EMPLOYEE = {"X-Yoraito-User": "alice", "X-Yoraito-Roles": "employee"}


class StaticAuth:
    def access_token(self, auth_id):
        return "test-token"

    def invalidate_access(self, auth_id):
        pass


@pytest.fixture
def world(svc, tmp_path, monkeypatch):
    monkeypatch.setenv("YORAITO_GL_PAYABLE", "2100")
    fake = FakeXero()
    client = XeroClient(TENANT, "login-1", StaticAuth(), httpx.Client(transport=fake.transport()),
                        limiter=RateLimiter(per_minute=100000, per_second=100000), sleep=lambda s: None)
    link = al.AccountingLink(XeroConnector(client), SnapshotStore(tmp_path / "snap"))
    svc.set_category(CAROL, "meals", "Meals", gl_account_code="6400")
    svc.set_category(CAROL, "fuel", "Fuel", gl_account_code="6530")
    return svc, fake, TestClient(create_app(svc, guard=False, accounting=link)), TestClient(create_app(svc, guard=False))


def approved(svc, amount, vendor, category):
    e = svc.create(ALICE, amount, "USD", vendor, date(2026, 11, 10), category_id=category, receipt_sha256=uuid.uuid4().hex * 2)["id"]
    svc.submit(ALICE, e)
    while svc.get(e)["status"] == "submitted":
        step = svc.get(e)["levels"][len(svc.get(e)["approvals"])]
        svc.approve(Actor.of({"manager": "bob", "finance": "carol", "cfo": "dan"}[step], step), e)
    return e


def made_journal(svc):
    approved(svc, "52.45", "L'Oro Di Napoli", "meals")
    approved(svc, "47.26", "Loves", "fuel")
    return svc.create_journal(CAROL, "xero", "2100")["journal_id"]


def test_without_a_connected_system_the_screens_are_told_so_and_checks_are_refused(world):
    svc, _, linked, bare = world
    assert bare.get("/api/accounting/link", headers=FINANCE).json() == {"connected": False}
    jid = made_journal(svc)
    assert bare.post("/api/accounting/link/sync", headers=FINANCE).status_code == 404
    assert bare.post(f"/api/journals/{jid}/check", headers=FINANCE).status_code == 404
    assert linked.get("/api/accounting/link", headers=FINANCE).json()["connected"] is True


def test_finance_sees_the_chart_and_the_organisation(world):
    _, _, linked, _ = world
    body = linked.get("/api/accounting/link", headers=FINANCE).json()
    assert body["provider"] == "xero" and body["organisation"] == "Acme Corp (stand-in)" and body["accounts"] == 10
    assert {"code": "6400", "name": "Meals and Entertainment", "type": "EXPENSE", "is_expense": True} in body["chart"]
    assert all(a["code"] != "820" for a in body["chart"])  # archived


def test_nobody_but_finance_can_look_at_the_books_through_it(world):
    svc, _, linked, _ = world
    jid = made_journal(svc)
    for call in (lambda: linked.get("/api/accounting/link", headers=EMPLOYEE), lambda: linked.post("/api/accounting/link/sync", headers=EMPLOYEE),
                 lambda: linked.post(f"/api/journals/{jid}/check", headers=EMPLOYEE)):
        assert call().status_code == 409


def test_a_journal_is_not_found_until_imported_and_booked_after(world):
    svc, fake, linked, _ = world
    jid = made_journal(svc)
    before = linked.post(f"/api/journals/{jid}/check", headers=FINANCE).json()
    assert (before["booked"], before["missing"]) == (0, 2)
    fake.import_manual_journal_csv(journals.render(svc.journals()[jid], "xero"))
    after = linked.post(f"/api/journals/{jid}/check", headers=FINANCE).json()
    assert (after["booked"], after["different"], after["missing"]) == (2, 0, 0)


def test_checking_an_unknown_journal_is_not_found(world):
    _, _, linked, _ = world
    assert linked.post("/api/journals/journal-nope/check", headers=FINANCE).status_code == 404


def test_when_the_books_cannot_be_read_it_says_so_and_never_says_not_booked(world):
    svc, fake, linked, _ = world
    jid = made_journal(svc)
    fake.import_manual_journal_csv(journals.render(svc.journals()[jid], "xero"))
    fake.token_ok = False
    for r in (linked.post(f"/api/journals/{jid}/check", headers=FINANCE), linked.post("/api/accounting/link/sync", headers=FINANCE)):
        assert r.status_code == 502 and "xero" in r.json()["detail"] and "test-token" not in r.text and "booked" not in r.json()["detail"].lower()


def test_through_the_daemon_the_link_only_ever_reads(world):
    svc, fake, linked, _ = world
    jid = made_journal(svc)
    linked.get("/api/accounting/link", headers=FINANCE)
    linked.post("/api/accounting/link/sync", headers=FINANCE)
    linked.post(f"/api/journals/{jid}/check", headers=FINANCE)
    assert fake.calls and all(c.startswith("GET ") for c in fake.calls)


# ── configuration ───────────────────────────────────────────────────────────────────────────────────────────────

def test_nothing_is_connected_unless_asked_for(tmp_path):
    assert al.from_env({}, tmp_path) is None and al.from_env({"YORAITO_ACCOUNTING": ""}, tmp_path) is None


@pytest.mark.parametrize("env", [{"YORAITO_ACCOUNTING": "freshbooks"}, {"YORAITO_ACCOUNTING": "xero"},
                                 {"YORAITO_ACCOUNTING": "xero", "YORAITO_XERO_TENANT_ID": "t"}])
def test_a_bad_or_incomplete_setting_stops_startup_with_a_message(tmp_path, env):
    with pytest.raises(SystemExit):
        al.from_env(env, tmp_path)


def test_a_complete_setting_builds_the_link_with_core_s_login_handling(tmp_path):
    seen = {}

    def factory(env, http):
        seen["env"] = env
        return StaticAuth()

    link = al.from_env({"YORAITO_ACCOUNTING": "xero", "YORAITO_XERO_TENANT_ID": TENANT, "YORAITO_XERO_AUTH_ID": "login-1"}, tmp_path,
                       auth_factory=factory)
    assert link.provider == "xero" and link.connector.account_id == TENANT and "env" in seen
    with pytest.raises(SystemExit, match="CLIENT_ID"):
        al.default_auth({}, None)
