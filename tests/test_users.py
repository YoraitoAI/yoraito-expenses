import json
import threading

import pytest

from yoraito_expenses import users
from yoraito_expenses.users import AuthError, UserStore

PW = "correct horse battery staple"
PW2 = "a different long passphrase!"


@pytest.fixture(autouse=True)
def cheap_scrypt(monkeypatch):
    """Production scrypt costs ~100 ms a hash; the tests use a tiny cost (one test pins the production value)."""
    monkeypatch.setattr(users, "SCRYPT", {"n": 2 ** 4, "r": 8, "p": 1, "dklen": 32})


class Clock:
    def __init__(self, now=1_000_000.0):
        self.now = now

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def audit():
    return []


@pytest.fixture
def store(tmp_path, clock, audit):
    s = UserStore(tmp_path, b"pepper-for-tests", clock=clock, audit=lambda *a: audit.append(a))
    s.create("admin", PW, ["admin"], must_change=False)
    return s


def refused(code, fn, *args, **kw):
    with pytest.raises(AuthError) as caught:
        fn(*args, **kw)
    assert caught.value.code == code, (caught.value.code, str(caught.value))
    return caught.value


# ── passwords ───────────────────────────────────────────────────────────────────────────────────────────────────

def test_production_scrypt_cost_is_memory_hard(monkeypatch):
    monkeypatch.undo()
    assert users.SCRYPT["n"] >= 2 ** 15 and users.SCRYPT["r"] >= 8 and users.SCRYPT["dklen"] >= 32


def test_a_hash_is_salted_and_verifies_only_the_right_password():
    a, b = users.hash_password(PW), users.hash_password(PW)
    assert a["salt"] != b["salt"] and a["hash"] != b["hash"]  # the same password never hashes the same way twice
    assert users.verify_password(PW, a) and not users.verify_password(PW + "x", a) and not users.verify_password("", a)
    assert PW not in json.dumps(a)


def test_the_same_password_typed_another_way_matches():
    record = users.hash_password("Pässword-with-accents 123")
    assert users.verify_password("Pässword-with-accents 123", record)  # decomposed vs composed ä: same text, same hash
    assert users.verify_password("Ｐässword-with-accents 123".replace("Ｐ", "P"), record)


@pytest.mark.parametrize("bad", ["", "short", "elevenchars", "x" * 257, "password1234", "PASSWORD1234", "123456789012",
                                 "abcdefghijkl", "zyxwvutsrqpo", "aaaaaaaaaaaa", "abababababab", "yoraito12345"])
def test_weak_passwords_are_refused(bad):
    refused("weak_password", users.check_password, bad)


def test_the_password_may_not_contain_the_account_name():
    refused("weak_password", users.check_password, "xxalicexxxxxx!", "alice")
    users.check_password("xxalicexxxxxx!", "al")  # a very short name is not worth refusing on
    users.check_password("correct horse battery staple", "alice")


def test_a_long_passphrase_of_plain_words_is_accepted_without_composition_rules():
    users.check_password("correct horse battery staple")
    users.check_password("only lowercase words here")  # no digit, capital or symbol required: length is what counts


def test_corrupt_or_foreign_records_never_verify():
    for record in ({}, {"algo": "md5", "hash": "x"}, {"algo": "scrypt"}, {"algo": "scrypt", "n": 16, "r": 8, "p": 1, "salt": "!!", "hash": "!!"}):
        assert users.verify_password(PW, record) is False


# ── accounts ────────────────────────────────────────────────────────────────────────────────────────────────────

def test_creating_an_account_stores_a_hash_never_the_password_and_audits_without_secrets(store, tmp_path, audit):
    user = store.create("Alice", PW2, ["manager"], display_name="Alice A.")
    assert (user.user_id, user.roles, user.must_change_password) == ("alice", ("employee", "manager"), True)
    raw = (tmp_path / "users.json").read_text()
    assert PW2 not in raw and "scrypt" in raw
    assert audit[-1] == ("user.created", "alice", "operator", {"roles": ["employee", "manager"]})
    assert PW2 not in json.dumps(audit)


@pytest.mark.parametrize("name", ["", " ", "Bad Name", "a/b", "-start", "x" * 65, "é"])
def test_user_names_are_checked(store, name):
    refused("bad_user", store.create, name, PW2)


def test_roles_are_validated_and_employee_is_implied(store):
    refused("bad_roles", store.create, "bob", PW2, ["wizard"])
    assert store.create("bob", PW2, []).roles == ("employee",)
    assert store.create("carol", PW2, ["finance", "MANAGER"]).roles == ("employee", "manager", "finance")


