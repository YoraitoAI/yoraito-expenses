"""Password reset by email: a one-time, short-lived link to a fixed address; the same answer for everyone; no way around two-factor."""

import types

import pytest
from fastapi.testclient import TestClient

from yoraito_expenses import auth_web, notify_email, resets, users
from yoraito_expenses.daemon import create_app
from yoraito_expenses.notify_email import Mailer, SmtpConfig
from yoraito_expenses.users import AuthError, UserStore

PW = "correct horse battery staple"
NEW = "purple monkey dishwasher lamp"
URL = "https://expenses.example.com"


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
    s = UserStore(tmp_path / "auth", b"pepper", clock, audit=lambda *a: s.events.append(a))
    s.events = []
    for name, roles in (("root", ["admin"]), ("alice", []), ("bob", []), ("gone", [])):
        s.create(name, PW, roles, must_change=False)
    s.set_disabled("gone", True, by="root")
    return s


def link_secret(text):
    return text.split("#/reset?token=")[1].split()[0]


# ── the store ───────────────────────────────────────────────────────────────────────────────────────────────────

def test_a_link_works_once_and_sets_the_password_without_asking_for_a_change(store):
    secret = store.request_reset("alice")
    assert secret.startswith("yxr_")
    store.complete_reset(secret, NEW)
    assert store.authenticate("alice", NEW).must_change_password is False
    with pytest.raises(AuthError):
        store.authenticate("alice", PW)
    with pytest.raises(AuthError) as again:
        store.complete_reset(secret, NEW + " two")
    assert again.value.code == "invalid_reset"


def test_the_link_is_kept_only_as_a_hash(store, tmp_path):
    secret = store.request_reset("alice")
    assert secret not in (tmp_path / "auth" / "password-resets.json").read_text()


def test_a_link_expires_after_thirty_minutes(store, clock):
    secret = store.request_reset("alice")
    clock.now += 29 * 60
    assert store.resets.peek(secret) == "alice"
    clock.now += 2 * 60
    with pytest.raises(AuthError) as e:
        store.complete_reset(secret, NEW)
    assert e.value.code == "invalid_reset"


def test_a_weak_password_does_not_use_the_link_up(store):
    secret = store.request_reset("alice")
    with pytest.raises(AuthError) as e:
        store.complete_reset(secret, "short")
    assert e.value.code == "weak_password"
    store.complete_reset(secret, NEW)  # the same link still works


def test_a_newer_request_replaces_the_older_link(store):
    first = store.request_reset("alice")
    second = store.request_reset("alice")
    with pytest.raises(AuthError):
        store.complete_reset(first, NEW)
    store.complete_reset(second, NEW)


def test_only_three_requests_an_hour_per_account_even_when_links_are_replaced(store, clock):
    got = [store.request_reset("alice") for _ in range(4)]
    assert all(got[:3]) and got[3] is None
    assert store.request_reset("bob") is not None  # another account is unaffected
    clock.now += 3601
    assert store.request_reset("alice") is not None


def test_there_is_no_link_for_a_missing_or_disabled_account_or_a_bad_name(store):
    for name in ("nobody", "gone", "", "../x", "a" * 200):
        assert store.request_reset(name) is None


def test_a_link_dies_when_the_account_is_disabled_or_the_password_changes_another_way(store):
    secret = store.request_reset("alice")
    store.reset_password("alice", NEW + " admin", by="root")
    with pytest.raises(AuthError):
        store.complete_reset(secret, NEW)
    secret = store.request_reset("bob")
    store.set_disabled("bob", True, by="root")
    with pytest.raises(AuthError):
        store.complete_reset(secret, NEW)


def test_a_reset_ends_sessions_and_access_tokens_and_clears_a_lock(store):
    session = store.open_session("alice")
    token, _ = store.create_token("alice", "x", "read")
    for _ in range(12):
        try:
            store.authenticate("alice", "wrong password here")
        except AuthError:
            pass
    store.complete_reset(store.request_reset("alice"), NEW)
    assert store.resolve(session) is None and store.resolve_token(token) is None
    assert store.authenticate("alice", NEW).user_id == "alice"


