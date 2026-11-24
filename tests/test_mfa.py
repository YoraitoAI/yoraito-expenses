import json
import re
import threading
import time

import pytest
from yoraito_core.crypto import EnvelopeCipher, StaticKeyProvider

from yoraito_expenses import totp, users
from yoraito_expenses.users import AuthError, UserStore

PW = "correct horse battery staple"
KEY = b"k" * 32


@pytest.fixture(autouse=True)
def cheap_scrypt(monkeypatch):
    monkeypatch.setattr(users, "SCRYPT", {"n": 2 ** 4, "r": 8, "p": 1, "dklen": 32})


class Clock:
    def __init__(self, now=1_700_000_010.0):
        self.now = now

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


def cipher(key=KEY):
    return EnvelopeCipher(StaticKeyProvider({"k": key}, "k"))


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def audit():
    return []


@pytest.fixture
def store(tmp_path, clock, audit):
    s = UserStore(tmp_path, b"pepper", clock=clock, audit=lambda *a: audit.append(a), cipher=cipher(), mfa_required_roles=["admin", "finance"])
    s.create("root", PW, ["admin"], must_change=False)
    s.create("alice", PW, [], must_change=False)
    s.create("bob", PW, [], must_change=False)
    return s


def refused(code, fn, *args, **kw):
    with pytest.raises(AuthError) as caught:
        fn(*args, **kw)
    assert caught.value.code == code, (caught.value.code, str(caught.value))
    return caught.value


def now_code(setup, clock):
    return totp.code_at(totp.from_base32(setup["secret"]), clock())


def enrol(store, clock, who="alice"):
    """Enrol an account and return (its base32 secret, its recovery codes)."""
    setup = store.mfa_begin(who)
    return setup["secret"], store.mfa_enable(who, now_code(setup, clock))


def code_for(secret, clock, offset=0):
    return totp.hotp(totp.from_base32(secret), totp.step_at(clock()) + offset)


# ── enrolling ───────────────────────────────────────────────────────────────────────────────────────────────────

def test_enrolling_gives_a_secret_and_link_and_changes_nothing_until_a_code_proves_it(store, clock):
    setup = store.mfa_begin("alice")
    assert re.fullmatch(r"[A-Z2-7]{32}", setup["secret"]) and setup["uri"].startswith("otpauth://totp/Yoraito%20Expenses:alice?secret=" + setup["secret"])
    assert store.get("alice").mfa_enabled is False and store.mfa_enabled("alice") is False  # pending is not enabled


def test_a_wrong_code_does_not_enable_it_and_the_right_one_does_and_hands_out_recovery_codes(store, clock, audit):
    setup = store.mfa_begin("alice")
    wrong = str((int(now_code(setup, clock)) + 1) % 10 ** 6).zfill(6)
    refused("invalid_code", store.mfa_enable, "alice", wrong)
    assert store.get("alice").mfa_enabled is False
    codes = store.mfa_enable("alice", now_code(setup, clock))
    user = store.get("alice")
    assert user.mfa_enabled and user.recovery_remaining == 10 and len(codes) == len(set(codes)) == 10
    assert all(re.fullmatch(r"[A-HJKMNP-Z2-9]{5}-[A-HJKMNP-Z2-9]{5}", c) for c in codes)
    assert ("user.mfa_enabled", "alice", "alice", {}) in audit


def test_enabling_without_starting_and_starting_twice_are_refused(store, clock):
    refused("mfa_not_started", store.mfa_enable, "alice", "123456")
    enrol(store, clock)
    refused("mfa_enabled", store.mfa_begin, "alice")


def test_starting_again_replaces_a_pending_secret(store, clock):
    first, second = store.mfa_begin("alice"), store.mfa_begin("alice")
    assert first["secret"] != second["secret"]
    refused("invalid_code", store.mfa_enable, "alice", now_code(first, clock))  # the abandoned secret no longer works
    store.mfa_enable("alice", now_code(second, clock))


def test_unknown_accounts_and_bad_names(store):
    refused("no_such_user", store.mfa_begin, "ghost")
    refused("bad_user", store.mfa_begin, "bad name")


# ── the secret at rest ──────────────────────────────────────────────────────────────────────────────────────────

def test_the_secret_is_encrypted_and_never_stored_in_a_readable_form(store, clock, tmp_path):
    secret, codes = enrol(store, clock)
    raw = (tmp_path / "users.json").read_text()
    assert secret not in raw and totp.from_base32(secret).hex() not in raw
    envelope = json.loads(raw)["users"]["alice"]["mfa"]["secret"]
    assert envelope["alg"] == "AES-256-GCM" and set(envelope) >= {"nonce", "ciphertext", "kid"}
    assert not any(c in raw or c.replace("-", "") in raw for c in codes)  # recovery codes are stored only as hashes


