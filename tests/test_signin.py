import json
import threading
from datetime import date

import pytest
from fastapi.testclient import TestClient

from yoraito_expenses import auth_web, daemon, users
from yoraito_expenses.daemon import create_app
from yoraito_expenses.users import UserStore

PW = "correct horse battery staple"
PW2 = "a different long passphrase!"
LOOPBACK = "http://127.0.0.1:8787"
PUBLIC_FIELDS = {"user_id", "display_name", "roles", "disabled", "must_change_password", "mfa_enabled", "mfa_required", "recovery_codes_remaining", "manager"}


@pytest.fixture(autouse=True)
def cheap_scrypt(monkeypatch):
    monkeypatch.setattr(users, "SCRYPT", {"n": 2 ** 4, "r": 8, "p": 1, "dklen": 32})


@pytest.fixture
def store(tmp_path, svc):
    s = UserStore(tmp_path / "auth", b"pepper", audit=lambda kind, subject, actor, payload: svc.log.append(kind, f"user:{subject}", actor, payload))
    s.create("root", PW, ["admin"], must_change=False)
    s.create("alice", PW, [], must_change=False)
    s.create("bob", PW, ["manager"], must_change=False)
    s.create("carol", PW, ["finance"], must_change=False)
    return s


def app_for(svc, store, *, guard=True):
    app = create_app(svc, port=8787, guard=guard, users=store)
    return TestClient(app, base_url=LOOPBACK)


def sign_in(client, who, password=PW):
    r = client.post("/api/auth/login", json={"user": who, "password": password})
    assert r.status_code == 200, r.text
    return r


@pytest.fixture
def web(svc, store):
    return app_for(svc, store)


def as_user(svc, store, who):
    client = app_for(svc, store)
    sign_in(client, who)
    return client


# ── the door ────────────────────────────────────────────────────────────────────────────────────────────────────

def test_mode_is_public_and_says_users(web):
    assert web.get("/api/auth/mode").json() == {"mode": "users"}
    assert web.get("/api/health").status_code == 200


def test_headers_mode_is_unchanged_and_says_so(svc):
    client = TestClient(create_app(svc, guard=False))
    assert client.get("/api/auth/mode").json() == {"mode": "headers"}
    ok = client.post("/api/expenses", headers={"X-Yoraito-User": "alice"}, json={"amount": "5", "currency": "USD", "vendor": "V", "date": "2026-11-10"})
    assert ok.status_code == 200 and ok.json()["owner"] == "alice"
    assert client.get("/api/config").json()["auth"] == "headers"


def test_without_a_session_nothing_is_reachable_and_the_install_key_opens_nothing(web, monkeypatch):
    monkeypatch.setenv("YORAITO_EXPENSES_KEY", "k" * 32)
    assert web.get("/api/expenses").json() == {"error": "sign_in_required"}  # not "install_key_required": nobody is asked for a key
    for path in ("/api/expenses", "/api/config", "/api/users", "/api/me", "/api/exports/expenses.csv", "/api/delegations"):
        assert web.get(path).status_code == 401, path
        assert web.get(path, headers={"X-Yoraito-Key": "k" * 32}).status_code == 401, path  # the key is not a user
    assert web.post("/api/expenses", json={}, headers={"X-Yoraito-Key": "k" * 32, "X-Yoraito-User": "root", "X-Yoraito-Roles": "admin"}).status_code == 401


def test_even_with_the_guard_out_of_the_way_an_unsigned_request_cannot_claim_an_identity(svc, store):
    """Defence in depth: the endpoints refuse on their own, so a misconfigured outer door would still not make headers work."""
    bare = app_for(svc, store, guard=False)
    claims = {"X-Yoraito-User": "carol", "X-Yoraito-Roles": "admin,finance,cfo"}
    assert bare.post("/api/expenses", headers=claims, json={"amount": "5", "currency": "USD", "vendor": "V", "date": "2026-11-10"}).status_code == 401
    assert bare.post("/api/budgets", headers=claims, json={"period": "2026-11", "amount": "100"}).status_code == 401
    assert bare.post("/api/delegations", headers=claims, json={"delegate": "x"}).status_code == 401
    assert svc.all() == {}


