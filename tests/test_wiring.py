"""Guards against a feature that is built and tested but never connected, which is what a bad merge leaves behind.

Each feature below has its own tests; these check the seams between them and the daemon.
"""

import pytest
from fastapi.testclient import TestClient

from yoraito_expenses import daemon, mailbox, notify
from yoraito_expenses.daemon import create_app

ROUTES = [  # (method, path) every feature needs the daemon to expose
    ("GET", "/api/mailbox"), ("GET", "/api/receipts/{sha256}"), ("GET", "/api/receipts/{sha256}/scan"), ("POST", "/api/receipts"),
    ("GET", "/api/trips"), ("POST", "/api/trips"), ("POST", "/api/trips/{trip_id}/{action}"),
    ("GET", "/api/cards/lines"), ("POST", "/api/cards/import"), ("POST", "/api/cards/lines/{line_id}/match"),
    ("GET", "/api/journals"), ("POST", "/api/journals"), ("GET", "/api/journals/{journal_id}/download"),
    ("POST", "/api/expenses/{expense_id}/{action}"), ("GET", "/api/delegations"), ("GET", "/api/exports/expenses.csv"),
]


def test_the_daemon_exposes_every_route_the_features_need(svc):
    app = create_app(svc, guard=False)
    have = {(m, r.path) for r in app.routes for m in getattr(r, "methods", ()) or ()}
    assert [route for route in ROUTES if route not in have] == []


def test_an_expense_action_for_receipts_is_wired(svc):
    """POST /api/expenses/{id}/receipt must be a real action, not the 'unknown action' 404 it falls to when dropped."""
    c = TestClient(create_app(svc, guard=False))
    h = {"X-Yoraito-User": "alice", "X-Yoraito-Roles": "employee"}
    made = c.post("/api/expenses", headers=h, json={"amount": "5", "currency": "USD", "vendor": "x", "date": "2026-11-10"}).json()["id"]
    refused = c.post(f"/api/expenses/{made}/receipt", headers=h, json={"sha256": "0" * 64})
    assert refused.status_code == 404 and "no receipt" in refused.json()["error"]       # not 'unknown action'


@pytest.fixture
def fresh_run(tmp_path, monkeypatch):
    """``run()`` with the server itself stubbed out, recording which background workers it starts."""
    import uvicorn

    started = []
    monkeypatch.setenv("YORAITO_EXPENSES_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("YORAITO_EXPENSES_KEY", "wiring-test-key")
    for name in [k for k in __import__("os").environ if k.startswith(("YORAITO_EXPENSES_IMAP_", "YORAITO_NOTIFY_"))]:
        monkeypatch.delenv(name)
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: started.append(("server", kw)))
    monkeypatch.setattr(mailbox.Mailbox, "start", lambda self: started.append(("mailbox", self.config.host)))
    monkeypatch.setattr(notify.Notifier, "start", lambda self, read, interval=30.0: started.append((type(self).__name__, None)))
    return started


def test_run_starts_nothing_extra_when_nothing_is_configured(fresh_run):
    daemon.run(port=8799)
    assert [s[0] for s in fresh_run] == ["server"]


def test_run_starts_the_mailbox_poller_when_a_mailbox_is_configured(fresh_run, monkeypatch):
    p = "YORAITO_EXPENSES_IMAP_"
    for k, v in {"HOST": "localhost", "TLS": "0", "USER": "receipts", "PASSWORD": "x", "SENDERS": "alice@example.com=alice"}.items():
        monkeypatch.setenv(p + k, v)
    daemon.run(port=8799)
    assert ("mailbox", "localhost") in fresh_run and fresh_run[-1][0] == "server"


def test_run_starts_the_webhook_and_the_email_notifier_when_configured(fresh_run, monkeypatch):
    monkeypatch.setenv("YORAITO_NOTIFY_WEBHOOK", "https://hooks.example.com/x")
    monkeypatch.setenv("YORAITO_NOTIFY_SMTP_HOST", "smtp.example.com")
    monkeypatch.setenv("YORAITO_NOTIFY_SMTP_FROM", "expenses@example.com")
    monkeypatch.setenv("YORAITO_NOTIFY_EMAILS", "alice=alice@example.com")
    daemon.run(port=8799)
    kinds = sorted(s[0] for s in fresh_run if s[0] != "server")
    assert kinds == ["EmailNotifier", "Notifier"]
