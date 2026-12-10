from datetime import date

import pytest

pytest.importorskip("mcp", reason="install the mcp extra: pip install -e .[mcp]")
from conftest import ALICE, BOB, CAROL  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from mcp.server.mcpserver.exceptions import ToolError  # noqa: E402
from yoraito_core.mcp import DaemonClient, DaemonError, ToolAudit  # noqa: E402

from yoraito_expenses import mcp_server  # noqa: E402
from yoraito_expenses.daemon import create_app  # noqa: E402

KEY = "k" * 32
BASE = "http://127.0.0.1:8787"
NEW = {"amount": "42.50", "currency": "USD", "vendor": "Cafe Nero", "date": "2026-11-10"}

READ_TOOLS = {"expenses_list", "expense_get", "budget_status", "categories_list", "category_suggest", "spend_summary",
              "proposals_list", "audit_verify"}
PROPOSE_TOOLS = {"propose_create_expense", "propose_update_draft"}


class FakeServer:
    """Collects what add_tools registers, so tools can be called directly."""

    def __init__(self):
        self.tools, self.annotations = {}, {}

    def tool(self, name, annotations):
        def register(fn):
            self.tools[name], self.annotations[name] = fn, annotations
            return fn
        return register


@pytest.fixture
def rig(svc, tmp_path, monkeypatch):
    monkeypatch.setenv("YORAITO_EXPENSES_KEY", KEY)
    daemon = TestClient(create_app(svc, port=8787), base_url=BASE)  # the real guard, with the real key
    client = DaemonClient(BASE, KEY, http=daemon)
    client.headers["X-Yoraito-User"] = "alice"
    audit = ToolAudit(tmp_path / "tool_calls.jsonl")
    server = FakeServer()
    mcp_server.add_tools(server, audit, client)
    return server, client, audit, svc


def test_the_tool_surface_is_exactly_the_read_and_propose_tools(rig):
    server = rig[0]
    assert set(server.tools) == READ_TOOLS | PROPOSE_TOOLS


def test_there_is_no_tool_to_take_a_control_step(rig):
    forbidden = ("approve", "reject", "submit", "pay", "schedule", "void", "recall", "set_budget", "category_set")
    for name in rig[0].tools:
        assert not any(word in name for word in forbidden), name


def test_read_tools_are_marked_read_only_and_proposals_as_writes_that_do_not_destroy(rig):
    server = rig[0]
    for name in READ_TOOLS:
        assert server.annotations[name].read_only_hint is True
    for name in PROPOSE_TOOLS:
        assert server.annotations[name].read_only_hint is False and server.annotations[name].destructive_hint is False


def test_a_proposal_changes_nothing_until_the_person_approves_it_in_the_daemon(rig):
    server, client, _, svc = rig
    made = server.tools["propose_create_expense"](**NEW, summary="Coffee with the client")
    assert made["status"] == "pending" and made["proposed_by"] == "proposal:mcp" and made["on_behalf_of"] == "alice"
    assert svc.all() == {} and server.tools["expenses_list"]()["expenses"] == []
    shown = server.tools["proposals_list"](status="pending")["proposals"]
    assert [p["proposal_id"] for p in shown] == [made["proposal_id"]]
    # The person approves through the daemon API, not through the AI.
    svc.approve_proposal(ALICE, made["proposal_id"])
    assert len(server.tools["expenses_list"]()["expenses"]) == 1
    assert server.tools["proposals_list"](status="approved")["proposals"][0]["result"]["expense_id"]


def test_the_mcp_user_cannot_approve_even_by_calling_the_daemon_as_a_plain_employee(rig):
    server, client, _, svc = rig
    made = server.tools["propose_create_expense"](**NEW)
    other = DaemonClient(BASE, KEY, http=client.http)
    other.headers["X-Yoraito-User"] = "mallory"
    with pytest.raises(DaemonError, match="409"):
        other.post(f"/api/proposals/{made['proposal_id']}/approve")
    assert svc.all() == {}


def test_a_proposal_without_a_note_has_an_empty_note_not_a_dump_of_its_fields(rig):
    server, _, _, svc = rig
    bare = server.tools["propose_create_expense"](**NEW)
    assert bare["summary"] == "" and bare["payload"]["vendor"] == "Cafe Nero"  # the fields are shown separately
    noted = server.tools["propose_create_expense"](**NEW, summary="  Coffee with the client  ")
    assert noted["summary"] == "Coffee with the client"
    assert len(server.tools["propose_create_expense"](**NEW, summary="x" * 500)["summary"]) == 300


def test_update_draft_proposal_round_trip(rig):
    server, _, _, svc = rig
    eid = svc.create(ALICE, "10", "USD", "Kiosk", date(2026, 11, 1))["id"]
    made = server.tools["propose_update_draft"](expense_id=eid, vendor="Kiosk Ltd")
    assert svc.get(eid)["vendor"] == "Kiosk"
    svc.approve_proposal(ALICE, made["proposal_id"])
    assert svc.get(eid)["vendor"] == "Kiosk Ltd"


def test_numbers_come_from_the_daemon_exactly_as_computed(rig):
    server, _, _, svc = rig
    for amount, vendor in (("100.10", "Cafe"), ("50.05", "Delta")):
        eid = svc.create(ALICE, amount, "USD", vendor, date(2026, 11, 5), category_id="x")["id"]
        svc.submit(ALICE, eid)
        svc.approve(BOB, eid)
    out = server.tools["spend_summary"](group_by="vendor")
    assert out["total"] == "150.15" and [r["key"] for r in out["rows"]] == ["Cafe", "Delta"]
    assert server.tools["spend_summary"](group_by="vendor", start="2026-12-01")["total"] == "0"
    svc.set_budget(CAROL, "2026-11", "300")
    assert server.tools["budget_status"]()["budgets"][0]["committed"] == "150.15"