def test_the_install_session_code_flow_is_gone_in_users_mode(web):
    assert web.get("/login?code=anything").status_code in (401, 404)
    assert web.post("/api/session/code").status_code == 401


def test_the_interface_files_are_public_so_the_sign_in_page_can_load(web):
    assert web.get("/").status_code == 200


def test_wrong_host_and_foreign_origin_are_still_refused(svc, store):
    evil = TestClient(create_app(svc, port=8787, users=store), base_url="http://evil.example:8787")
    assert evil.get("/api/health").status_code == 403
    client = app_for(svc, store)
    assert client.post("/api/auth/login", headers={"Origin": "http://evil.example"}, json={"user": "alice", "password": PW}).status_code == 403


# ── signing in ──────────────────────────────────────────────────────────────────────────────────────────────────

def test_login_sets_a_locked_down_cookie_and_returns_the_account_without_secrets(web):
    r = sign_in(web, "alice")
    cookie = r.headers["set-cookie"].lower()
    assert "yx_session=" in cookie and "httponly" in cookie and "samesite=strict" in cookie and "path=/" in cookie
    assert "secure" not in cookie  # plain http on this computer; see the behind-HTTPS test
    body = r.json()["user"]
    assert body == {"user_id": "alice", "display_name": "alice", "roles": ["employee"], "disabled": False, "must_change_password": False,
                    "mfa_enabled": False, "mfa_required": False, "recovery_codes_remaining": 0, "manager": None}
    assert set(body) == PUBLIC_FIELDS  # exactly the public fields: no hash, salt or password of any kind


def test_the_cookie_is_secure_when_the_install_is_behind_https(svc, store, monkeypatch):
    monkeypatch.setenv("YORAITO_EXPENSES_COOKIE_SECURE", "1")
    client = app_for(svc, store)
    r = client.post("/api/auth/login", json={"user": "alice", "password": PW})
    assert "secure" in r.headers["set-cookie"].lower()


def test_every_failure_looks_the_same_and_repeated_ones_lock(web):
    seen = set()
    for who, pw in (("alice", "wrong password here"), ("ghost", PW), ("", ""), ("alice", "")):
        r = web.post("/api/auth/login", json={"user": who, "password": pw})
        seen.add((r.status_code, r.json()["error"], r.json()["code"]))
    assert seen == {(401, "That user name and password do not match.", "invalid_credentials")}
    for _ in range(5):
        r = web.post("/api/auth/login", json={"user": "bob", "password": "wrong password here"})
    assert r.status_code == 429 and r.json()["code"] == "locked" and int(r.headers["retry-after"]) > 0
    assert web.post("/api/auth/login", json={"user": "bob", "password": PW}).status_code == 429  # the right password does not skip it


def test_a_malformed_login_is_a_refusal_not_a_crash(web):
    assert web.post("/api/auth/login", json={}).status_code == 401
    assert web.post("/api/auth/login", json={"user": 5, "password": ["x"]}).status_code == 401
    assert web.post("/api/auth/login", json={"user": "alice", "password": "x" * 100_000}).status_code == 401


def test_signing_in_again_issues_a_new_session_token(web):
    first = sign_in(web, "alice").cookies["yx_session"]
    web.cookies.clear()
    second = sign_in(web, "alice").cookies["yx_session"]
    assert first != second


def test_a_forged_or_tampered_cookie_is_nobody(web):
    token = sign_in(web, "alice").cookies["yx_session"]
    web.cookies.clear()
    for bad in (token + "x", token[:-3], "yx", "", "A" * 43):
        web.cookies.clear()
        web.cookies.set("yx_session", bad)
        assert web.get("/api/me").status_code == 401