def test_duplicate_names_are_refused_case_insensitively(store):
    refused("exists", store.create, "ADMIN", PW2)


def test_the_last_admin_cannot_be_demoted_or_disabled(store):
    refused("last_admin", store.set_roles, "admin", ["finance"])
    refused("last_admin", store.set_disabled, "admin", True)
    store.create("second", PW2, ["admin"])
    store.set_roles("admin", ["finance"])  # fine now: someone else remains
    refused("last_admin", store.set_disabled, "second", True)


def test_a_disabled_admin_does_not_count_as_one_remaining(store):
    store.create("second", PW2, ["admin"])
    store.set_disabled("second", True)
    refused("last_admin", store.set_roles, "admin", ["employee"])


def test_role_changes_and_disabling_are_audited(store, audit):
    store.create("bob", PW2, ["manager"])
    store.set_roles("bob", ["finance"], by="admin")
    store.set_disabled("bob", True, by="admin")
    store.set_disabled("bob", False, by="admin")
    kinds = [a[0] for a in audit]
    assert kinds[-3:] == ["user.roles_changed", "user.disabled", "user.enabled"]
    assert audit[-3][3] == {"from": ["employee", "manager"], "to": ["employee", "finance"]}


def test_unknown_accounts_are_a_clear_error_for_admin_operations(store):
    for op in (lambda: store.set_roles("ghost", ["admin"]), lambda: store.set_disabled("ghost", True),
               lambda: store.reset_password("ghost", PW2)):
        refused("no_such_user", op)


# ── signing in ──────────────────────────────────────────────────────────────────────────────────────────────────

def test_the_right_password_signs_in_and_the_wrong_one_does_not(store):
    assert store.authenticate("ADMIN", PW).user_id == "admin"
    refused("invalid_credentials", store.authenticate, "admin", PW + "x")


def test_unknown_wrong_password_and_disabled_all_answer_identically(store):
    store.create("bob", PW2)
    store.set_disabled("bob", True)
    messages = {str(refused("invalid_credentials", store.authenticate, who, pw)) for who, pw in
                (("ghost", PW), ("admin", "wrong password here"), ("bob", PW2), ("", ""), (None, None))}
    assert len(messages) == 1  # nothing tells an attacker which accounts exist or are disabled


def test_an_unknown_name_still_pays_for_a_hash(store, monkeypatch):
    records = []
    real = users.verify_password
    monkeypatch.setattr(users, "verify_password", lambda p, r: records.append(r) or real(p, r))
    refused("invalid_credentials", store.authenticate, "ghost", "whatever password")
    real_record = json.loads(store.users_path.read_text())["users"]["admin"]["password"]
    (dummy,) = records
    # the stand-in is a genuine scrypt record at the same cost as a real account's, so an unknown name takes as long
    assert dummy["algo"] == "scrypt" and all(dummy[k] == real_record[k] for k in ("n", "r", "p"))


def test_five_failures_lock_the_name_and_even_the_right_password_waits(store, clock):
    for _ in range(4):
        refused("invalid_credentials", store.authenticate, "admin", "wrong password here")
    locked = refused("locked", store.authenticate, "admin", "wrong password here")
    assert locked.retry_after and locked.retry_after <= users.LOCK_BASE + 1
    refused("locked", store.authenticate, "admin", PW)  # the correct password does not skip the wait
    clock.advance(users.LOCK_BASE + 5)
    assert store.authenticate("admin", PW).user_id == "admin"


def test_unknown_names_lock_out_exactly_the_same_way_so_locking_cannot_enumerate(store):
    for _ in range(4):
        refused("invalid_credentials", store.authenticate, "ghost", "wrong password here")
    refused("locked", store.authenticate, "ghost", "wrong password here")


def test_repeated_failures_extend_the_lock_up_to_a_day(store, clock):
    for _ in range(users.LOCK_AFTER):
        with pytest.raises(AuthError):
            store.authenticate("admin", "wrong password here")
    first = refused("locked", store.authenticate, "admin", PW).retry_after
    clock.advance(first + 1)
    for _ in range(20):
        with pytest.raises(AuthError):
            store.authenticate("admin", "wrong password here")
        clock.advance(users.LOCK_MAX + 1)
    with pytest.raises(AuthError):
        store.authenticate("admin", "wrong password here")
    assert refused("locked", store.authenticate, "admin", PW).retry_after <= users.LOCK_MAX + 1


def test_a_success_clears_the_count(store):
    for _ in range(4):
        refused("invalid_credentials", store.authenticate, "admin", "wrong password here")
    store.authenticate("admin", PW)
    for _ in range(4):
        refused("invalid_credentials", store.authenticate, "admin", "wrong password here")  # four more, not locked yet