def test_a_link_for_one_account_cannot_reset_another(store):
    store.request_reset("bob")
    secret = store.request_reset("alice")
    store.complete_reset(secret, NEW)
    assert store.authenticate("bob", PW).user_id == "bob"


def test_a_session_or_access_token_is_not_a_reset_link(store):
    session = store.open_session("alice")
    token, _ = store.create_token("alice", "x", "read")
    for fake in (session, "yxr_" + session, token, "yxr_" + "a" * 43, "", None):
        assert store.resets.peek(fake) is None


def test_requests_and_resets_are_recorded_without_the_secret(store):
    secret = store.request_reset("alice")
    store.complete_reset(secret, NEW)
    kinds = [e[0] for e in store.events]
    assert "user.reset_requested" in kinds and "user.password_reset" in kinds
    assert secret not in repr(store.events) and NEW not in repr(store.events)


# ── settings and the link ───────────────────────────────────────────────────────────────────────────────────────

def test_the_public_address_must_be_plain_and_https_unless_local():
    ok = resets.public_url_from_env({"YORAITO_EXPENSES_PUBLIC_URL": " https://expenses.example.com/ "})
    assert ok == "https://expenses.example.com"
    assert resets.public_url_from_env({}) == ""
    assert resets.public_url_from_env({"YORAITO_EXPENSES_PUBLIC_URL": "http://localhost:8787"}) == "http://localhost:8787"
    for bad in ("http://expenses.example.com", "ftp://x.example.com", "https://x.example.com/?a=1", "https://x.example.com/#f",
                "https://user:pw@x.example.com", "expenses.example.com", "https://"):
        with pytest.raises(SystemExit):
            resets.public_url_from_env({"YORAITO_EXPENSES_PUBLIC_URL": bad})


def test_the_link_keeps_the_secret_after_the_hash_so_no_server_sees_it():
    link = resets.link_for(URL, "yxr_abc")
    assert link == "https://expenses.example.com/#/reset?token=yxr_abc"
    assert "?" not in link.split("#")[0]


# ── through the API ─────────────────────────────────────────────────────────────────────────────────────────────

class Smtp:
    def __init__(self, sent):
        self.sent = sent

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def send_message(self, msg):
        self.sent.append(msg)


class Sync:  # the email goes out on a thread; in a test it is sent before the request returns
    def __init__(self, target, args=(), daemon=None):
        self.target, self.args = target, args

    def start(self):
        self.target(*self.args)


@pytest.fixture
def world(svc, store, monkeypatch):
    monkeypatch.setattr(auth_web, "threading", types.SimpleNamespace(Thread=Sync, BoundedSemaphore=auth_web.threading.BoundedSemaphore))
    sent = []
    mailer = Mailer(SmtpConfig("localhost", 25, "expenses@example.com", "none"), {"alice": "alice@example.com", "gone": "gone@example.com"},
                    connect=lambda: Smtp(sent))
    app = create_app(svc, port=8787, users=store, mailer=mailer, public_url=URL)
    client = TestClient(app, base_url="http://127.0.0.1:8787")
    return client, sent, store, app


def ask(client, who):
    return client.post("/api/auth/reset/request", json={"user": who})


def test_the_sign_in_page_is_told_when_reset_is_available(world, svc, store):
    client, *_ = world
    assert client.get("/api/auth/mode").json() == {"mode": "users", "reset": True}
    bare = TestClient(create_app(svc, port=8787, users=store), base_url="http://127.0.0.1:8787")
    assert bare.get("/api/auth/mode").json() == {"mode": "users"}
    assert ask(bare, "alice").status_code == 404 and bare.post("/api/auth/reset/complete", json={}).status_code == 400