def test_logout_ends_the_session_on_the_server_not_just_in_the_browser(web):
    token = sign_in(web, "alice").cookies["yx_session"]
    assert web.get("/api/me").status_code == 200
    assert web.post("/api/auth/logout").status_code == 200
    web.cookies.clear()
    web.cookies.set("yx_session", token)
    assert web.get("/api/me").status_code == 401  # the old cookie, replayed, is dead


# ── identity and roles come from the account ────────────────────────────────────────────────────────────────────

def test_a_signed_in_person_acts_as_themselves_whatever_the_headers_say(svc, store):
    client = as_user(svc, store, "alice")
    spoof = {"X-Yoraito-User": "carol", "X-Yoraito-Roles": "admin,finance,cfo"}
    created = client.post("/api/expenses", headers=spoof, json={"amount": "40", "currency": "USD", "vendor": "V", "date": "2026-11-10"})
    assert created.status_code == 200 and created.json()["owner"] == "alice"  # not carol


def test_claimed_roles_grant_nothing_so_an_employee_cannot_approve(svc, store):
    alice, bob = as_user(svc, store, "alice"), as_user(svc, store, "bob")
    eid = alice.post("/api/expenses", json={"amount": "40", "currency": "USD", "vendor": "V", "date": "2026-11-10"}).json()["id"]
    assert alice.post(f"/api/expenses/{eid}/submit").json()["status"] == "submitted"
    cheat = alice.post(f"/api/expenses/{eid}/approve", headers={"X-Yoraito-User": "bob", "X-Yoraito-Roles": "manager"})
    assert cheat.status_code == 409  # alice is alice: her own expense, and no manager role on her account
    ok = bob.post(f"/api/expenses/{eid}/approve")
    assert ok.status_code == 200 and ok.json()["approvals"][0]["approver"] == "bob"


def test_payments_and_budgets_need_the_finance_role_on_the_account(svc, store):
    alice, carol = as_user(svc, store, "alice"), as_user(svc, store, "carol")
    assert alice.post("/api/budgets", headers={"X-Yoraito-Roles": "finance"}, json={"period": "2026-11", "amount": "100"}).status_code == 409
    assert carol.post("/api/budgets", json={"period": "2026-11", "amount": "100"}).status_code == 200


def test_a_role_change_applies_on_the_very_next_request(svc, store):
    bob = as_user(svc, store, "bob")
    alice = as_user(svc, store, "alice")
    eid = alice.post("/api/expenses", json={"amount": "40", "currency": "USD", "vendor": "V", "date": "2026-11-10"}).json()["id"]
    alice.post(f"/api/expenses/{eid}/submit")
    store.set_roles("bob", [])  # demoted while signed in
    assert bob.post(f"/api/expenses/{eid}/approve").status_code == 409


def test_disabling_an_account_ends_its_session_immediately(svc, store):
    bob = as_user(svc, store, "bob")
    assert bob.get("/api/me").status_code == 200
    store.set_disabled("bob", True)
    assert bob.get("/api/me").status_code == 401 and bob.get("/api/expenses").status_code == 401


def test_the_current_user_endpoint(svc, store):
    assert as_user(svc, store, "bob").get("/api/me").json()["user"]["roles"] == ["employee", "manager"]


# ── changing the password ───────────────────────────────────────────────────────────────────────────────────────

def test_a_new_account_must_change_its_password_before_doing_anything_else(svc, store):
    admin = as_user(svc, store, "root")
    assert admin.post("/api/users", json={"user_id": "dave", "password": PW2, "roles": []}).status_code == 201
    dave = app_for(svc, store)
    assert sign_in(dave, "dave", PW2).json()["user"]["must_change_password"] is True
    blocked = dave.get("/api/expenses")
    assert blocked.status_code == 403 and blocked.json()["code"] == "password_change_required"
    assert dave.post("/api/expenses", json={}).status_code == 403
    assert dave.get("/api/me").status_code == 200 and dave.get("/api/auth/mode").status_code == 200
    assert dave.post("/api/auth/password", json={"current": PW2, "new": "weak"}).status_code == 422
    assert dave.post("/api/auth/password", json={"current": PW2, "new": "brand new long passphrase"}).status_code == 200
    assert dave.get("/api/expenses").status_code == 200  # free now


