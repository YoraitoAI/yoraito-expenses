from fastapi.testclient import TestClient

from yoraito_expenses.cli import main
from yoraito_expenses.daemon import create_app

BOB_HEADERS = {"X-Yoraito-User": "bob", "X-Yoraito-Roles": "manager"}


def test_daemon_flow_and_errors(svc):
    c = TestClient(create_app(svc, guard=False))
    h = {"X-Yoraito-User": "alice"}
    r = c.post("/api/expenses", headers=h,
               json={"amount": "40", "currency": "USD", "vendor": "Cafe", "date": "2026-11-01"})
    eid = r.json()["id"]
    assert r.json()["amount"] == "40.00"
    assert c.post(f"/api/expenses/{eid}/submit", headers=h).json()["status"] == "submitted"
    own = c.post(f"/api/expenses/{eid}/approve", headers={**h, "X-Yoraito-Roles": "manager"})
    assert own.status_code == 409  # cannot approve own expense
    ok = c.post(f"/api/expenses/{eid}/approve", headers=BOB_HEADERS)
    assert ok.json()["status"] == "approved"
    assert c.get("/api/expenses/missing").status_code == 404
    assert c.post("/api/expenses", json={}).status_code == 401  # no user header
    assert c.get("/api/audit/verify").json()["intact"] is True


def test_missing_and_invalid_input_are_client_errors(svc):
    c = TestClient(create_app(svc, guard=False))
    h = {"X-Yoraito-User": "alice"}
    assert c.post("/api/expenses", headers=h, json={"currency": "USD"}).status_code == 422
    bad_role = c.post("/api/expenses", headers={**h, "X-Yoraito-Roles": "wizard"}, json={})
    assert bad_role.status_code == 400
    neg = c.post("/api/expenses", headers=h,
                 json={"amount": "-5", "currency": "USD", "vendor": "X", "date": "2026-11-01"})
    assert neg.status_code == 422


def test_guard_blocks_wrong_host_and_missing_key(svc, monkeypatch):
    monkeypatch.setenv("YORAITO_EXPENSES_KEY", "k" * 32)
    c = TestClient(create_app(svc, port=8787), base_url="http://127.0.0.1:8787")
    assert c.get("/api/health").status_code == 200
    assert c.get("/api/expenses").status_code == 401
    assert c.get("/api/expenses", headers={"X-Yoraito-Key": "k" * 32}).status_code == 200
    evil = TestClient(create_app(svc, port=8787), base_url="http://evil.example:8787")
    assert evil.get("/api/health").status_code == 403


def test_sync_endpoint_writes_snapshots(svc):
    c = TestClient(create_app(svc, guard=False))
    c.post("/api/expenses", headers={"X-Yoraito-User": "alice"},
           json={"amount": "40", "currency": "USD", "vendor": "Cafe", "date": "2026-11-01"})
    out = c.post("/api/snapshots/sync").json()
    assert out["expenses"]["created"] is True


def test_cli_verify_reports_an_intact_empty_log(capsys):
    assert main(["verify"]) == 0
    assert '"intact": true' in capsys.readouterr().out


def test_config_tells_the_interface_the_base_currency_and_receipt_rules(svc):
    c = TestClient(create_app(svc, guard=False))
    out = c.get("/api/config").json()
    assert out["base_currency"] == "USD" and out["receipt_required_over"] == "25" and out["max_receipt_bytes"] > 0
    assert out["segregation_of_duties"] is True
