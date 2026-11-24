"""``yoraito-expenses user ...``: create the first administrator and recover accounts, from the machine itself.

Per-user sign-in has a chicken-and-egg problem (an administrator is needed to create accounts), and a locked-out
administrator needs a way back in. Both are solved by whoever controls the machine, which is who controls the data files
anyway, so this works on those files directly.

* **Passwords never touch the command line**: a hidden prompt (typed twice), or ``--password-stdin`` for scripts. A password
  in an argument would sit in shell history and in the process list.
* **It refuses while the daemon is running.** The daemon and this command would otherwise both write the account files and the
  hash-chained audit log; two writers to that chain could fork it. Stop the daemon, run the command, start it again. (Once an
  administrator exists, the web interface manages accounts and the daemon can stay up.)
* Every change is recorded in the audit log as ``operator``, without any credential.
"""

from __future__ import annotations

import getpass
import socket
import sys
from collections.abc import Callable
from typing import TextIO

from .events import EventLog
from .paths import data_root, events_path
from .users import AuthError, UserStore


def daemon_running(port: int, host: str = "127.0.0.1") -> bool:
    """Is something listening where the daemon would be?"""
    try:
        with socket.create_connection((host, port), timeout=0.3):
            return True
    except OSError:
        return False


def _read_password(args, prompt: Callable[[str], str], stdin: TextIO) -> str:
    if args.password_stdin:
        line = stdin.readline()
        if not line:
            raise AuthError("weak_password", "no password was provided on standard input")
        return line.rstrip("\r\n")
    first = prompt("Password: ")
    if prompt("Password again: ") != first:
        raise AuthError("weak_password", "The two passwords do not match.")
    return first


def run(args, *, store: UserStore | None = None, prompt: Callable[[str], str] = getpass.getpass, stdin: TextIO | None = None,
        out: Callable[[str], None] = print, running: Callable[[int], bool] = daemon_running) -> int:
    """Run one ``user`` subcommand. Returns the process exit code (0 on success)."""
    stdin = stdin or sys.stdin
    if running(args.port):
        out(f"error: the daemon is running on port {args.port}. Stop it first so the audit log has one writer, "
            "or use the Users page in the web interface if an administrator already exists.")
        return 1
    if store is None:
        log = EventLog(events_path())
        store = UserStore(data_root(), b"", audit=lambda kind, subject, actor, payload: log.append(kind, f"user:{subject}", actor, payload))
    try:
        command = args.user_command
        if command == "list":
            rows = store.list()
            if not rows:
                out("There are no accounts yet. Create the first administrator with: yoraito-expenses user add NAME --role admin")
            for u in rows:
                flags = ", ".join(f for f, on in (("disabled", u.disabled), ("must change password", u.must_change_password)) if on)
                out(f"{u.user_id:24} {','.join(u.roles):34} {u.display_name or ''}{'  [' + flags + ']' if flags else ''}")
            return 0
        if command == "add":
            user = store.create(args.name, _read_password(args, prompt, stdin), args.role or [], display_name=args.display_name or "",
                                must_change=args.must_change, by="operator")
            out(f"Created {user.user_id} ({', '.join(user.roles)}).")
        elif command == "passwd":
            user = store.reset_password(args.name, _read_password(args, prompt, stdin), must_change=args.must_change, by="operator")
            out(f"Password set for {user.user_id}; their sessions were ended.")
        elif command == "manager":
            user = store.set_manager(args.name, args.manager, by="operator")
            out(f"{user.user_id} now reports to {user.manager}." if user.manager else f"{user.user_id} no longer has a manager.")
        elif command == "roles":
            user = store.set_roles(args.name, args.roles, by="operator")
            out(f"{user.user_id} now has: {', '.join(user.roles)}.")
        elif command in ("disable", "enable"):
            user = store.set_disabled(args.name, command == "disable", by="operator")
            out(f"{user.user_id} is {'disabled' if user.disabled else 'enabled'}.")
        elif command == "mfa-reset":
            store.mfa_reset(args.name, by="operator")
            out(f"{args.name}: two-factor cleared and their sessions ended. They enrol again at their next sign-in if their role requires it.")
        elif command == "unlock":
            store.unlock(args.name, by="operator")
            out(f"{args.name}: failed-attempt count cleared.")
        else:
            out("error: choose a subcommand: add, list, passwd, roles, manager, disable, enable, unlock, mfa-reset")
            return 1
    except AuthError as error:
        out(f"error: {error}")
        return 1
    return 0