def test_the_page_itself_still_loads_while_a_password_change_is_pending(svc, store):
    """Found in a real browser: reloading during a forced change showed raw JSON, because the gate also blocked / and /assets."""
    root = as_user(svc, store, "root")
    root.post("/api/users", json={"user_id": "dave", "password": PW2, "roles": []})
    dave = app_for(svc, store)
    sign_in(dave, "dave", PW2)
    page = dave.get("/")
    assert page.status_code == 200 and "text/html" in page.headers["content-type"]
    assert dave.get("/assets/does-not-exist.js").status_code != 403  # not the password-change refusal
    assert dave.get("/api/expenses").status_code == 403  # while every API call still is held back


def test_changing_your_password_needs_the_current_one_and_ends_your_other_sessions(svc, store):
    here, elsewhere = as_user(svc, store, "alice"), as_user(svc, store, "alice")
    assert here.post("/api/auth/password", json={"current": "not it at all!", "new": PW2}).status_code == 401
    assert here.post("/api/auth/password", json={"current": PW, "new": PW2}).status_code == 200
    assert here.get("/api/me").status_code == 200 and elsewhere.get("/api/me").status_code == 401
    assert app_for(svc, store).post("/api/auth/login", json={"user": "alice", "password": PW}).status_code == 401


# ── managing accounts ───────────────────────────────────────────────────────────────────────────────────────────

def test_only_an_administrator_can_manage_accounts(svc, store):
    for who in ("alice", "bob", "carol"):
        client = as_user(svc, store, who)
        assert client.get("/api/users").status_code == 409
        assert client.post("/api/users", json={"user_id": "x", "password": PW2}).status_code == 409
        assert client.post("/api/users/alice/roles", json={"roles": ["admin"]}).status_code == 409
        assert client.post("/api/users/bob/disable").status_code == 409
        assert client.post("/api/users/bob/password", json={"password": PW2}).status_code == 409
    assert store.get("alice").roles == ("employee",)  # nothing happened


def test_an_administrator_manages_accounts(svc, store):
    root = as_user(svc, store, "root")
    names = [u["user_id"] for u in root.get("/api/users").json()["users"]]
    assert names == ["alice", "bob", "carol", "root"]
    assert all(set(u) == PUBLIC_FIELDS for u in root.get("/api/users").json()["users"])
    made = root.post("/api/users", json={"user_id": "Erin", "password": PW2, "roles": ["manager"], "display_name": "Erin E."})
    assert made.status_code == 201 and made.json()["user"]["user_id"] == "erin" and made.json()["user"]["must_change_password"] is True
    assert root.post("/api/users", json={"user_id": "erin", "password": PW2}).status_code == 409
    assert root.post("/api/users", json={"user_id": "x y", "password": PW2}).status_code == 422
    assert root.post("/api/users", json={"user_id": "frank", "password": "short"}).status_code == 422
    assert root.post("/api/users", json={"user_id": "frank", "password": PW2, "roles": ["wizard"]}).status_code == 422
    assert root.post("/api/users/erin/roles", json={"roles": ["finance"]}).json()["user"]["roles"] == ["employee", "finance"]
    assert root.post("/api/users/ghost/roles", json={"roles": []}).status_code == 404
    assert root.post("/api/users/erin/disable").json()["user"]["disabled"] is True
    assert root.post("/api/users/erin/enable").json()["user"]["disabled"] is False