def test_read_tools_reach_categories_suggestions_and_the_audit_check(rig):
    server, _, _, svc = rig
    svc.set_category(CAROL, "meals", "Meals")
    svc.set_vendor_rule(CAROL, "cafe", "meals")
    assert server.tools["categories_list"]()["categories"][0]["category_id"] == "meals"
    assert server.tools["category_suggest"](vendor="Cafe Nero")["suggestion"]["category_id"] == "meals"
    assert server.tools["audit_verify"]()["intact"] is True


def test_daemon_refusals_become_messages_the_ai_can_act_on_and_are_audited(rig):
    server, _, audit, svc = rig
    with pytest.raises(ToolError, match="422"):
        server.tools["propose_create_expense"](amount="x", currency="USD", vendor="V", date="2026-11-10")
    assert audit.entries(1)[0]["status"] == "error" and audit.entries(1)[0]["tool"] == "propose_create_expense"
    assert svc.proposals() == []  # the refused proposal left nothing behind


def test_without_a_user_the_propose_tools_refuse_but_reads_still_work(svc, tmp_path, monkeypatch):
    daemon = TestClient(create_app(svc, guard=False), base_url=BASE)
    client = DaemonClient(BASE, KEY, http=daemon)  # no X-Yoraito-User
    server = FakeServer()
    mcp_server.add_tools(server, ToolAudit(tmp_path / "a.jsonl"), client)
    with pytest.raises(ToolError, match="YORAITO_MCP_USER"):
        server.tools["propose_create_expense"](**NEW)
    assert server.tools["expenses_list"]() == {"expenses": []}


def test_a_stopped_daemon_is_reported_clearly(tmp_path):
    client = DaemonClient("http://127.0.0.1:9", KEY)  # nothing listens here
    server = FakeServer()
    mcp_server.add_tools(server, ToolAudit(tmp_path / "a.jsonl"), client)
    with pytest.raises(ToolError, match="serve"):
        server.tools["expenses_list"]()


def test_the_daemon_guard_still_applies_to_the_mcp_client(svc, tmp_path, monkeypatch):
    monkeypatch.setenv("YORAITO_EXPENSES_KEY", "g" * 32)
    daemon = TestClient(create_app(svc, port=8787), base_url=BASE)
    bad = DaemonClient(BASE, "wrong-key", http=daemon)
    server = FakeServer()
    mcp_server.add_tools(server, ToolAudit(tmp_path / "a.jsonl"), bad)
    with pytest.raises(ToolError, match="401"):
        server.tools["expenses_list"]()


def test_every_call_is_in_a_hash_chained_audit_log(rig):
    server, _, audit, _ = rig
    server.tools["expenses_list"]()
    server.tools["propose_create_expense"](**NEW)
    names = [e["tool"] for e in reversed(audit.entries())]
    assert names == ["expenses_list", "propose_create_expense"] and audit.verify() == (True, None)


def test_the_real_server_builds_with_the_shared_ai_rules(svc, monkeypatch, tmp_path):
    monkeypatch.setenv("YORAITO_EXPENSES_KEY", KEY)
    monkeypatch.setenv("YORAITO_MCP_USER", "alice")
    server = mcp_server.build_server()
    assert "Every number you report must come from a tool result" in server.instructions
    assert "propose_create_expense" in server.instructions and "cannot submit, approve" in server.instructions


def test_the_client_acts_as_a_plain_employee(monkeypatch):
    monkeypatch.setenv("YORAITO_EXPENSES_KEY", KEY)
    monkeypatch.setenv("YORAITO_MCP_USER", "alice")
    headers = mcp_server._client_from_env().headers
    assert headers["X-Yoraito-User"] == "alice" and "X-Yoraito-Roles" not in headers


def test_the_yoraito_mcp_pack_names_all_carry_the_expenses_prefix():
    names = set(mcp_server.PACK_NAMES.values())
    assert len(names) == len(mcp_server.PACK_NAMES)
    assert all(name.startswith("expenses_") for name in names)
    assert names == {mcp_server.PACK_NAMES[name] for name in READ_TOOLS | PROPOSE_TOOLS}


def test_building_the_server_does_not_read_the_daemon_key(monkeypatch):
    """A client must get initialize/tools-list before a Keychain prompt or a missing daemon."""
    def boom():
        raise AssertionError("build_server resolved the daemon key at startup")

    monkeypatch.setattr(mcp_server, "_client_from_env", boom)
    mcp_server.build_server()


def test_propose_tools_work_through_the_lazy_client_with_no_injected_client(tmp_path, monkeypatch, svc):
    """The standalone server and the Claude suite build the tools with _LazyClient.

    Regression: _need_user read client.headers, which _LazyClient did not expose, so every propose
    call failed with AttributeError before the daemon was contacted.
    """
    monkeypatch.setenv("YORAITO_EXPENSES_KEY", KEY)
    monkeypatch.setenv("YORAITO_MCP_USER", "alice")
    daemon = TestClient(create_app(svc, port=8787), base_url=BASE)
    resolved = mcp_server._client_from_env()
    resolved.http = daemon
    monkeypatch.setattr(mcp_server, "_client_from_env", lambda: resolved)
    server = FakeServer()
    mcp_server.add_tools(server, ToolAudit(tmp_path / "tool_calls.jsonl"), mcp_server._LazyClient())
    made = server.tools["propose_create_expense"](**NEW)
    assert made["status"] == "pending" and made["on_behalf_of"] == "alice"
    assert svc.all() == {}
