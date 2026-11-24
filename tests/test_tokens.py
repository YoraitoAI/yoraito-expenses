"""Personal access tokens: scoped, expiring, revocable, never able to manage credentials, and never stored in the clear."""

import json

import pytest
from fastapi.testclient import TestClient

from yoraito_expenses import tokens, users
from yoraito_expenses.daemon import create_app
from yoraito_expenses.users import AuthError, UserStore

PW = "correct horse battery staple"


@pytest.fixture(autouse=True)
def cheap_scrypt(monkeypatch):
    monkeypatch.setattr(users, "SCRYPT", {"n": 2 ** 4, "r": 8, "p": 1, "dklen": 32})


class Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def store(tmp_path, clock):
    events = []
    s = UserStore(tmp_path / "auth", b"pepper", clock, audit=lambda *a: events.append(a), mfa_required_roles=("finance",))
    s.events = events
    for name, roles in (("root", ["admin"]), ("alice", []), ("erin", []), ("carol", ["finance"])):
        s.create(name, PW, roles, must_change=False)
    return s


# ── the store ──

def test_a_token_resolves_to_its_owner_and_is_never_stored_in_the_clear(store, tmp_path):
    secret, rec = store.create_token("alice", "Claude", "propose")
    assert secret.startswith("yxp_") and rec["scope"] == "propose" and rec["id"].startswith("tok_")
    user, found = store.resolve_token(secret)
    assert user.user_id == "alice" and found["id"] == rec["id"]
    assert secret not in (tmp_path / "auth" / "tokens.json").read_text()
    assert store.resolve_token(secret + "x") is None and store.resolve_token("") is None and store.resolve_token(None) is None
    assert store.resolve_token("yxp_" + "a" * 43) is None


def test_a_session_token_is_not_an_access_token_and_the_reverse(store):
    session = store.open_session("alice")
    assert store.resolve_token(session) is None and store.resolve_token("yxp_" + session) is None
    secret, _ = store.create_token("alice", "x", "read")
    assert store.resolve(secret) is None


def test_expiry_defaults_limits_and_names(store, clock):
    secret, rec = store.create_token("alice", "  my   script  ", "read", 1)
    assert rec["name"] == "my script"
    assert store.resolve_token(secret) is not None
    clock.now += 86400 + 1
    assert store.resolve_token(secret) is None                                  # expired
    assert store.create_token("alice", "d", "read")[1]["expires"] - clock.now == pytest.approx(tokens.DEFAULT_DAYS * 86400)
    for args, word in [(("", "read", 5), "name"), (("n", "root", 5), "scope"), (("n", "read", 0), "between"), (("n", "read", 400), "between")]:
        with pytest.raises(AuthError, match=word):
            store.create_token("alice", args[0], args[1], args[2])


def test_at_most_ten_live_tokens_per_person(store):
    for i in range(tokens.MAX_TOKENS):
        store.create_token("alice", f"t{i}", "read")
    with pytest.raises(AuthError, match="already have"):
        store.create_token("alice", "one too many", "read")
    store.create_token("erin", "someone else is unaffected", "read")


def test_full_access_is_refused_where_a_role_requires_two_factor(store):
    with pytest.raises(AuthError, match="two-factor"):
        store.create_token("carol", "x", "full")
    assert store.create_token("carol", "x", "propose")[1]["scope"] == "propose"
    assert store.create_token("alice", "x", "full")[1]["scope"] == "full"


def test_a_disabled_account_or_a_changed_role_takes_effect_at_once(store):
    secret, _ = store.create_token("alice", "x", "read")
    store.set_roles("alice", ["manager"])
    assert "manager" in store.resolve_token(secret)[0].roles                    # read as it is now, not as it was
    store.set_disabled("alice", True)
    assert store.resolve_token(secret) is None


@pytest.mark.parametrize("how", ["password_reset", "password_change", "disabled", "mfa_reset"])
def test_credential_changes_end_every_token(store, how):
    secrets_ = [store.create_token("alice", f"t{i}", "read")[0] for i in range(3)]
    other, _ = store.create_token("erin", "keeps working", "read")
    if how == "password_reset":
        store.reset_password("alice", "another long passphrase here", by="root")
    elif how == "password_change":
        store.change_password("alice", PW, "another long passphrase here")
    elif how == "disabled":
        store.set_disabled("alice", True)
    else:
        store.mfa_reset("alice")
    assert [store.resolve_token(s) for s in secrets_] == [None, None, None]
    assert store.resolve_token(other) is not None


def test_one_person_cannot_revoke_anothers_token_and_revoking_works(store):
    secret, rec = store.create_token("alice", "x", "read")
    assert store.tokens.revoke("erin", rec["id"], "erin") is False
    assert store.resolve_token(secret) is not None
    assert store.tokens.revoke("alice", rec["id"], "alice") is True
    assert store.resolve_token(secret) is None


