"""yoraito-expenses as MCP tools, for AI clients such as Claude and Cursor.

The server is a thin client of the local daemon (it holds no data and no rules of its own), so every limit, control
and audit entry is the daemon's. What it exposes follows docs/decisions.md D7:

* **read tools** return what the daemon computes: expenses, budget positions, spend totals, category suggestions;
* **propose tools** (marked as writes) only record a *proposal*; nothing changes until the user approves it in
  yoraito-expenses itself (``POST /api/proposals/{id}/approve``);
* there is **no tool to approve, reject, submit, pay or schedule** anything. The AI cannot take a control step.

It acts as one ordinary user, named by ``YORAITO_MCP_USER``, with no elevated roles. The install key is shared with
the daemon, so this limit is the tool surface, not a cryptographic boundary: keep the key to yourself.

Settings: ``YORAITO_EXPENSES_URL`` (default ``http://127.0.0.1:8787``), ``YORAITO_EXPENSES_KEY`` (else the OS
keychain, like the daemon), ``YORAITO_MCP_USER`` (needed only for propose tools). Needs ``yoraito-expenses[mcp]``.

With per-user sign-in on (``YORAITO_EXPENSES_AUTH=users``) the install key opens nothing. Create a *propose* access token on
your account page and set ``YORAITO_EXPENSES_TOKEN``: the client then acts as that person, with the token's limits enforced by
the daemon (a propose token can read and record proposals, nothing else), and no user setting is needed.
"""

from __future__ import annotations

import os
from typing import Any

from yoraito_core import installkey
from yoraito_core.mcp import DaemonClient, ToolAudit, audited
from yoraito_core.secretstore import KeyringSecretStore

from .paths import data_root

PRODUCT = "yoraito-expenses: local-first expense capture, approval and reimbursement tracking, read through its local daemon."
WORKFLOW = """\
- Read: expenses_list / expense_get, budget_status, categories_list, category_suggest, spend_summary, proposals_list, audit_verify.
- spend_summary gives exact totals in the company's base currency (approved, scheduled and paid by default). Quote it as returned.
- To add or change an expense, call propose_create_expense or propose_update_draft. These only create a PROPOSAL: tell the
  user what you proposed and that they must approve it in yoraito-expenses. Never say an expense was created until a
  proposal shows status approved.
- You cannot submit, approve, reject, schedule or pay anything; those are for people with the right roles.
- Amounts are strings such as "42.50", never numbers."""

DEFAULT_URL = "http://127.0.0.1:8787"


def _client_from_env() -> DaemonClient:
    token = os.environ.get("YORAITO_EXPENSES_TOKEN", "").strip()
    key = "" if token else os.environ.get("YORAITO_EXPENSES_KEY", "")
    if not key and not token:
        keyfile = data_root() / "install-key"
        if keyfile.is_file():
            key = keyfile.read_text(encoding="utf-8").strip()
    if not key and not token:
        try:
            key = installkey.load_or_create(KeyringSecretStore(), "expenses")
        except Exception:
            key = ""  # a suite or agent may start before the app; tools will say to start it
    client = DaemonClient(os.environ.get("YORAITO_EXPENSES_URL", DEFAULT_URL), key,
                          start_hint="Start it with `yoraito-expenses serve`.")
    if token:
        client.headers.pop(installkey.KEY_HEADER, None)
        client.headers["Authorization"] = f"Bearer {token}"  # who this is, and what it may do, is the token's
        return client
    user = os.environ.get("YORAITO_MCP_USER", "").strip()
    if user:
        client.headers["X-Yoraito-User"] = user  # no roles header: the daemon treats this as a plain employee
    return client


def _need_user(client: DaemonClient) -> None:
    if "X-Yoraito-User" not in client.headers and "Authorization" not in client.headers:
        raise ValueError("Set YORAITO_MCP_USER to the user these proposals are for (an ordinary employee id).")


def _note(summary: str | None) -> str:
    """The AI's own note on a proposal. Empty when it gave none: the proposal's fields already say what it would do,
    and repeating them as a "note" only adds noise for the person reviewing it."""
    return (summary or "").strip()[:300]