def test_a_secret_cannot_be_moved_to_another_account(store, clock, tmp_path):
    enrol(store, clock, "alice")
    enrol(store, clock, "bob")
    data = json.loads((tmp_path / "users.json").read_text())
    data["users"]["bob"]["mfa"]["secret"] = data["users"]["alice"]["mfa"]["secret"]  # bind check: aad names the account
    (tmp_path / "users.json").write_text(json.dumps(data))
    refused("mfa_unreadable", store.complete_challenge, store.begin_challenge("bob"), "123456")


def test_without_the_key_the_secret_is_unreadable_and_says_what_to_do(store, clock, tmp_path):
    enrol(store, clock)
    other = UserStore(tmp_path, b"pepper", clock=clock, cipher=cipher(b"z" * 32))
    error = refused("mfa_unreadable", other.complete_challenge, other.begin_challenge("alice"), "123456")
    assert "administrator must reset" in str(error)


def test_without_a_cipher_two_factor_is_unavailable_rather_than_stored_unencrypted(tmp_path):
    bare = UserStore(tmp_path, b"p")
    bare.create("alice", PW, [])
    refused("mfa_unavailable", bare.mfa_begin, "alice")
    assert "mfa_pending" not in (tmp_path / "users.json").read_text()


# ── signing in with a code ──────────────────────────────────────────────────────────────────────────────────────

def signed_in(store, clock, secret, who="alice", offset=0):
    store.authenticate(who, PW)
    return store.complete_challenge(store.begin_challenge(who), code_for(secret, clock, offset))


def test_the_right_code_completes_the_sign_in(store, clock):
    secret, _ = enrol(store, clock)
    clock.advance(30)  # the enrolment code was the previous step: a new one is needed
    user, method = signed_in(store, clock, secret)
    assert (user.user_id, method) == ("alice", "totp")


def test_a_code_cannot_be_used_twice(store, clock):
    secret, _ = enrol(store, clock)
    clock.advance(30)
    signed_in(store, clock, secret)
    refused("invalid_code", store.complete_challenge, store.begin_challenge("alice"), code_for(secret, clock))  # same code, replayed
    assert signed_in(store, clock, secret, offset=1)[1] == "totp"  # a genuinely later step is fine


def test_the_code_that_enrolled_the_account_cannot_be_replayed_to_sign_in(store, clock):
    secret, _ = enrol(store, clock)
    refused("invalid_code", store.complete_challenge, store.begin_challenge("alice"), code_for(secret, clock))


def test_two_sign_ins_racing_with_the_same_code_cannot_both_succeed(store, clock, monkeypatch):
    monkeypatch.setattr(users, "LOCK_AFTER", 1000)  # so the losers are refused for the code, which is what is being tested
    secret, _ = enrol(store, clock)
    clock.advance(30)
    code = code_for(secret, clock)
    tokens = [store.begin_challenge("alice") for _ in range(8)]
    results = []

    def attempt(token):
        try:
            store.complete_challenge(token, code)
            results.append("ok")
        except AuthError as error:
            results.append(error.code)

    threads = [threading.Thread(target=attempt, args=(t,)) for t in tokens]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert results.count("ok") == 1 and results.count("invalid_code") == 7


def test_a_wrong_code_is_refused_and_a_challenge_allows_only_a_few_tries(store, clock, monkeypatch):
    monkeypatch.setattr(users, "LOCK_AFTER", 1000)  # isolate the per-challenge cap from the name lockout
    secret, _ = enrol(store, clock)
    clock.advance(30)
    token = store.begin_challenge("alice")
    bad = str((int(code_for(secret, clock)) + 1) % 10 ** 6).zfill(6)
    for _ in range(users.CHALLENGE_ATTEMPTS - 1):
        refused("invalid_code", store.complete_challenge, token, bad)
    last = refused("invalid_code", store.complete_challenge, token, bad)
    assert "start over" in str(last)
    refused("challenge_expired", store.complete_challenge, token, code_for(secret, clock))  # the right code is too late: it is spent


def test_guessing_codes_locks_the_name_just_like_guessing_passwords(store, clock):
    secret, _ = enrol(store, clock)
    clock.advance(30)
    bad = str((int(code_for(secret, clock)) + 1) % 10 ** 6).zfill(6)
    for _ in range(users.LOCK_AFTER - 1):
        refused("invalid_code", store.complete_challenge, store.begin_challenge("alice"), bad)
    refused("locked", store.complete_challenge, store.begin_challenge("alice"), bad)
    refused("locked", store.authenticate, "alice", PW)  # even the right password waits


