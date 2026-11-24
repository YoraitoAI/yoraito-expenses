"""Accounts and sessions: who a person is, proven, not claimed.

Until now the daemon trusted the ``X-Yoraito-User`` and ``X-Yoraito-Roles`` headers, so anyone who could reach it could say
they were the CFO. This module is the other mode (``YORAITO_EXPENSES_AUTH=users``): people have accounts with passwords,
sign in to get a server-side session, and their roles come from the account store, never from the request.

Design, and why:

* **Passwords** are hashed with scrypt (memory-hard, in the Python standard library) with a random salt per account,
  checked in constant time, and rehashed on sign-in if the cost is ever raised. They are normalised (NFKC) so the same
  password typed on another keyboard matches. The policy follows NIST SP 800-63B: length (12 to 256) rather than
  composition rules, plus a refusal of the commonest passwords and of the account name. It is not a breach-list check.
* **No enumeration.** A wrong password, an unknown account and a disabled account all answer the same, take the same time
  (an unknown account still pays for a hash), and lock out the same way: failures are counted per *submitted name*, real
  or not, so locking cannot reveal which accounts exist.
* **Lockout.** Five consecutive failures lock that name for 15 minutes, doubling per further failure up to 24 hours. Locking
  an account is itself a way to annoy its owner; an admin can unlock, and the alternative (unlimited guesses) is worse.
* **Sessions** are random 256-bit tokens. Only an HMAC of the token is stored (keyed from the install key), so a copy of
  the session file cannot be replayed. A session ends after 12 hours or 2 idle hours, and is looked up against the
  *current* account every time, so disabling someone or changing their roles takes effect on their next request.
  Signing in always issues a new token (no session fixation); a password change ends every other session.
* **The last admin** cannot be disabled or demoted: that would leave nobody able to manage accounts.
* **Secrets stay out of the audit log.** Hashes and sessions live in two files (``users.json``, ``sessions.json``, owner-only
  where the platform allows); the hash-chained audit log gets who-did-what events, never a credential.

Standard library only.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
import unicodedata
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .policy import ADMIN, EMPLOYEE, ROLES

SCRYPT = {"n": 2 ** 15, "r": 8, "p": 1, "dklen": 32}  # about 32 MiB and 100 ms: enough to make guessing expensive
MIN_PASSWORD, MAX_PASSWORD = 12, 256
ATTEMPT_LIMIT = 4 * MAX_PASSWORD  # a sign-in attempt longer than any valid password is cut here, so it cannot be used to burn CPU
USER_ID = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
LOCK_AFTER, LOCK_BASE, LOCK_MAX = 5, 15 * 60, 24 * 3600
SESSION_ABSOLUTE, SESSION_IDLE, MAX_SESSIONS = 12 * 3600, 2 * 3600, 10
TOUCH_EVERY = 60  # last-seen is written at most this often, so reading a page is not a disk write
TRACKED_NAMES = 10_000  # failure counters for names that do not exist are bounded, so they cannot grow without limit

# The commonest passwords that satisfy a bare length rule, plus trivial patterns. This is a floor, not a breach check.
COMMON = {
    "password1234", "password12345", "passwordpassword", "123456789012", "1234567890123", "qwertyuiop12", "qwertyuiopas",
    "qwertyuiop123", "iloveyou1234", "letmein12345", "welcome12345", "administrator", "changeme1234", "changemenow1",
    "abcdefghijkl", "abcd12345678", "admin1234567", "yoraito12345", "expenses1234", "000000000000", "111111111111",
    "aaaaaaaaaaaa", "password!234", "p@ssw0rd1234", "p@ssword1234", "welcome1234!", "monkey123456", "football1234",
    "baseball1234", "dragon123456", "master123456", "sunshine1234", "princess1234", "trustno1trustno1",
}


class AuthError(ValueError):
    """A sign-in or account operation was refused. ``code`` is stable for callers; the message is for people."""

    def __init__(self, code: str, message: str, retry_after: int | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.retry_after = retry_after


@dataclass(frozen=True)
class User:
    user_id: str
    display_name: str
    roles: tuple[str, ...]
    disabled: bool
    must_change_password: bool
    created_at: float

    def public(self) -> dict:
        return {"user_id": self.user_id, "display_name": self.display_name or self.user_id, "roles": list(self.roles),
                "disabled": self.disabled, "must_change_password": self.must_change_password}


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _normalise(password: str) -> bytes:
    return unicodedata.normalize("NFKC", password).encode("utf-8")


def hash_password(password: str, params: dict | None = None) -> dict:
    """A storable record: the algorithm, its cost, a random salt and the derived key."""
    p = dict(params or SCRYPT)
    salt = secrets.token_bytes(16)
    key = hashlib.scrypt(_normalise(password), salt=salt, n=p["n"], r=p["r"], p=p["p"], dklen=p["dklen"], maxmem=256 * 1024 * 1024)
    return {"algo": "scrypt", **p, "salt": _b64(salt), "hash": _b64(key)}


def verify_password(password: str, record: dict) -> bool:
    """Constant-time check of ``password`` against a stored record, at the cost recorded in it."""
    if record.get("algo") != "scrypt":
        return False
    try:
        salt, expected = base64.b64decode(record["salt"]), base64.b64decode(record["hash"])
        key = hashlib.scrypt(_normalise(password), salt=salt, n=record["n"], r=record["r"], p=record["p"],
                             dklen=len(expected), maxmem=256 * 1024 * 1024)
    except (KeyError, ValueError, TypeError):
        return False
    return hmac.compare_digest(key, expected)


def needs_rehash(record: dict) -> bool:
    return any(record.get(k) != v for k, v in SCRYPT.items())


def check_password(password: str, user_id: str = "") -> None:
    """Raise :class:`AuthError` (``weak_password``) unless the password is acceptable. NIST 800-63B: length, not composition."""
    text = unicodedata.normalize("NFKC", password or "")
    if len(text) < MIN_PASSWORD:
        raise AuthError("weak_password", f"Use at least {MIN_PASSWORD} characters. A few unrelated words make a good password.")
    if len(text) > MAX_PASSWORD:
        raise AuthError("weak_password", f"Use at most {MAX_PASSWORD} characters.")
    lowered = text.lower()
    if lowered in COMMON or len(set(lowered)) <= 2:
        raise AuthError("weak_password", "That password is too common or too simple. Pick something less guessable.")
    if user_id and len(user_id) >= 4 and user_id.lower() in lowered:
        raise AuthError("weak_password", "The password must not contain the account name.")
    sequence = "abcdefghijklmnopqrstuvwxyz0123456789"
    if lowered in sequence or lowered in sequence[::-1]:  # "abcdefghijkl", "123456789012", "zyxwvutsrqpo"
        raise AuthError("weak_password", "That password is a simple sequence. Pick something less guessable.")


def valid_roles(roles) -> tuple[str, ...]:
    """The roles as a sorted tuple, always including employee. Raises :class:`AuthError` for an unknown role."""
    wanted = {str(r).strip().lower() for r in (roles or []) if str(r).strip()} | {EMPLOYEE}
    unknown = wanted - set(ROLES)
    if unknown:
        raise AuthError("bad_roles", f"unknown role(s): {', '.join(sorted(unknown))}. Roles are {', '.join(ROLES)}.")
    return tuple(sorted(wanted, key=ROLES.index))


def valid_user_id(user_id: str) -> str:
    name = (user_id or "").strip().lower()
    if not USER_ID.match(name):
        raise AuthError("bad_user", "A user name uses lowercase letters, digits, '.', '-' and '_' (up to 64), starting with a letter or digit.")
    return name


def _retry(action: Callable[[], object], attempts: int = 100, delay: float = 0.01):
    """Run ``action``, retrying briefly on ``PermissionError``.

    On Windows a file cannot be replaced or deleted while another handle (another thread's read, another process) has it
    open, which lasts a few milliseconds. Retrying for about a second is the standard answer; any other error, and a
    PermissionError that persists, still surfaces.
    """
    for attempt in range(attempts):
        try:
            return action()
        except PermissionError:
            if attempt == attempts - 1:
                raise
            time.sleep(delay)


def _atomic_write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{secrets.token_hex(4)}.tmp")  # unique, so two writers never share a temp file
    tmp.write_text(json.dumps(data, indent=1, sort_keys=True), encoding="utf-8")
    with contextlib.suppress(OSError):  # owner-only where the platform has the notion (not on Windows)
        os.chmod(tmp, 0o600)
    try:
        _retry(lambda: tmp.replace(path))
    finally:
        with contextlib.suppress(OSError):
            tmp.unlink()


class _FileLock:
    """A small cross-process mutex for ``users.json`` (the daemon and ``yoraito-expenses user ...`` can both write it)."""

    def __init__(self, path: Path, timeout: float = 10.0) -> None:
        self.path, self.timeout = path.with_suffix(path.suffix + ".lock"), timeout

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)  # the very first account is created before anything else made the folder
        deadline = time.monotonic() + self.timeout
        while True:
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.close(fd)
                return self
            except (FileExistsError, PermissionError):  # Windows reports a lock being deleted as PermissionError
                with contextlib.suppress(OSError):  # a lock older than the timeout belongs to a process that died
                    if time.time() - self.path.stat().st_mtime > self.timeout:
                        self.path.unlink()
                        continue
                if time.monotonic() > deadline:
                    raise AuthError("busy", "The account store is busy; try again.") from None
                time.sleep(0.02)

    def __exit__(self, *exc):
        with contextlib.suppress(OSError):
            _retry(self.path.unlink)


class UserStore:
    def __init__(self, directory: Path, pepper: Callable[[], bytes] | bytes, clock: Callable[[], float] = time.time,
                 audit: Callable[[str, str, str, dict], None] | None = None) -> None:
        self.users_path, self.sessions_path = Path(directory) / "users.json", Path(directory) / "sessions.json"
        self._pepper = pepper if callable(pepper) else (lambda: pepper)
        self._clock = clock
        self._audit = audit or (lambda *a: None)
        self._lock = threading.RLock()
        self._failures: OrderedDict[str, dict] = OrderedDict()
        self._dummy = hash_password("not-a-real-password-" + secrets.token_hex(8))  # so an unknown name costs a hash too
        self._cache: tuple[int, dict] | None = None
        self._sessions: dict | None = None
        self._touched: dict[str, float] = {}

    # ── files ───────────────────────────────────────────────────────────────────────────────────────────────────
    def _read_users(self) -> dict:
        """The accounts, re-read when the file changed (the CLI may have edited it while the daemon runs)."""
        try:
            stamp = _retry(lambda: self.users_path.stat().st_mtime_ns)
        except FileNotFoundError:
            return {"version": 1, "users": {}}
        if self._cache is None or self._cache[0] != stamp:
            self._cache = (stamp, json.loads(_retry(lambda: self.users_path.read_text(encoding="utf-8"))))
        return self._cache[1]

    def _mutate_users(self, change: Callable[[dict], object]):
        with self._lock, _FileLock(self.users_path):
            self._cache = None  # re-read inside the lock: another process may have written since
            data = self._read_users()
            data = json.loads(json.dumps(data))
            result = change(data)
            _atomic_write(self.users_path, data)
            self._cache = None
            return result

    def _read_sessions(self) -> dict:
        if self._sessions is None:
            try:
                self._sessions = json.loads(_retry(lambda: self.sessions_path.read_text(encoding="utf-8"))).get("sessions", {})
            except (FileNotFoundError, ValueError):
                self._sessions = {}
        return self._sessions

    def _flush_sessions(self) -> None:
        _atomic_write(self.sessions_path, {"version": 1, "sessions": self._read_sessions()})

    # ── accounts ────────────────────────────────────────────────────────────────────────────────────────────────
    @staticmethod
    def _user(user_id: str, rec: dict) -> User:
        return User(user_id, rec.get("display_name", ""), tuple(rec["roles"]), bool(rec.get("disabled")),
                    bool(rec.get("must_change_password")), float(rec.get("created_at", 0)))

    def get(self, user_id: str) -> User | None:
        with self._lock:
            rec = self._read_users()["users"].get((user_id or "").strip().lower())
            return self._user(user_id.strip().lower(), rec) if rec else None

    def list(self) -> list[User]:
        with self._lock:
            return [self._user(uid, rec) for uid, rec in sorted(self._read_users()["users"].items())]

    def count_admins(self) -> int:
        return sum(1 for u in self.list() if ADMIN in u.roles and not u.disabled)

    def create(self, user_id: str, password: str, roles=(EMPLOYEE,), *, display_name: str = "", must_change: bool = True,
               by: str = "operator") -> User:
        name, role_set = valid_user_id(user_id), valid_roles(roles)
        check_password(password, name)
        record = hash_password(password)

        def change(data: dict) -> User:
            if name in data["users"]:
                raise AuthError("exists", f"There is already an account named {name}.")
            data["users"][name] = {"display_name": display_name.strip()[:120], "roles": list(role_set), "password": record,
                                   "disabled": False, "must_change_password": bool(must_change), "created_at": self._clock(),
                                   "password_changed_at": self._clock()}
            return self._user(name, data["users"][name])

        user = self._mutate_users(change)
        self._audit("user.created", name, by, {"roles": list(role_set)})
        return user

    def _admin_would_remain(self, data: dict, user_id: str, *, roles=None, disabled=None) -> bool:
        remaining = 0
        for uid, rec in data["users"].items():
            r, d = (roles if uid == user_id and roles is not None else rec["roles"]), (disabled if uid == user_id and disabled is not None else rec.get("disabled"))
            remaining += ADMIN in r and not d
        return remaining > 0

    def set_roles(self, user_id: str, roles, *, by: str = "operator") -> User:
        name, role_set = valid_user_id(user_id), valid_roles(roles)

        def change(data: dict) -> User:
            if name not in data["users"]:
                raise AuthError("no_such_user", f"No account named {name}.")
            if not self._admin_would_remain(data, name, roles=list(role_set)):
                raise AuthError("last_admin", "That would leave no administrator. Make someone else an admin first.")
            before = data["users"][name]["roles"]
            data["users"][name]["roles"] = list(role_set)
            return self._user(name, data["users"][name]), before

        user, before = self._mutate_users(change)
        self._audit("user.roles_changed", name, by, {"from": before, "to": list(role_set)})
        return user

    def set_disabled(self, user_id: str, disabled: bool, *, by: str = "operator") -> User:
        name = valid_user_id(user_id)

        def change(data: dict) -> User:
            if name not in data["users"]:
                raise AuthError("no_such_user", f"No account named {name}.")
            if disabled and not self._admin_would_remain(data, name, disabled=True):
                raise AuthError("last_admin", "That would leave no administrator. Make someone else an admin first.")
            data["users"][name]["disabled"] = bool(disabled)
            return self._user(name, data["users"][name])

        user = self._mutate_users(change)
        if disabled:
            self.revoke_user(name)
        self._audit("user.disabled" if disabled else "user.enabled", name, by, {})
        return user

    def reset_password(self, user_id: str, new_password: str, *, must_change: bool = True, by: str = "operator") -> User:
        """Set a new password without the old one (an admin's reset, or the operator's CLI). Ends the person's sessions."""
        name = valid_user_id(user_id)
        check_password(new_password, name)
        record = hash_password(new_password)

        def change(data: dict) -> User:
            if name not in data["users"]:
                raise AuthError("no_such_user", f"No account named {name}.")
            rec = data["users"][name]
            rec.update(password=record, must_change_password=bool(must_change), password_changed_at=self._clock())
            return self._user(name, rec)

        user = self._mutate_users(change)
        self.revoke_user(name)
        self.unlock(name, by=by, quiet=True)
        self._audit("user.password_reset", name, by, {})
        return user

    def change_password(self, user_id: str, current: str, new_password: str, keep_session: str | None = None) -> User:
        """A person changing their own password: the current one is required. Their other sessions end."""
        name = valid_user_id(user_id)
        check_password(new_password, name)
        with self._lock:
            rec = self._read_users()["users"].get(name)
            if rec is None or not verify_password((current or "")[:ATTEMPT_LIMIT], rec["password"]):
                raise AuthError("invalid_credentials", "The current password is not right.")
            if verify_password(new_password, rec["password"]):
                raise AuthError("weak_password", "The new password must be different from the current one.")
        record = hash_password(new_password)

        def change(data: dict) -> User:
            data["users"][name].update(password=record, must_change_password=False, password_changed_at=self._clock())
            return self._user(name, data["users"][name])

        user = self._mutate_users(change)
        self.revoke_user(name, except_token=keep_session)
        self._audit("user.password_changed", name, name, {})
        return user

    def unlock(self, user_id: str, *, by: str = "operator", quiet: bool = False) -> None:
        with self._lock:
            self._failures.pop((user_id or "").strip().lower(), None)
        if not quiet:
            self._audit("user.unlocked", (user_id or "").strip().lower(), by, {})

    # ── signing in ──────────────────────────────────────────────────────────────────────────────────────────────
    def _locked_for(self, name: str) -> int:
        entry = self._failures.get(name)
        if entry and entry["until"] > self._clock():
            return int(entry["until"] - self._clock()) + 1
        return 0

    def _record_failure(self, name: str, known: bool) -> None:
        entry = self._failures.pop(name, None) or {"count": 0, "until": 0.0}
        entry["count"] += 1
        if entry["count"] >= LOCK_AFTER:
            entry["until"] = self._clock() + min(LOCK_BASE * 2 ** (entry["count"] - LOCK_AFTER), LOCK_MAX)
            # One audit entry per lock-out of a REAL account, not one per guess and not one per made-up name: names that do
            # not exist are locked out in memory exactly the same way (so locking cannot reveal which exist), but writing
            # them to the tamper-evident log would let anyone with network access grow it without limit.
            if entry["count"] == LOCK_AFTER and known:
                self._audit("auth.locked", name, "anonymous", {"minutes": LOCK_BASE // 60})
        self._failures[name] = entry
        while len(self._failures) > TRACKED_NAMES:
            self._failures.popitem(last=False)

    def authenticate(self, user_id: str, password: str) -> User:
        """The account if the name and password are right. Every failure is the same ``invalid_credentials``, or ``locked``."""
        name = (user_id or "").strip().lower()[:64]
        with self._lock:
            wait = self._locked_for(name)
        if wait:
            raise AuthError("locked", f"Too many failed attempts. Try again in {max(1, wait // 60)} minute(s), or ask an administrator.", wait)
        with self._lock:
            rec = self._read_users()["users"].get(name)
        attempt = (password or "")[:ATTEMPT_LIMIT]
        ok = verify_password(attempt, rec["password"] if rec else self._dummy)  # an unknown name still pays for the hash
        if not (ok and rec and not rec.get("disabled")):
            with self._lock:
                self._record_failure(name, known=rec is not None)
                wait = self._locked_for(name)
            if wait:
                raise AuthError("locked", f"Too many failed attempts. Try again in {max(1, wait // 60)} minute(s), or ask an administrator.", wait)
            raise AuthError("invalid_credentials", "That user name and password do not match.")
        with self._lock:
            self._failures.pop(name, None)
        if needs_rehash(rec["password"]):  # the cost was raised since this hash was made: upgrade it while we have the password
            new = hash_password(password)
            self._mutate_users(lambda data: data["users"][name].__setitem__("password", new))
        return self._user(name, rec)

    # ── sessions ────────────────────────────────────────────────────────────────────────────────────────────────
    def _digest(self, token: str) -> str:
        return hmac.new(self._pepper(), token.encode("utf-8"), hashlib.sha256).hexdigest()

    def open_session(self, user_id: str) -> str:
        """A new session for the account, always with a fresh token. Returns the token (shown once; only its hash is kept)."""
        token = secrets.token_urlsafe(32)
        now = self._clock()
        with self._lock:
            sessions = self._read_sessions()
            for digest in [d for d, s in sessions.items() if s["expires"] <= now]:
                del sessions[digest]
            mine = sorted((d for d, s in sessions.items() if s["user"] == user_id), key=lambda d: sessions[d]["created"])
            for digest in mine[: max(0, len(mine) - MAX_SESSIONS + 1)]:  # the oldest go first
                del sessions[digest]
            sessions[self._digest(token)] = {"user": user_id, "created": now, "last_seen": now, "expires": now + SESSION_ABSOLUTE}
            self._flush_sessions()
        self._audit("auth.login", user_id, user_id, {"method": "password"})
        return token

    def resolve(self, token: str | None) -> User | None:
        """The signed-in account for a session token, or None. Looked up against the current account every time."""
        if not token:
            return None
        digest, now = self._digest(token), self._clock()
        with self._lock:
            sessions = self._read_sessions()
            session = sessions.get(digest)
            if session is None:
                return None
            if session["expires"] <= now or session["last_seen"] + SESSION_IDLE <= now:
                del sessions[digest]
                self._flush_sessions()
                return None
            rec = self._read_users()["users"].get(session["user"])
            if rec is None or rec.get("disabled"):
                del sessions[digest]
                self._flush_sessions()
                return None
            if now - session["last_seen"] > TOUCH_EVERY:
                session["last_seen"] = now
                self._flush_sessions()
            return self._user(session["user"], rec)

    def close_session(self, token: str | None) -> None:
        if not token:
            return
        with self._lock:
            session = self._read_sessions().pop(self._digest(token), None)
            if session:
                self._flush_sessions()
        if session:
            self._audit("auth.logout", session["user"], session["user"], {})

    def revoke_user(self, user_id: str, except_token: str | None = None) -> int:
        """End every session of an account (optionally keeping one). Returns how many ended."""
        keep = self._digest(except_token) if except_token else None
        with self._lock:
            sessions = self._read_sessions()
            gone = [d for d, s in sessions.items() if s["user"] == user_id and d != keep]
            for digest in gone:
                del sessions[digest]
            if gone:
                self._flush_sessions()
            return len(gone)