def test_guessing_does_not_flood_the_audit_log(store, audit):
    for _ in range(50):
        with pytest.raises(AuthError):
            store.authenticate("admin", "wrong password here")
    assert [a for a in audit if a[0] == "auth.locked"] == [("auth.locked", "admin", "anonymous", {"minutes": 15})]
    assert len(audit) <= 3  # the account's creation and one lock-out, not fifty failures


def test_locking_out_made_up_names_never_writes_to_the_audit_log(store, audit):
    """Unknown names lock out in memory like real ones (so locking reveals nothing) but must not grow the tamper-evident log."""
    before = len(audit)
    for i in range(30):
        for _ in range(users.LOCK_AFTER):
            with pytest.raises(AuthError):
                store.authenticate(f"made-up-{i}", "wrong password here")
        refused("locked", store.authenticate, f"made-up-{i}", "wrong password here")  # they really are locked...
    assert len(audit) == before  # ...but none of it was audited


def test_an_admin_can_unlock(store):
    for _ in range(5):
        with pytest.raises(AuthError):
            store.authenticate("admin", "wrong password here")
    store.unlock("admin", by="someone")
    assert store.authenticate("admin", PW)


def test_failure_counters_for_made_up_names_are_bounded(store, monkeypatch):
    monkeypatch.setattr(users, "TRACKED_NAMES", 50)
    for i in range(200):
        with pytest.raises(AuthError):
            store.authenticate(f"ghost{i}", "wrong password here")
    assert len(store._failures) <= 50


def test_an_old_hash_is_upgraded_when_the_cost_is_raised(store, monkeypatch):
    monkeypatch.setattr(users, "SCRYPT", {"n": 2 ** 5, "r": 8, "p": 1, "dklen": 32})
    assert store.authenticate("admin", PW)
    stored = json.loads(store.users_path.read_text())["users"]["admin"]["password"]
    assert stored["n"] == 2 ** 5 and users.verify_password(PW, stored)


# ── changing and resetting ──────────────────────────────────────────────────────────────────────────────────────

def test_changing_your_own_password_needs_the_current_one_and_ends_other_sessions(store):
    here, elsewhere = store.open_session("admin"), store.open_session("admin")
    refused("invalid_credentials", store.change_password, "admin", "not the current one", PW2)
    store.change_password("admin", PW, PW2, keep_session=here)
    assert store.resolve(here) and store.resolve(elsewhere) is None
    assert store.authenticate("admin", PW2)
    refused("invalid_credentials", store.authenticate, "admin", PW)


def test_the_new_password_must_be_strong_and_different(store):
    refused("weak_password", store.change_password, "admin", PW, "short")
    refused("weak_password", store.change_password, "admin", PW, PW)


def test_an_admin_reset_ends_sessions_clears_a_lock_and_forces_a_change(store):
    store.create("bob", PW2)
    token = store.open_session("bob")
    for _ in range(5):
        with pytest.raises(AuthError):
            store.authenticate("bob", "wrong password here")
    store.reset_password("bob", "brand new long passphrase", by="admin")
    assert store.resolve(token) is None
    user = store.authenticate("bob", "brand new long passphrase")
    assert user.must_change_password is True
    store.change_password("bob", "brand new long passphrase", "yet another long phrase")
    assert store.get("bob").must_change_password is False


# ── sessions ────────────────────────────────────────────────────────────────────────────────────────────────────

def test_a_session_resolves_to_the_account_and_ends_on_logout(store):
    token = store.open_session("admin")
    assert store.resolve(token).user_id == "admin"
    store.close_session(token)
    assert store.resolve(token) is None
    assert store.resolve(None) is None and store.resolve("") is None and store.resolve("not-a-token") is None


def test_only_a_hash_of_the_token_is_stored(store, tmp_path):
    token = store.open_session("admin")
    assert token not in (tmp_path / "sessions.json").read_text()
    other = UserStore(tmp_path, b"a-different-pepper")
    assert other.resolve(token) is None  # a session file copied to another install (another key) is useless


def test_every_sign_in_gets_a_fresh_token(store):
    assert len({store.open_session("admin") for _ in range(20)}) == 20