def test_knowing_the_password_does_not_reset_the_count_so_codes_cannot_be_ground_through(store, clock):
    """The flaw this guards against: a right password clearing the failure count, so five code guesses could be repeated forever."""
    secret, _ = enrol(store, clock)
    bad = "000000" if code_for(secret, clock) != "000000" else "000001"
    for attempt in range(users.LOCK_AFTER):
        store.authenticate("alice", PW)  # the attacker knows the password, so this always succeeds...
        error = None
        try:
            store.complete_challenge(store.begin_challenge("alice"), bad)
        except AuthError as caught:
            error = caught
        assert error is not None  # ...but the code guess never does
    refused("locked", store.authenticate, "alice", PW)  # five guesses in total, across five fresh sign-ins, and the name is locked


def test_a_complete_sign_in_clears_the_count(store, clock):
    secret, _ = enrol(store, clock)
    clock.advance(30)
    for _ in range(3):
        refused("invalid_credentials", store.authenticate, "alice", "wrong password here")
    store.authenticate("alice", PW)
    store.complete_challenge(store.begin_challenge("alice"), code_for(secret, clock))  # password AND code: now it is clear
    for _ in range(users.LOCK_AFTER - 1):
        refused("invalid_credentials", store.authenticate, "alice", "wrong password here")  # four more, not locked yet


def test_password_failures_and_code_failures_share_one_count(store, clock):
    secret, _ = enrol(store, clock)
    for _ in range(3):
        refused("invalid_credentials", store.authenticate, "alice", "wrong password here")
    store.authenticate("alice", PW)
    bad = "000000" if code_for(secret, clock) != "000000" else "000001"
    refused("invalid_code", store.complete_challenge, store.begin_challenge("alice"), bad)
    refused("locked", store.complete_challenge, store.begin_challenge("alice"), bad)  # 3 + 2 = five in all


def test_a_challenge_expires_and_a_forged_one_is_nothing(store, clock):
    secret, _ = enrol(store, clock)
    clock.advance(30)
    token = store.begin_challenge("alice")
    clock.advance(users.CHALLENGE_TTL + 1)
    refused("challenge_expired", store.complete_challenge, token, code_for(secret, clock))
    for forged in ("", "nope", None, "A" * 43):
        refused("challenge_expired", store.complete_challenge, forged, code_for(secret, clock))


def test_a_challenge_works_once_and_only_for_its_account(store, clock):
    secret, _ = enrol(store, clock)
    clock.advance(30)
    token = store.begin_challenge("alice")
    store.complete_challenge(token, code_for(secret, clock))
    refused("challenge_expired", store.complete_challenge, token, code_for(secret, clock, 1))


def test_an_account_disabled_between_the_steps_cannot_finish(store, clock):
    secret, _ = enrol(store, clock)
    clock.advance(30)
    token = store.begin_challenge("alice")
    store.set_disabled("alice", True)
    refused("invalid_code", store.complete_challenge, token, code_for(secret, clock))


def test_challenges_are_bounded_so_they_cannot_be_used_to_fill_memory(store, monkeypatch):
    monkeypatch.setattr(users, "MAX_CHALLENGES", 20)
    for _ in range(100):
        store.begin_challenge("alice")
    assert len(store._challenges) <= 20


def test_an_account_without_two_factor_is_not_asked_for_a_code(store):
    assert store.mfa_enabled("bob") is False
    assert store.authenticate("bob", PW).user_id == "bob"


# ── recovery codes ──────────────────────────────────────────────────────────────────────────────────────────────

def test_a_recovery_code_signs_in_once_and_only_once(store, clock, audit):
    _, codes = enrol(store, clock)
    user, method = store.complete_challenge(store.begin_challenge("alice"), codes[0])
    assert method == "recovery" and store.get("alice").recovery_remaining == 9
    refused("invalid_code", store.complete_challenge, store.begin_challenge("alice"), codes[0])  # spent
    assert ("auth.recovery_used", "alice", "alice", {"remaining": 9}) in audit


def test_recovery_codes_are_forgiving_of_how_they_are_typed(store, clock):
    _, codes = enrol(store, clock)
    typed = codes[1].replace("-", " ").lower()
    assert store.complete_challenge(store.begin_challenge("alice"), typed)[1] == "recovery"


def test_a_recovery_code_for_one_account_does_not_work_for_another(store, clock):
    enrol(store, clock, "alice")
    _, bobs = enrol(store, clock, "bob")
    refused("invalid_code", store.complete_challenge, store.begin_challenge("alice"), bobs[0])