def add_tools(server, audit: ToolAudit, client: DaemonClient, name_map: dict[str, str] | None = None) -> list[str]:
    """The expenses tools, on an MCPServer or on yoraito-mcp's shared server. Returns their names."""
    from mcp.types import ToolAnnotations

    read = ToolAnnotations(read_only_hint=True, open_world_hint=False)
    # A proposal is a recorded suggestion, not a change to any expense, and is never destructive.
    propose = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=False)
    names: list[str] = []
    name_map = name_map or {}

    def tool(name: str, annotations):
        def decorate(fn):
            exposed = name_map.get(name, name)
            names.append(exposed)
            return server.tool(name=exposed, annotations=annotations)(audited(audit, exposed)(fn))
        return decorate

    @tool("expenses_list", read)
    def expenses_list(status: str | None = None) -> dict[str, Any]:
        """Expenses with their status, approvals, flags and amounts. Optionally only one status (draft, submitted, approved, rejected, scheduled, paid, void)."""
        return {"expenses": client.get("/api/expenses", status=status)}

    @tool("expense_get", read)
    def expense_get(expense_id: str) -> dict[str, Any]:
        """One expense with its approval chain, policy flags, possible duplicates and what the person changed from the OCR suggestion."""
        return client.get(f"/api/expenses/{expense_id}")

    @tool("budget_status", read)
    def budget_status() -> dict[str, Any]:
        """Every budget with committed, pending and remaining amounts, percent used and ok/warn/over."""
        return {"budgets": client.get("/api/budgets")}

    @tool("categories_list", read)
    def categories_list() -> dict[str, Any]:
        """The expense categories, with GL account codes and limits."""
        return {"categories": client.get("/api/categories")}

    @tool("category_suggest", read)
    def category_suggest(vendor: str) -> dict[str, Any]:
        """The suggested category for a vendor, with the reason (a vendor rule or this company's history), or none. A suggestion only."""
        return client.get("/api/categories/suggest", vendor=vendor)

    @tool("spend_summary", read)
    def spend_summary(group_by: str = "category_id", start: str | None = None, end: str | None = None,
                      statuses: str | None = None) -> dict[str, Any]:
        """Exact spend totals in the base currency, grouped by category_id, vendor, department, project_id, owner, status or month. start/end are YYYY-MM-DD; statuses is comma-separated (default approved,scheduled,paid)."""
        return client.get("/api/reports/summary", group_by=group_by, start=start, end=end, statuses=statuses)

    @tool("proposals_list", read)
    def proposals_list(status: str | None = None) -> dict[str, Any]:
        """Proposals (pending, approved or rejected) with who decided them and the expense an approved one produced."""
        return {"proposals": client.get("/api/proposals", status=status)}

    @tool("audit_verify", read)
    def audit_verify() -> dict[str, Any]:
        """Check the audit trail's hash chain: whether it is intact and, if not, the first broken line."""
        return client.get("/api/audit/verify")

    @tool("propose_create_expense", propose)
    def propose_create_expense(amount: str, currency: str, vendor: str, date: str, category_id: str | None = None,
                               description: str | None = None, department: str | None = None,
                               project_id: str | None = None, fx_rate: str | None = None,
                               summary: str | None = None) -> dict[str, Any]:
        """PROPOSE a new draft expense. Creates a proposal only; nothing exists until the user approves it in yoraito-expenses. amount is a string like "42.50"; date is YYYY-MM-DD; a foreign currency needs fx_rate to the base currency."""
        _need_user(client)
        payload = {k: v for k, v in {"amount": amount, "currency": currency, "vendor": vendor, "date": date,
                                     "category_id": category_id, "description": description, "department": department,
                                     "project_id": project_id, "fx_rate": fx_rate}.items() if v is not None}
        return client.post("/api/proposals", {"action": "create_expense", "payload": payload, "proposed_by": "mcp",
                                              "summary": _note(summary)})

    @tool("propose_update_draft", propose)
    def propose_update_draft(expense_id: str, category_id: str | None = None, vendor: str | None = None,
                             description: str | None = None, department: str | None = None,
                             project_id: str | None = None, summary: str | None = None) -> dict[str, Any]:
        """PROPOSE a change to a draft expense's category, vendor, description, department or project. Creates a proposal only; the user must approve it. Amounts cannot be changed this way."""
        _need_user(client)
        payload = {k: v for k, v in {"expense_id": expense_id, "category_id": category_id, "vendor": vendor,
                                     "description": description, "department": department,
                                     "project_id": project_id}.items() if v is not None}
        return client.post("/api/proposals", {"action": "update_draft", "payload": payload, "proposed_by": "mcp",
                                              "summary": _note(summary)})

    return names


class _LazyClient:
    """Resolve the daemon key on the first tool call, not when the suite loads its packs."""

    def __init__(self):
        self._client = None

    def _get(self):
        if self._client is None:
            self._client = _client_from_env()
        return self._client

    def get(self, *args, **kwargs):
        return self._get().get(*args, **kwargs)

    def post(self, *args, **kwargs):
        return self._get().post(*args, **kwargs)

    @property
    def headers(self):
        """The resolved client's headers, so callers such as _need_user can inspect them before a request."""
        return self._get().headers


# yoraito-mcp requires every tool of a pack to carry the pack prefix. The standalone server keeps its historical
# names; the pack presents the same functions as expenses_*.
PACK_NAMES = {
    "expenses_list": "expenses_list",
    "expense_get": "expenses_get",
    "budget_status": "expenses_budget_status",
    "categories_list": "expenses_categories_list",
    "category_suggest": "expenses_category_suggest",
    "spend_summary": "expenses_spend_summary",
    "proposals_list": "expenses_proposals_list",
    "audit_verify": "expenses_audit_verify",
    "propose_create_expense": "expenses_propose_create_expense",
    "propose_update_draft": "expenses_propose_update_draft",
}


def register(target, context) -> None:
    """yoraito-mcp pack: the same expenses tools on the shared server, audited there.

    The tools read the running local daemon; without it they return the daemon's start hint. They can only
    read and record proposals, never approve, pay or post.
    """
    add_tools(target, ToolAudit(data_root() / "tool_calls.jsonl"), _LazyClient(), PACK_NAMES)


def build_server(audit: ToolAudit | None = None, client: DaemonClient | None = None):
    from yoraito_core.mcp import create_server
    from yoraito_core.mcp.boundary import server_instructions

    from . import __version__

    server = create_server("yoraito-expenses", server_instructions(PRODUCT, WORKFLOW), __version__)
    add_tools(server, audit or ToolAudit(data_root() / "tool_calls.jsonl"), client or _LazyClient())
    return server


def main() -> None:
    """``yoraito-expenses-mcp``: the expenses tools over stdio, for a client that starts its own servers."""
    from yoraito_core.mcp import serve_stdio
    serve_stdio(build_server())


if __name__ == "__main__":
    main()
