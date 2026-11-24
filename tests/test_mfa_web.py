import json

import pytest
from fastapi.testclient import TestClient
from yoraito_core.crypto import EnvelopeCipher, StaticKeyProvider

from yoraito_expenses import totp, users
from yoraito_expenses.daemon import create_app, mfa_required_roles
from yoraito_expenses.users import UserStore

PW = "correct horse battery staple"
PW2 = "a different long passphrase!"
BASE = "http://127.0.0.1:8787"


@pytest.fixture(autouse=True)
def cheap_scrypt(monkeypatch):
    monkeypatch.setattr(users, "SCRYPT", {"n": 2 ** 4, "r": 8, "p": 1, "dklen": 32})


class Clock:
    def __init__(self, now=1_700_000_010.0):
        self.now = now

    def __call__(self):
        return self.now

    def advance(self, seconds=30):
        self.now += seconds


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def world(svc, tmp_path, clock):
    store = UserStore(tmp_path / "auth", b"p", clock=clock, cipher=EnvelopeCipher(StaticKeyProvider({"k": b"k" * 32}, "k")),
                      mfa_required_roles=["admin", "finance"],
                      audit=lambda kind, subject, actor, payload: svc.log.append(kind, f"user:{subject}", actor, payload))
    for name, roles in (("root", ["admin"]), ("carol", ["finance"]), ("alice", []), ("bob", ["manager"])):
        store.create(name, PW, roles, must_change=False)
    app = create_app(svc, port=8787, users=store)

    def client():
        return TestClient(app, base_url=BASE)

    return svc, store, client, clock


def login(c, who, password=PW):
    return c.post("/api/auth/login", json={"user": who, "password": password})


def code(secret_b32, clock, offset=0):
    return totp.hotp(totp.from_base32(secret_b32), totp.step_at(clock()) + offset)


def enrol(c, clock):
    """Enrol the signed-in client; returns (secret, recovery codes)."""
    setup = c.post("/api/auth/mfa/setup")
    assert setup.status_code == 200, setup.text
    secret = setup.json()["secret"]
    enabled = c.post("/api/auth/mfa/enable", json={"code": code(secret, clock)})
    assert enabled.status_code == 200, enabled.text
    return secret, enabled.json()["recovery_codes"]


def sign_in_with_code(client, who, secret, clock, **kw):
    first = login(client, who)
    assert first.status_code == 200 and first.json()["mfa_required"] is True
    return client.post("/api/auth/mfa", json={"challenge": first.json()["challenge"], "code": code(secret, clock, **kw)})


@pytest.fixture
def alice_with_mfa(world):
    svc, store, client, clock = world
    c = client()
    login(c, "alice")
    secret, codes = enrol(c, clock)
    clock.advance()
    return svc, store, client, clock, secret, codes


# ── enrolling over HTTP ─────────────────────────────────────────────────────────────────────────────────────────

def test_enrolling_gives_a_secret_and_recovery_codes_once_and_turns_it_on(world):
    svc, store, client, clock = world
    c = client()
    login(c, "alice")
    assert c.get("/api/me").json()["user"]["mfa_enabled"] is False
    setup = c.post("/api/auth/mfa/setup").json()
    assert setup["uri"].startswith("otpauth://totp/") and setup["secret"] in setup["uri"] and setup["issuer"] == "Yoraito Expenses"
    assert c.post("/api/auth/mfa/enable", json={"code": "000000"}).status_code == 401
    ok = c.post("/api/auth/mfa/enable", json={"code": code(setup["secret"], clock)})
    assert ok.status_code == 200 and len(ok.json()["recovery_codes"]) == 10
    me = c.get("/api/me").json()["user"]
    assert me["mfa_enabled"] is True and me["recovery_codes_remaining"] == 10
    assert setup["secret"] not in json.dumps(me) and c.post("/api/auth/mfa/setup").status_code == 409  # not shown again; not restartable