def test_wrong_recovery_codes_and_near_misses_are_refused(store, clock):
    _, codes = enrol(store, clock)
    for bad in ("AAAAA-AAAAA", codes[0][:-1] + ("A" if codes[0][-1] != "A" else "B"), codes[0] + "X", ""):
        refused("invalid_code", store.complete_challenge, store.begin_challenge("alice"), bad)


def test_regenerating_needs_the_password_and_a_code_and_retires_the_old_set(store, clock, audit):
    secret, old = enrol(store, clock)
    clock.advance(30)
    refused("invalid_credentials", store.mfa_new_recovery_codes, "alice", "not the password!", code_for(secret, clock))
    refused("invalid_code", store.mfa_new_recovery_codes, "alice", PW, "000000")
    fresh = store.mfa_new_recovery_codes("alice", PW, code_for(secret, clock))
    assert len(fresh) == 10 and not set(fresh) & set(old) and store.get("alice").recovery_remaining == 10
    refused("invalid_code", store.complete_challenge, store.begin_challenge("alice"), old[0])
    assert store.complete_challenge(store.begin_challenge("alice"), fresh[0])[1] == "recovery"
    assert ("user.recovery_regenerated", "alice", "alice", {}) in audit


# ── turning it off, and resetting it ────────────────────────────────────────────────────────────────────────────

def test_turning_it_off_needs_the_password_and_a_code(store, clock, audit):
    secret, _ = enrol(store, clock)
    clock.advance(30)
    refused("invalid_credentials", store.mfa_disable, "alice", "not the password!", code_for(secret, clock))
    refused("invalid_code", store.mfa_disable, "alice", PW, "000000")
    assert store.get("alice").mfa_enabled
    assert store.mfa_disable("alice", PW, code_for(secret, clock)).mfa_enabled is False
    assert store.authenticate("alice", PW).user_id == "alice" and ("user.mfa_disabled", "alice", "alice", {}) in audit
    store.mfa_begin("alice")  # and it can be set up again


def test_a_role_that_requires_two_factor_cannot_turn_it_off(store, clock):
    store.set_roles("root", ["admin"])
    secret, _ = enrol(store, clock, "root")
    clock.advance(30)
    refused("mfa_required", store.mfa_disable, "root", PW, code_for(secret, clock, 0))
    assert store.get("root").mfa_enabled


def test_an_admin_reset_clears_two_factor_ends_sessions_and_is_audited(store, clock, audit):
    enrol(store, clock)
    token = store.open_session("alice")
    user = store.mfa_reset("alice", by="root")
    assert user.mfa_enabled is False and store.resolve(token) is None
    assert store.authenticate("alice", PW).user_id == "alice"  # password alone now (the role does not require it)
    assert ("user.mfa_reset", "alice", "root", {}) in audit
    refused("no_such_user", store.mfa_reset, "ghost")


# ── which accounts must have it ─────────────────────────────────────────────────────────────────────────────────

def test_roles_decide_who_is_required_to_use_it_and_a_role_change_applies_at_once(store):
    assert store.get("root").mfa_required and not store.get("alice").mfa_required
    store.set_roles("alice", ["finance"])
    assert store.get("alice").mfa_required
    store.set_roles("alice", [])
    assert not store.get("alice").mfa_required


def test_nothing_is_required_unless_configured(tmp_path):
    plain = UserStore(tmp_path, b"p", cipher=cipher())
    plain.create("root", PW, ["admin", "finance", "cfo"])
    assert plain.get("root").mfa_required is False


# ── what is and is not recorded ─────────────────────────────────────────────────────────────────────────────────

def test_the_audit_trail_records_two_factor_events_but_never_a_secret_or_a_code(store, clock, audit):
    secret, codes = enrol(store, clock)
    store.complete_challenge(store.begin_challenge("alice"), codes[0])
    store.mfa_reset("alice", by="root")
    kinds = [a[0] for a in audit]
    for wanted in ("user.mfa_enabled", "auth.recovery_used", "user.mfa_reset"):
        assert wanted in kinds
    blob = json.dumps(audit)
    assert secret not in blob and not any(c in blob for c in codes)


def test_the_public_view_reports_status_without_any_secret(store, clock):
    enrol(store, clock)
    shown = store.get("alice").public()
    assert shown["mfa_enabled"] is True and shown["recovery_codes_remaining"] == 10 and shown["mfa_required"] is False
    assert "secret" not in json.dumps(shown)


def test_enrolling_is_quick_enough_not_to_need_a_slow_hash(store, clock):
    start = time.monotonic()
    enrol(store, clock)
    assert time.monotonic() - start < 5
