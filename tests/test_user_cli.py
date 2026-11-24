import io
import json
import socket
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from yoraito_expenses import cli, users
from yoraito_expenses.daemon import create_app
from yoraito_expenses.events import EventLog
from yoraito_expenses.user_cli import daemon_running, run
from yoraito_expenses.users import UserStore

PW = "correct horse battery staple"


@pytest.fixture(autouse=True)
def cheap_scrypt(monkeypatch):
    monkeypatch.setattr(users, "SCRYPT", {"n": 2 ** 4, "r": 8, "p": 1, "dklen": 32})


def make_store(tmp_path):
    log = EventLog(tmp_path / "events.jsonl")
    return UserStore(tmp_path / "auth", b"", audit=lambda kind, subject, actor, payload: log.append(kind, f"user:{subject}", actor, payload)), log


def args(**kw):
    base = dict(port=8787, user_command="list", name="", role=None, display_name="", password_stdin=False, must_change=False, roles=[])
    base.update(kw)
    return SimpleNamespace(**base)


class Cmd:
    def __init__(self, store, passwords=(PW, PW), stdin=""):
        self.store, self.out, self.asked = store, [], []
        self.answers = iter(passwords)
        self.stdin = io.StringIO(stdin)

    def __call__(self, **kw):
        code = run(args(**kw), store=self.store, prompt=lambda text: self.asked.append(text) or next(self.answers),
                   stdin=self.stdin, out=self.out.append, running=lambda port: False)
        return code, "\n".join(self.out)


def test_the_first_administrator_is_created_with_a_hidden_prompt(tmp_path):
    store, log = make_store(tmp_path)
    cmd = Cmd(store)
    code, said = cmd(user_command="add", name="Root", role=["admin"], display_name="The Admin")
    assert code == 0 and "Created root (employee, admin)" in said
    assert cmd.asked == ["Password: ", "Password again: "]  # asked twice, via the hidden-input prompt
    assert store.authenticate("root", PW).roles == ("employee", "admin")
    assert PW not in said and store.get("root").must_change_password is False  # the operator chose it: no forced change
    assert [e["type"] for e in log.read()] == ["user.created"] and log.read()[0]["actor"] == "operator"
    assert PW not in log.path.read_text()


def test_mismatched_or_weak_passwords_create_nothing(tmp_path):
    store, _ = make_store(tmp_path)
    code, said = Cmd(store, passwords=(PW, PW + "x"))(user_command="add", name="root", role=["admin"])
    assert code == 1 and "do not match" in said
    code, said = Cmd(store, passwords=("short", "short"))(user_command="add", name="root")
    assert code == 1 and "at least 12" in said
    assert store.list() == []


def test_a_password_can_come_from_standard_input_for_scripts(tmp_path):
    store, _ = make_store(tmp_path)
    cmd = Cmd(store, stdin=PW + "\r\n")
    assert cmd(user_command="add", name="ci", password_stdin=True)[0] == 0
    assert cmd.asked == [] and store.authenticate("ci", PW)
    assert Cmd(store, stdin="")(user_command="add", name="x", password_stdin=True)[0] == 1  # nothing on stdin


def test_must_change_makes_them_choose_a_new_password(tmp_path):
    store, _ = make_store(tmp_path)
    Cmd(store)(user_command="add", name="dave", must_change=True)
    assert store.get("dave").must_change_password is True


def test_list_shows_accounts_flags_and_never_a_credential(tmp_path):
    store, _ = make_store(tmp_path)
    assert "no accounts yet" in Cmd(store)(user_command="list")[1]
    Cmd(store)(user_command="add", name="root", role=["admin"])
    Cmd(store)(user_command="add", name="bob", role=["manager"], display_name="Bob B.", must_change=True)
    store.create("eve", PW, [])
    store.set_disabled("eve", True)
    code, said = Cmd(store)(user_command="list")
    assert code == 0 and "root" in said and "Bob B." in said and "must change password" in said and "disabled" in said
    assert "scrypt" not in said and PW not in said


def test_roles_passwd_disable_enable_and_unlock(tmp_path):
    store, log = make_store(tmp_path)
    Cmd(store)(user_command="add", name="root", role=["admin"])
    Cmd(store)(user_command="add", name="bob")
    assert "now has: employee, manager" in Cmd(store)(user_command="roles", name="bob", roles=["manager"])[1]
    token = store.open_session("bob")
    code, said = Cmd(store, passwords=("brand new long passphrase", "brand new long passphrase"))(user_command="passwd", name="bob")
    assert code == 0 and store.resolve(token) is None and store.authenticate("bob", "brand new long passphrase")
    assert "is disabled" in Cmd(store)(user_command="disable", name="bob")[1]
    assert "is enabled" in Cmd(store)(user_command="enable", name="bob")[1]
    assert Cmd(store)(user_command="unlock", name="bob")[0] == 0
    kinds = [e["type"] for e in log.read()]
    for wanted in ("user.roles_changed", "user.password_reset", "user.disabled", "user.enabled", "user.unlocked"):
        assert wanted in kinds, wanted
    assert all(e["actor"] == "operator" for e in log.read() if e["type"].startswith("user."))