def test_enrolling_needs_a_session(world):
    _, _, client, _ = world
    anon = client()
    assert anon.post("/api/auth/mfa/setup").status_code == 401
    assert anon.post("/api/auth/mfa/enable", json={"code": "123456"}).status_code == 401
    assert anon.post("/api/auth/mfa/disable", json={}).status_code == 401
    assert anon.post("/api/auth/mfa/recovery", json={}).status_code == 401


# ── signing in in two steps ─────────────────────────────────────────────────────────────────────────────────────

def test_the_password_alone_earns_a_challenge_never_a_session(alice_with_mfa):
    _, _, client, clock, secret, _ = alice_with_mfa
    c = client()
    first = login(c, "alice")
    assert first.status_code == 200 and first.json()["mfa_required"] is True and len(first.json()["challenge"]) >= 40
    assert "set-cookie" not in first.headers and "user" not in first.json()  # no session, no cookie, no account details
    assert c.get("/api/me").status_code == 401 and c.get("/api/expenses").status_code == 401


def test_a_wrong_password_reveals_nothing_about_whether_two_factor_is_on(alice_with_mfa):
    _, _, client, _, _, _ = alice_with_mfa
    c = client()
    with_mfa = login(c, "alice", "wrong password here")
    without = login(c, "bob", "wrong password here")
    unknown = login(c, "ghost", "wrong password here")
    assert {(r.status_code, json.dumps(r.json(), sort_keys=True)) for r in (with_mfa, without, unknown)} == \
        {(401, '{"code": "invalid_credentials", "error": "That user name and password do not match."}')}


def test_the_right_code_completes_the_sign_in_with_a_locked_down_cookie(alice_with_mfa):
    _, _, client, clock, secret, _ = alice_with_mfa
    c = client()
    done = sign_in_with_code(c, "alice", secret, clock)
    assert done.status_code == 200 and done.json()["user"]["user_id"] == "alice"
    cookie = done.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie
    assert c.get("/api/me").status_code == 200


def test_a_wrong_code_refuses_and_a_forged_challenge_is_nothing(alice_with_mfa):
    _, _, client, clock, secret, _ = alice_with_mfa
    c = client()
    first = login(c, "alice").json()
    bad = c.post("/api/auth/mfa", json={"challenge": first["challenge"], "code": "000000"})
    assert bad.status_code == 401 and bad.json()["code"] == "invalid_code" and "set-cookie" not in bad.headers
    for forged in ("", "nope", first["challenge"] + "x", "A" * 43):
        r = c.post("/api/auth/mfa", json={"challenge": forged, "code": code(secret, clock)})
        assert r.status_code == 401 and r.json()["code"] == "challenge_expired"
    assert c.post("/api/auth/mfa", json={}).status_code == 401
    assert c.post("/api/auth/mfa", json={"challenge": 5, "code": ["x"]}).status_code == 401


def test_a_used_code_cannot_sign_anyone_in_again(alice_with_mfa):
    _, _, client, clock, secret, _ = alice_with_mfa
    assert sign_in_with_code(client(), "alice", secret, clock).status_code == 200
    replay = sign_in_with_code(client(), "alice", secret, clock)  # same 30-second step, same code
    assert replay.status_code == 401 and replay.json()["code"] == "invalid_code"
    clock.advance()
    assert sign_in_with_code(client(), "alice", secret, clock).status_code == 200


def test_guessing_codes_locks_the_name(alice_with_mfa):
    _, _, client, clock, secret, _ = alice_with_mfa
    c = client()
    statuses = []
    for _ in range(6):
        first = login(c, "alice")
        if first.status_code != 200:
            statuses.append(first.status_code)
            break
        statuses.append(c.post("/api/auth/mfa", json={"challenge": first.json()["challenge"], "code": "000000"}).status_code)
    assert statuses[:4] == [401, 401, 401, 401] and 429 in statuses
    assert login(c, "alice").status_code == 429  # even the right password waits now


def test_a_session_cookie_is_not_a_challenge_and_a_challenge_is_not_a_session(alice_with_mfa):
    _, _, client, clock, secret, _ = alice_with_mfa
    c = client()
    challenge = login(c, "alice").json()["challenge"]
    c.cookies.set("yx_session", challenge)
    assert c.get("/api/me").status_code == 401  # the challenge is no session
    done = sign_in_with_code(client(), "alice", secret, clock)
    token = done.cookies["yx_session"]
    other = client()
    assert other.post("/api/auth/mfa", json={"challenge": token, "code": code(secret, clock, 1)}).status_code == 401  # nor the reverse