def test_the_last_administrator_is_protected_over_http(svc, store):
    root = as_user(svc, store, "root")
    assert root.post("/api/users/root/disable").status_code == 409
    assert root.post("/api/users/root/roles", json={"roles": ["finance"]}).status_code == 409
    assert store.get("root").roles == ("employee", "admin") and not store.get("root").disabled


def test_an_admin_reset_ends_the_session_and_forces_a_change(svc, store):
    root, alice = as_user(svc, store, "root"), as_user(svc, store, "alice")
    assert root.post("/api/users/alice/password", json={"password": PW2}).status_code == 200
    assert alice.get("/api/me").status_code == 401
    again = app_for(svc, store)
    assert sign_in(again, "alice", PW2).json()["user"]["must_change_password"] is True


def test_an_admin_can_unlock_a_locked_account(svc, store):
    root, victim = as_user(svc, store, "root"), app_for(svc, store)
    for _ in range(5):
        victim.post("/api/auth/login", json={"user": "bob", "password": "wrong password here"})
    assert victim.post("/api/auth/login", json={"user": "bob", "password": PW}).status_code == 429
    assert root.post("/api/users/bob/unlock").status_code == 200
    assert victim.post("/api/auth/login", json={"user": "bob", "password": PW}).status_code == 200
    assert root.post("/api/users/ghost/unlock").status_code == 404


# ── the audit trail ─────────────────────────────────────────────────────────────────────────────────────────────

def test_account_events_are_in_the_audit_log_and_it_holds_no_credential(svc, store, tmp_path):
    root = as_user(svc, store, "root")
    root.post("/api/users", json={"user_id": "erin", "password": PW2, "roles": ["manager"]})
    root.post("/api/users/erin/roles", json={"roles": ["finance"]})
    root.post("/api/users/erin/disable")
    root.post("/api/users/alice/password", json={"password": "another long passphrase"})
    root.post("/api/auth/logout")
    events = svc.log.read()
    kinds = [e["type"] for e in events if e["expense_id"].startswith("user:")]
    for wanted in ("auth.login", "user.created", "user.roles_changed", "user.disabled", "user.password_reset", "auth.logout"):
        assert wanted in kinds, wanted
    created = next(e for e in events if e["type"] == "user.created" and e["expense_id"] == "user:erin")
    assert created["actor"] == "root" and created["payload"] == {"roles": ["employee", "manager"]}
    raw = svc.log.path.read_text()
    assert PW not in raw and PW2 not in raw and "another long passphrase" not in raw and "scrypt" not in raw
    assert svc.log.verify() == (True, None)


def test_account_events_do_not_disturb_expenses_activity_or_reports(svc, store):
    root = as_user(svc, store, "root")
    root.post("/api/users", json={"user_id": "erin", "password": PW2})
    alice = as_user(svc, store, "alice")
    alice.post("/api/expenses", json={"amount": "40", "currency": "USD", "vendor": "V", "date": "2026-11-10"})
    assert len(alice.get("/api/expenses").json()) == 1 and alice.get("/api/activity").status_code == 200


# ── load and startup ────────────────────────────────────────────────────────────────────────────────────────────

def test_a_stampede_of_logins_cannot_run_unbounded_password_hashes(svc, store, monkeypatch):
    client = app_for(svc, store)
    monkeypatch.setattr(auth_web, "HASH_WAIT", 0.2)
    held = [auth_web.HASH_SLOTS.acquire() for _ in range(4)]  # every slot busy
    try:
        r = client.post("/api/auth/login", json={"user": "alice", "password": PW})
        assert r.status_code == 503 and r.json()["code"] == "busy"
    finally:
        for _ in held:
            auth_web.HASH_SLOTS.release()
    assert client.post("/api/auth/login", json={"user": "alice", "password": PW}).status_code == 200


