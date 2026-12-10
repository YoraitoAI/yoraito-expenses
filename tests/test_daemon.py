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


def test_a_published_port_different_from_the_listening_one_is_accepted_only_when_declared(svc, monkeypatch):
    monkeypatch.setenv("YORAITO_EXPENSES_KEY", "k" * 32)
    # without the setting, a browser reaching the daemon through another host port is refused (the safe default)
    mismatched = TestClient(create_app(svc, port=8787), base_url="http://127.0.0.1:8800")
    assert mismatched.get("/api/health").status_code == 403
    # declared, the published port works for the browser, and the listening port still works for tools inside the
    # container (its healthcheck, and `docker exec ... yoraito-expenses open`), which reach it on that port
    monkeypatch.setenv("YORAITO_EXPENSES_PUBLIC_PORT", "8800")
    published = TestClient(create_app(svc, port=8787), base_url="http://127.0.0.1:8800")
    assert published.get("/api/health").status_code == 200
    assert published.get("/api/expenses", headers={"X-Yoraito-Key": "k" * 32}).status_code == 200
    inner = TestClient(create_app(svc, port=8787), base_url="http://127.0.0.1:8787")
    assert inner.get("/api/health").status_code == 200
    assert inner.get("/api/expenses").status_code == 401  # still needs the key
    # but only those two: another port is refused
    assert TestClient(create_app(svc, port=8787), base_url="http://127.0.0.1:9999").get("/api/health").status_code == 403


def test_declaring_a_public_port_never_allows_another_name(svc, monkeypatch):
    monkeypatch.setenv("YORAITO_EXPENSES_KEY", "k" * 32)
    monkeypatch.setenv("YORAITO_EXPENSES_PUBLIC_PORT", "8800")
    for host in ("evil.example:8800", "192.168.1.5:8800", "0.0.0.0:8800", "127.0.0.1.evil.example:8800",
                 "evil.example:8787", "192.168.1.5:8787"):
        c = TestClient(create_app(svc, port=8787), base_url=f"http://{host}")
        assert c.get("/api/health").status_code == 403, host
    other_origin = TestClient(create_app(svc, port=8787), base_url="http://127.0.0.1:8800")
    assert other_origin.get("/api/health", headers={"Origin": "http://evil.example:8800"}).status_code == 403
    assert other_origin.get("/api/health", headers={"Origin": "http://127.0.0.1:8800"}).status_code == 200


def test_public_port_setting_is_checked():
    from yoraito_expenses.daemon import public_port

    assert public_port(8787, {}) == 8787 and public_port(8787, {"YORAITO_EXPENSES_PUBLIC_PORT": "  "}) == 8787
    assert public_port(8787, {"YORAITO_EXPENSES_PUBLIC_PORT": "8800"}) == 8800
    for bad in ("0", "65536", "-1", "80a", "http://x", "8800.5"):
        try:
            public_port(8787, {"YORAITO_EXPENSES_PUBLIC_PORT": bad})
        except SystemExit as exc:
            assert "must be a port number" in str(exc)
        else:
            raise AssertionError(f"{bad!r} was accepted")


def test_standalone_serve_falls_back_to_a_file_key_when_the_keychain_is_denied(tmp_path, monkeypatch):
    """A headless macOS daemon has no Electron parent to unlock the keychain.

    The daemon must still start and write the shared file key the MCP server reads, rather than
    failing every request with KeychainDenied.
    """
    from yoraito_expenses import daemon

    monkeypatch.setenv("YORAITO_HOME", str(tmp_path))
    monkeypatch.delenv("YORAITO_EXPENSES_KEY", raising=False)

    def denied(*args, **kwargs):
        raise RuntimeError("Keychain Access Denied")

    monkeypatch.setattr(daemon.installkey, "load_or_create", denied)
    value = daemon._install_key()()
    assert len(value) > 20
    assert (tmp_path / "expenses" / "install-key").read_text().strip() == value