def test_sessions_expire_absolutely_and_when_idle(store, clock):
    token = store.open_session("admin")
    clock.advance(users.SESSION_IDLE - 10)
    assert store.resolve(token)  # activity keeps it alive...
    clock.advance(users.SESSION_IDLE - 10)
    assert store.resolve(token)
    idle = store.open_session("admin")
    clock.advance(users.SESSION_IDLE + 10)
    assert store.resolve(idle) is None  # ...two quiet hours do not
    keep = store.open_session("admin")
    for _ in range(14):
        clock.advance(users.SESSION_IDLE - 60)
        if store.resolve(keep) is None:
            break
    assert store.resolve(keep) is None  # and nothing lasts beyond the absolute limit, however busy


def test_disabling_or_changing_roles_takes_effect_on_the_next_request(store):
    store.create("bob", PW2, ["manager"])
    token = store.open_session("bob")
    assert "manager" in store.resolve(token).roles
    store.set_roles("bob", [])
    assert store.resolve(token).roles == ("employee",)  # roles come from the account, not from the session
    store.set_disabled("bob", True)
    assert store.resolve(token) is None


def test_an_account_disabled_by_another_process_loses_its_session_on_the_next_request(store):
    """The CLI (another process) can edit users.json; the daemon must not keep honouring a session for a disabled account."""
    store.create("bob", PW2)
    token = store.open_session("bob")
    data = json.loads(store.users_path.read_text())
    data["users"]["bob"]["disabled"] = True
    store.users_path.write_text(json.dumps(data))
    assert store.resolve(token) is None


def test_a_deleted_or_disabled_account_cannot_resume(store, tmp_path):
    store.create("bob", PW2)
    token = store.open_session("bob")
    data = json.loads(store.users_path.read_text())
    del data["users"]["bob"]
    store.users_path.write_text(json.dumps(data))
    assert store.resolve(token) is None


def test_a_person_has_a_bounded_number_of_sessions_and_the_oldest_go_first(store, clock):
    tokens = []
    for _ in range(users.MAX_SESSIONS + 3):
        tokens.append(store.open_session("admin"))
        clock.advance(1)
    alive = [t for t in tokens if store.resolve(t)]
    assert len(alive) == users.MAX_SESSIONS and alive == tokens[3:]


def test_sessions_survive_a_restart(store, tmp_path, clock):
    token = store.open_session("admin")
    again = UserStore(tmp_path, b"pepper-for-tests", clock=clock)
    assert again.resolve(token).user_id == "admin"


def test_reading_a_page_is_not_a_disk_write_every_time(store, tmp_path, clock):
    token = store.open_session("admin")
    stamp = (tmp_path / "sessions.json").stat().st_mtime_ns
    for _ in range(20):
        clock.advance(1)
        store.resolve(token)
    assert (tmp_path / "sessions.json").stat().st_mtime_ns == stamp


# ── two processes ───────────────────────────────────────────────────────────────────────────────────────────────

def test_an_account_added_by_another_process_is_seen_without_a_restart(store, tmp_path, clock):
    cli = UserStore(tmp_path, b"pepper-for-tests", clock=clock)
    cli.create("added-later", PW2)
    assert store.get("added-later") is not None and store.authenticate("added-later", PW2)


def test_concurrent_writers_do_not_lose_accounts(tmp_path, clock):
    stores = [UserStore(tmp_path, b"p", clock=clock) for _ in range(4)]
    errors = []

    def add(i):
        try:
            stores[i % 4].create(f"user{i:02d}", PW2)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=add, args=(i,)) for i in range(12)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert errors == [] and len(stores[0].list()) == 12


def test_a_stale_lock_from_a_dead_process_does_not_block_forever(store, tmp_path):
    lock = tmp_path / "users.json.lock"
    lock.write_text("")
    import os
    old = lock.stat().st_mtime - 60
    os.utime(lock, (old, old))
    store.create("after-crash", PW2)
    assert store.get("after-crash")


def test_public_view_never_includes_a_credential(store):
    shown = store.get("admin").public()
    assert set(shown) == {"user_id", "display_name", "roles", "disabled", "must_change_password", "mfa_enabled", "mfa_required", "recovery_codes_remaining", "manager"}


def test_sessions_ended_by_another_process_are_no_longer_honoured_by_a_running_one(store, tmp_path, clock):
    """`yoraito-expenses user ...` runs in another process: a session it ends must stop working in the daemon at once."""
    token = store.open_session("admin")
    assert store.resolve(token)
    other = UserStore(tmp_path, b"pepper-for-tests", clock=clock)
    assert other.revoke_user("admin") == 1
    assert store.resolve(token) is None


def test_a_session_another_process_opened_is_honoured_without_a_restart(store, tmp_path, clock):
    other = UserStore(tmp_path, b"pepper-for-tests", clock=clock)
    token = other.open_session("admin")
    assert store.resolve(token).user_id == "admin"