def test_last_used_is_recorded_without_writing_on_every_request(store, clock):
    secret, rec = store.create_token("alice", "x", "read")
    assert store.tokens.list("alice")[0]["last_used"] is None
    store.resolve_token(secret)
    first = store.tokens.list("alice")[0]["last_used"]
    assert first == clock.now
    clock.now += 10
    store.resolve_token(secret)
    assert store.tokens.list("alice")[0]["last_used"] == first                  # within a minute: not rewritten
    clock.now += 100
    store.resolve_token(secret)
    assert store.tokens.list("alice")[0]["last_used"] == clock.now


def test_the_audit_trail_names_the_token_but_never_the_secret(store):
    secret, rec = store.create_token("alice", "Claude", "propose")
    store.tokens.revoke("alice", rec["id"], "alice")
    kinds = [(e[0], e[2]) for e in store.events if e[0].startswith("token.")]
    assert kinds == [("token.created", "alice"), ("token.revoked", "alice")]
    assert secret not in json.dumps(store.events)


# ── what a token may do ──

@pytest.mark.parametrize("scope,method,path,ok", [
    ("read", "GET", "/api/expenses", True), ("read", "POST", "/api/expenses", False), ("read", "POST", "/api/proposals", False),
    ("propose", "GET", "/api/expenses", True), ("propose", "POST", "/api/proposals", True), ("propose", "POST", "/api/expenses", False),
    ("propose", "POST", "/api/proposals/p1/approve", False), ("full", "POST", "/api/expenses", True),
    ("full", "POST", "/api/expenses/1/submit", True),
    ("full", "POST", "/api/auth/tokens", False), ("full", "GET", "/api/auth/tokens", False), ("full", "POST", "/api/auth/password", False),
    ("full", "POST", "/api/auth/mfa/disable", False), ("full", "POST", "/api/users", False), ("full", "POST", "/api/users/bob/roles", False),
    ("full", "GET", "/api/users", True), ("full", "GET", "/api/auth/mode", True), ("read", "GET", "/api/me", True),
])
def test_scope_table(scope, method, path, ok):
    assert tokens.allows(scope, method, path) is ok


# ── through the API ──

@pytest.fixture
def world(svc, store):
    app = create_app(svc, port=8787, users=store)

    def session(who):
        c = TestClient(app, base_url="http://127.0.0.1:8787")
        assert c.post("/api/auth/login", json={"user": who, "password": PW}).status_code in (200, 202)
        return c

    def bearer(secret):
        return TestClient(app, base_url="http://127.0.0.1:8787", headers={"Authorization": f"Bearer {secret}"})

    return svc, store, session, bearer


def issue(session, scope, who="alice", **kw):
    r = session(who).post("/api/auth/tokens", json={"name": "t", "scope": scope, **kw})
    assert r.status_code == 200, r.text
    return r.json()["token"]


def expense(c, vendor="Cafe"):
    return c.post("/api/expenses", json={"amount": "10.00", "currency": "USD", "vendor": vendor, "date": "2026-11-10"})


def test_a_token_acts_as_its_owner_with_their_scoping(world):
    svc, store, session, bearer = world
    alice, erin = session("alice"), session("erin")
    assert expense(alice, "Alice only").status_code == 200 and expense(erin, "Erin only").status_code == 200
    token = issue(session, "read")
    t = bearer(token)
    assert t.get("/api/me").json()["user"]["user_id"] == "alice"
    assert [e["vendor"] for e in t.get("/api/expenses").json()] == ["Alice only"]    # her own, exactly as on the web


def test_a_read_token_cannot_change_anything(world):
    _, _, session, bearer = world
    t = bearer(issue(session, "read"))
    r = expense(t)
    assert r.status_code == 403 and r.json()["code"] == "token_scope"


def test_a_propose_token_can_only_record_a_proposal(world):
    svc, _, session, bearer = world
    t = bearer(issue(session, "propose"))
    assert expense(t).status_code == 403
    r = t.post("/api/proposals", json={"action": "create_expense", "summary": "lunch",
                                        "payload": {"amount": "12.00", "currency": "USD", "vendor": "Cafe", "date": "2026-11-10"}})
    assert r.status_code == 200 and r.json()["on_behalf_of"] == "alice" and r.json()["status"] == "pending"
    assert svc.all() == {}                                                          # nothing was created
    assert t.post(f"/api/proposals/{r.json()['proposal_id']}/approve").status_code == 403   # and it cannot approve its own