def test_concurrent_requests_each_see_their_own_identity(svc, store):
    clients = {w: as_user(svc, store, w) for w in ("alice", "bob", "carol")}
    seen, errors = [], []

    def hit(who):
        try:
            for _ in range(10):
                seen.append((who, clients[who].get("/api/me").json()["user"]["user_id"]))
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=hit, args=(w,)) for w in clients for _ in range(3)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert errors == [] and len(seen) == 90 and all(who == got for who, got in seen)


def test_users_mode_will_not_start_without_an_administrator(svc, tmp_path):
    empty = UserStore(tmp_path / "empty", b"p")
    empty.create("alice", PW, [])
    with pytest.raises(SystemExit, match="no administrator yet"):
        create_app(svc, port=8787, users=empty)
    empty.create("root", PW, ["admin"])
    assert create_app(svc, port=8787, users=empty) is not None


def test_a_bad_auth_mode_stops_startup(svc, monkeypatch):
    monkeypatch.setenv("YORAITO_EXPENSES_AUTH", "magic")
    with pytest.raises(SystemExit, match="headers or users"):
        create_app(svc, guard=False)


def test_the_auth_mode_environment_variable_turns_users_mode_on(svc, monkeypatch, tmp_path):
    monkeypatch.setenv("YORAITO_EXPENSES_AUTH", "users")
    monkeypatch.setenv("YORAITO_EXPENSES_KEY", "k" * 32)
    monkeypatch.setenv("YORAITO_EXPENSES_HOME", str(tmp_path / "home"))
    client = TestClient(create_app(svc, guard=False))
    assert client.get("/api/auth/mode").json() == {"mode": "users"}
    assert client.get("/api/me").status_code == 401


# ── reaching it by a real name ──────────────────────────────────────────────────────────────────────────────────

def test_allowed_hosts_are_validated():
    assert daemon.allowed_hosts({}) == []
    ok = {"YORAITO_EXPENSES_ALLOWED_HOSTS": " Expenses.Example.com , localhost:8800", "YORAITO_EXPENSES_COOKIE_SECURE": "1"}
    assert daemon.allowed_hosts(ok) == ["expenses.example.com", "localhost:8800"]
    for bad in ("*.example.com", "https://x.example.com", "x.example.com/path", "a b", "-x", "x:99999999"):
        with pytest.raises(SystemExit, match="not a host name"):
            daemon.allowed_hosts({"YORAITO_EXPENSES_ALLOWED_HOSTS": bad, "YORAITO_EXPENSES_COOKIE_SECURE": "1"})


def test_a_real_host_name_needs_secure_cookies(svc):
    with pytest.raises(SystemExit, match="COOKIE_SECURE"):
        daemon.allowed_hosts({"YORAITO_EXPENSES_ALLOWED_HOSTS": "expenses.example.com"})
    assert daemon.allowed_hosts({"YORAITO_EXPENSES_ALLOWED_HOSTS": "localhost:8800"}) == ["localhost:8800"]  # loopback needs nothing


def test_an_allowed_host_works_and_others_do_not(svc, store, monkeypatch):
    monkeypatch.setenv("YORAITO_EXPENSES_ALLOWED_HOSTS", "expenses.example.com")
    monkeypatch.setenv("YORAITO_EXPENSES_COOKIE_SECURE", "1")
    behind = TestClient(create_app(svc, port=8787, users=store), base_url="https://expenses.example.com")
    assert behind.get("/api/health").status_code == 200
    login = behind.post("/api/auth/login", headers={"Origin": "https://expenses.example.com"}, json={"user": "alice", "password": PW})
    assert login.status_code == 200 and "secure" in login.headers["set-cookie"].lower()
    assert behind.get("/api/me").status_code == 200
    assert behind.post("/api/auth/login", headers={"Origin": "https://evil.example"}, json={"user": "alice", "password": PW}).status_code == 403
    other = TestClient(create_app(svc, port=8787, users=store), base_url="https://attacker.example.com")
    assert other.get("/api/health").status_code == 403