# ── recovery codes ──────────────────────────────────────────────────────────────────────────────────────────────

def test_a_recovery_code_signs_in_once_and_the_count_goes_down(alice_with_mfa):
    _, _, client, clock, secret, codes = alice_with_mfa
    c = client()
    challenge = login(c, "alice").json()["challenge"]
    done = c.post("/api/auth/mfa", json={"challenge": challenge, "code": codes[0]})
    assert done.status_code == 200 and c.get("/api/me").json()["user"]["recovery_codes_remaining"] == 9
    again = client()
    challenge = login(again, "alice").json()["challenge"]
    assert again.post("/api/auth/mfa", json={"challenge": challenge, "code": codes[0]}).status_code == 401


def test_new_recovery_codes_need_the_password_and_a_code_and_retire_the_old(alice_with_mfa):
    _, _, client, clock, secret, old = alice_with_mfa
    c = client()
    sign_in_with_code(c, "alice", secret, clock)
    clock.advance()
    assert c.post("/api/auth/mfa/recovery", json={"password": "not the password!", "code": code(secret, clock)}).status_code == 401
    assert c.post("/api/auth/mfa/recovery", json={"password": PW, "code": "000000"}).status_code == 401
    fresh = c.post("/api/auth/mfa/recovery", json={"password": PW, "code": code(secret, clock)})
    assert fresh.status_code == 200 and not set(fresh.json()["recovery_codes"]) & set(old)
    other = client()
    challenge = login(other, "alice").json()["challenge"]
    assert other.post("/api/auth/mfa", json={"challenge": challenge, "code": old[0]}).status_code == 401


# ── roles that must use it ──────────────────────────────────────────────────────────────────────────────────────

def test_a_role_that_requires_it_can_do_nothing_but_enrol_until_it_has(world):
    svc, store, client, clock = world
    c = client()
    assert login(c, "carol").status_code == 200  # finance: signed in with the password...
    held = c.get("/api/expenses")
    assert held.status_code == 403 and held.json()["code"] == "mfa_enrolment_required"
    assert c.post("/api/expenses", json={}).status_code == 403 and c.get("/api/exports/expenses.csv").status_code == 403
    for allowed in ("/api/me", "/api/auth/mode"):
        assert c.get(allowed).status_code == 200
    assert c.get("/").status_code == 200  # the page itself still loads, so the enrolment screen can show
    secret, codes = enrol(c, clock)  # ...and enrolling is allowed, and frees them
    assert c.get("/api/expenses").status_code == 200 and len(codes) == 10
    assert c.post("/api/auth/logout").status_code == 200


def test_people_whose_role_does_not_require_it_are_not_held(world):
    _, _, client, _ = world
    c = client()
    login(c, "alice")
    assert c.get("/api/expenses").status_code == 200


def test_a_new_account_with_a_required_role_changes_its_password_first_then_enrols(world):
    svc, store, client, clock = world
    root = client()
    assert login(root, "root").status_code == 200
    enrol(root, clock)
    clock.advance()
    made = root.post("/api/users", json={"user_id": "dana", "password": PW2, "roles": ["finance"]})
    assert made.status_code == 201
    dana = client()
    assert login(dana, "dana", PW2).status_code == 200
    assert dana.get("/api/expenses").json()["code"] == "password_change_required"  # password first
    assert dana.post("/api/auth/password", json={"current": PW2, "new": "a fresh passphrase for the new hire"}).status_code == 200
    assert dana.get("/api/expenses").json()["code"] == "mfa_enrolment_required"  # then two-factor
    enrol(dana, clock)
    assert dana.get("/api/expenses").status_code == 200