def test_a_full_token_can_work_but_never_manage_credentials_or_accounts(world):
    _, _, session, bearer = world
    t = bearer(issue(session, "full"))
    assert expense(t).status_code == 200
    for method, path, body in [("post", "/api/auth/tokens", {"name": "n", "scope": "read"}), ("get", "/api/auth/tokens", None),
                               ("post", "/api/auth/password", {"current": PW, "new": "another long passphrase"}),
                               ("post", "/api/auth/mfa/setup", None)]:
        r = getattr(t, method)(path, **({"json": body} if body is not None else {}))
        assert r.status_code == 403 and r.json()["code"] == "token_scope", path
    admin = bearer(issue(session, "full", who="root"))
    assert admin.get("/api/users").status_code == 200                               # looking is fine
    assert admin.post("/api/users", json={"user": "mallory", "password": PW}).status_code == 403
    assert admin.post("/api/users/alice/roles", json={"roles": ["admin"]}).status_code == 403
    assert store_user(world, "mallory") is None


def store_user(world, name):
    return world[1].get(name)


def test_a_bad_expired_or_revoked_token_is_a_401_and_a_cookie_does_not_rescue_it(world, clock):
    _, store, session, bearer = world
    assert bearer("yxp_" + "z" * 43).get("/api/expenses").status_code == 401
    assert bearer("not-even-a-token").get("/api/expenses").status_code == 401
    alice = session("alice")
    alice.headers["Authorization"] = "Bearer yxp_" + "z" * 43      # a good cookie plus a bad token: the token decides
    assert alice.get("/api/expenses").status_code == 401
    token = issue(session, "read")
    listing = session("alice").get("/api/auth/tokens").json()["tokens"]
    assert bearer(token).get("/api/expenses").status_code == 200
    assert session("alice").post(f"/api/auth/tokens/{listing[0]['id']}/revoke").status_code == 200
    assert bearer(token).get("/api/expenses").status_code == 401
    token2 = issue(session, "read", days=1)
    clock.now += 2 * 86400
    assert bearer(token2).get("/api/expenses").status_code == 401


def test_a_disabled_account_loses_its_tokens_immediately(world):
    _, store, session, bearer = world
    token = issue(session, "read")
    assert bearer(token).get("/api/expenses").status_code == 200
    store.set_disabled("alice", True)
    assert bearer(token).get("/api/expenses").status_code == 401


def test_listing_never_shows_a_secret_and_one_person_cannot_see_or_revoke_anothers(world):
    _, _, session, bearer = world
    token = issue(session, "read")
    mine = session("alice").get("/api/auth/tokens")
    assert token not in mine.text and mine.json()["tokens"][0]["scope"] == "read" and mine.json()["full_allowed"] is True
    assert session("erin").get("/api/auth/tokens").json()["tokens"] == []
    tid = mine.json()["tokens"][0]["id"]
    assert session("erin").post(f"/api/auth/tokens/{tid}/revoke").status_code == 404
    assert bearer(token).get("/api/expenses").status_code == 200


def test_creation_is_validated_and_a_two_factor_role_cannot_have_a_full_token(world):
    _, _, session, _ = world
    alice = session("alice")
    assert alice.post("/api/auth/tokens", json={"name": "", "scope": "read"}).status_code == 422
    assert alice.post("/api/auth/tokens", json={"name": "n", "scope": "root"}).status_code == 422
    assert alice.post("/api/auth/tokens", json={"name": "n", "scope": "read", "days": "soon"}).status_code == 422
    carol = session("carol")  # finance must enrol in two-factor before anything else, tokens included
    held = carol.get("/api/auth/tokens")
    assert held.status_code == 403 and held.json()["code"] == "mfa_enrolment_required"


# ── the second lines of defence, tested on their own ──

def test_a_disabled_account_is_refused_even_when_disabled_behind_the_stores_back(store):
    """The CLI or a file edit can disable an account without going through set_disabled (which also revokes the tokens)."""
    secret, _ = store.create_token("alice", "x", "read")
    store._mutate_users(lambda d: d["users"]["alice"].update(disabled=True))
    assert store.resolve_token(secret) is None


def test_access_tokens_and_sessions_are_hashed_in_separate_domains(store):
    assert store._token_digest("same") != store._digest("same")


def test_account_endpoints_do_not_accept_a_token_unless_they_ask_to(store):
    from fastapi import HTTPException
    from starlette.requests import Request

    from yoraito_expenses import auth_web

    secret, _ = store.create_token("alice", "x", "read")
    request = Request({"type": "http", "method": "GET", "path": "/api/me", "headers": [(b"authorization", f"Bearer {secret}".encode())]})
    with pytest.raises(HTTPException) as refused:
        auth_web.me(request, store)
    assert refused.value.status_code == 401
    assert auth_web.me(request, store, allow_token=True).user_id == "alice"