def test_errors_are_messages_not_tracebacks(tmp_path):
    store, _ = make_store(tmp_path)
    Cmd(store)(user_command="add", name="root", role=["admin"])
    for kw in (dict(user_command="roles", name="ghost", roles=[]), dict(user_command="disable", name="ghost"),
               dict(user_command="disable", name="root"), dict(user_command="roles", name="root", roles=["finance"]),
               dict(user_command="add", name="root"), dict(user_command="add", name="bad name"), dict(user_command="roles", name="root", roles=["wizard"])):
        code, said = Cmd(store)(**kw)
        assert code == 1 and said.startswith("error:"), kw


def test_it_refuses_while_the_daemon_is_running_so_the_audit_log_has_one_writer(tmp_path):
    store, log = make_store(tmp_path)
    out = []
    code = run(args(user_command="add", name="root"), store=store, prompt=lambda _: PW, out=out.append, running=lambda port: True)
    assert code == 1 and "daemon is running" in out[0] and "one writer" in out[0]
    assert store.list() == [] and log.read() == []  # nothing was touched


def test_a_missing_subcommand_is_told_what_to_choose(tmp_path):
    store, _ = make_store(tmp_path)
    code, said = Cmd(store)(user_command=None)
    assert code == 1 and "choose a subcommand" in said


def test_daemon_running_detects_a_listener():
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        assert daemon_running(server.getsockname()[1]) is True
    free = socket.socket()
    free.bind(("127.0.0.1", 0))
    port = free.getsockname()[1]
    free.close()
    assert daemon_running(port) is False


def test_the_real_command_line_is_wired_and_never_takes_a_password_as_an_argument(capsys, monkeypatch, tmp_path):
    monkeypatch.setenv("YORAITO_EXPENSES_HOME", str(tmp_path / "home"))
    monkeypatch.setattr("yoraito_expenses.user_cli.daemon_running", lambda port: False)
    assert cli.main(["user", "list"]) == 0 and "no accounts yet" in capsys.readouterr().out
    monkeypatch.setattr("sys.stdin", io.StringIO(PW + "\n"))
    assert cli.main(["user", "add", "root", "--role", "admin", "--password-stdin"]) == 0
    assert cli.main(["user", "list"]) == 0 and "root" in capsys.readouterr().out
    with pytest.raises(SystemExit):  # there is no --password argument at all
        cli.main(["user", "add", "x", "--password", "hunter2hunter2"])


def test_a_created_administrator_can_sign_in_over_http_end_to_end(tmp_path, svc):
    """The whole bootstrap: create the first admin from the machine, start in users mode, sign in, and manage accounts."""
    store = UserStore(tmp_path / "auth", b"p")
    assert Cmd(store)(user_command="add", name="root", role=["admin"])[0] == 0
    client = TestClient(create_app(svc, port=8787, users=store), base_url="http://127.0.0.1:8787")
    assert client.get("/api/me").status_code == 401
    login = client.post("/api/auth/login", json={"user": "root", "password": PW})
    assert login.status_code == 200 and login.json()["user"]["roles"] == ["employee", "admin"]
    made = client.post("/api/users", json={"user_id": "alice", "password": "another long passphrase", "roles": []})
    assert made.status_code == 201
    assert json.loads((tmp_path / "auth" / "users.json").read_text())["users"]["alice"]["must_change_password"] is True


def test_mfa_reset_clears_two_factor_from_the_machine_for_a_lost_phone(tmp_path):
    from yoraito_core.crypto import EnvelopeCipher, StaticKeyProvider

    from yoraito_expenses import totp

    log = EventLog(tmp_path / "events.jsonl")
    audit = lambda kind, subject, actor, payload: log.append(kind, f"user:{subject}", actor, payload)  # noqa: E731
    cipher = EnvelopeCipher(StaticKeyProvider({"k": b"k" * 32}, "k"))
    daemon_side = UserStore(tmp_path / "auth", b"p", cipher=cipher, audit=audit)
    daemon_side.create("alice", PW, [], must_change=False)
    setup = daemon_side.mfa_begin("alice")
    daemon_side.mfa_enable("alice", totp.code_at(totp.from_base32(setup["secret"]), __import__("time").time()))
    token = daemon_side.open_session("alice")
    assert daemon_side.get("alice").mfa_enabled

    cli_side = UserStore(tmp_path / "auth", b"", audit=audit)  # the command has no cipher: clearing needs none
    out = []
    code = run(args(user_command="mfa-reset", name="alice"), store=cli_side, out=out.append, running=lambda port: False)
    assert code == 0 and "two-factor cleared" in out[0]
    assert daemon_side.get("alice").mfa_enabled is False and daemon_side.resolve(token) is None
    assert log.read()[-1]["type"] == "user.mfa_reset" and log.read()[-1]["actor"] == "operator"
    out.clear()
    assert run(args(user_command="mfa-reset", name="ghost"), store=cli_side, out=out.append, running=lambda port: False) == 1
    assert out[0].startswith("error:")