def test_a_role_that_requires_it_cannot_turn_it_off_but_others_can(world):
    svc, store, client, clock = world
    carol = client()
    login(carol, "carol")
    secret, _ = enrol(carol, clock)
    clock.advance()
    refused = carol.post("/api/auth/mfa/disable", json={"password": PW, "code": code(secret, clock)})
    assert refused.status_code == 409 and refused.json()["code"] == "mfa_required"
    alice = client()
    login(alice, "alice")
    a_secret, _ = enrol(alice, clock)
    clock.advance()
    assert alice.post("/api/auth/mfa/disable", json={"password": "not the password!", "code": code(a_secret, clock)}).status_code == 401
    off = alice.post("/api/auth/mfa/disable", json={"password": PW, "code": code(a_secret, clock)})
    assert off.status_code == 200 and off.json()["user"]["mfa_enabled"] is False
    assert login(client(), "alice").json()["user"]["user_id"] == "alice"  # back to the password alone


def test_the_required_roles_setting_is_validated_and_defaults_to_the_roles_that_pay():
    assert mfa_required_roles({}) == ["admin", "finance", "cfo"]
    assert mfa_required_roles({"YORAITO_EXPENSES_MFA_REQUIRED_ROLES": ""}) == []
    assert mfa_required_roles({"YORAITO_EXPENSES_MFA_REQUIRED_ROLES": " Manager , admin "}) == ["manager", "admin"]
    with pytest.raises(SystemExit, match="unknown role"):
        mfa_required_roles({"YORAITO_EXPENSES_MFA_REQUIRED_ROLES": "admin,wizard"})


# ── administrators ──────────────────────────────────────────────────────────────────────────────────────────────

def test_an_admin_can_reset_a_lost_phone_and_nobody_else_can(alice_with_mfa):
    svc, store, client, clock, secret, _ = alice_with_mfa
    alice = client()
    sign_in_with_code(alice, "alice", secret, clock)
    root = client()
    login(root, "root")
    enrol(root, clock)
    clock.advance()
    assert alice.post("/api/users/alice/mfa/reset").status_code == 409  # an employee cannot
    assert root.post("/api/users/ghost/mfa/reset").status_code == 404
    reset = root.post("/api/users/alice/mfa/reset")
    assert reset.status_code == 200 and reset.json()["user"]["mfa_enabled"] is False
    assert alice.get("/api/me").status_code == 401  # her session ended
    assert login(client(), "alice").json()["user"]["user_id"] == "alice"  # the password alone now
    resets = [e for e in svc.log.read() if e["type"] == "user.mfa_reset"]
    assert resets and resets[-1]["actor"] == "root" and resets[-1]["expense_id"] == "user:alice"


# ── what is recorded ────────────────────────────────────────────────────────────────────────────────────────────

def test_the_audit_log_and_account_file_never_hold_a_secret_a_code_or_a_recovery_code(alice_with_mfa, tmp_path):
    svc, store, client, clock, secret, codes = alice_with_mfa
    c = client()
    challenge = login(c, "alice").json()["challenge"]
    c.post("/api/auth/mfa", json={"challenge": challenge, "code": codes[0]})
    kinds = [e["type"] for e in svc.log.read() if e["expense_id"].startswith("user:")]
    for wanted in ("user.mfa_enabled", "auth.recovery_used", "auth.login"):
        assert wanted in kinds, wanted
    methods = [e["payload"].get("method") for e in svc.log.read() if e["type"] == "auth.login" and e["expense_id"] == "user:alice"]
    assert "password+recovery" in methods
    everything = svc.log.path.read_text() + (tmp_path / "auth" / "users.json").read_text() + (tmp_path / "auth" / "sessions.json").read_text()
    assert secret not in everything and totp.from_base32(secret).hex() not in everything
    assert not any(code_.replace("-", "") in everything.replace("-", "") for code_ in codes)
    assert svc.log.verify() == (True, None)


def test_headers_mode_is_untouched_by_all_of_this(svc):
    plain = TestClient(create_app(svc, guard=False))
    assert plain.get("/api/auth/mode").json() == {"mode": "headers"}
    assert plain.post("/api/auth/mfa", json={}).status_code in (404, 405)  # the endpoints do not even exist there