def test_asking_for_a_link_emails_it_to_the_fixed_address_and_the_link_works_end_to_end(world):
    client, sent, store, _ = world
    r = ask(client, "alice")
    assert r.status_code == 200 and r.json()["ok"] is True
    assert len(sent) == 1 and sent[0]["To"] == "alice@example.com" and sent[0]["From"] == "expenses@example.com"
    body = sent[0].get_content()
    assert body.count(f"{URL}/#/reset?token=yxr_") == 1 and "ignore this email" in body and "Two-factor" in body
    done = client.post("/api/auth/reset/complete", json={"token": link_secret(body), "password": NEW})
    assert done.status_code == 200 and done.json() == {"ok": True} and "set-cookie" not in done.headers  # it does not sign anyone in
    assert client.post("/api/auth/login", json={"user": "alice", "password": NEW}).status_code == 200
    again = client.post("/api/auth/reset/complete", json={"token": link_secret(body), "password": NEW + " x"})
    assert again.status_code in (400, 401, 403, 409, 410) and again.json()["code"] == "invalid_reset"


def test_every_kind_of_name_gets_the_same_answer_and_only_a_real_one_is_mailed(world):
    client, sent, *_ = world
    answers = []
    for who in ("alice", "nobody", "gone", "bob", "../../x", ""):  # bob exists but has no address on file; gone is disabled
        r = ask(client, who)
        answers.append((r.status_code, r.json()))
    assert len({repr(a) for a in answers}) == 1 and answers[0][0] == 200
    assert [m["To"] for m in sent] == ["alice@example.com"]


def test_asking_too_often_gets_the_same_answer_and_no_more_mail(world):
    client, sent, *_ = world
    answers = {repr((ask(client, "alice").status_code, ask(client, "alice").json())) for _ in range(3)}
    assert len(answers) == 1
    assert len(sent) == 3  # the fourth and fifth requests were quietly dropped


def test_the_whole_install_has_a_ceiling_so_it_cannot_flood_a_mailbox(world, clock=None):
    client, sent, store, _ = world
    for i in range(resets.PER_HOUR_ALL + 5):
        ask(client, f"nobody{i}")
    assert store.resets.allow_request() is False
    assert ask(client, "alice").json()["ok"] is True and sent == []


def test_a_weak_new_password_is_refused_and_the_link_still_works(world):
    client, sent, *_ = world
    ask(client, "alice")
    token = link_secret(sent[0].get_content())
    bad = client.post("/api/auth/reset/complete", json={"token": token, "password": "short"})
    assert bad.json()["code"] == "weak_password"
    assert client.post("/api/auth/reset/complete", json={"token": token, "password": NEW}).status_code == 200


def test_garbage_links_are_all_the_same_refusal(world):
    client, *_ = world
    for token in ("", "nonsense", "yxr_" + "a" * 43, 12345, None):
        r = client.post("/api/auth/reset/complete", json={"token": token, "password": NEW})
        assert r.json()["code"] == "invalid_reset"


def test_the_link_is_built_from_the_setting_never_from_the_request_host(world):
    client, sent, *_ = world
    client.post("/api/auth/reset/request", json={"user": "alice"}, headers={"Host": "evil.example.net", "X-Forwarded-Host": "evil.example.net"})
    for m in sent:
        assert "evil.example.net" not in m.as_string()
    ask(client, "alice")
    assert URL in sent[-1].get_content()


def test_reset_does_not_get_around_two_factor(tmp_path, clock):
    from yoraito_core.crypto import EnvelopeCipher, StaticKeyProvider

    from yoraito_expenses import totp

    s = UserStore(tmp_path / "mfa", b"pepper", clock, cipher=EnvelopeCipher(StaticKeyProvider({"k": b"k" * 32}, "k")))
    s.create("alice", PW, [], must_change=False)
    setup = s.mfa_begin("alice")
    s.mfa_enable("alice", totp.code_at(totp.from_base32(setup["secret"]), clock()))
    s.complete_reset(s.request_reset("alice"), NEW)
    user = s.authenticate("alice", NEW)  # the new password is right, but that is only half of signing in
    assert user.mfa_enabled is True
    assert s.begin_challenge("alice")  # so the sign-in still asks for a code


def test_using_a_link_up_removes_it_from_the_store_itself(store):
    secret = store.request_reset("alice")
    assert store.resets.consume(secret) == "alice"
    assert store.resets.consume(secret) is None and store.resets.peek(secret) is None


def test_reset_links_session_tokens_and_access_tokens_are_hashed_in_separate_domains(store):
    probe = "same-secret-text"
    assert len({store._digest(probe), store._token_digest(probe), store._reset_digest(probe)}) == 3
