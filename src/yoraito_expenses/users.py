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
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

from yoraito_core.crypto import EnvelopeCipher

from . import totp
from .policy import ADMIN, EMPLOYEE, ROLES

SCRYPT = {"n": 2 ** 15, "r": 8, "p": 1, "dklen": 32}  # about 32 MiB and 100 ms: enough to make guessing expensive
MIN_PASSWORD, MAX_PASSWORD = 12, 256
ATTEMPT_LIMIT = 4 * MAX_PASSWORD  # a sign-in attempt longer than any valid password is cut here, so it cannot be used to burn CPU
USER_ID = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
LOCK_AFTER, LOCK_BASE, LOCK_MAX = 5, 15 * 60, 24 * 3600
SESSION_ABSOLUTE, SESSION_IDLE, MAX_SESSIONS = 12 * 3600, 2 * 3600, 10
APPROVING = frozenset({"manager", "finance", "cfo", "admin"})  # roles that can approve, so can be someone's manager
TOUCH_EVERY = 60  # last-seen is written at most this often, so reading a page is not a disk write
CHALLENGE_TTL, CHALLENGE_ATTEMPTS, MAX_CHALLENGES = 5 * 60, 5, 1000  # the second step of signing in
RECOVERY_CODES = 10
RECOVERY_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no 0/O, 1/I/L: they are read aloud and copied by hand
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
    mfa_enabled: bool = False
    mfa_required: bool = False  # their roles require two-factor sign-in
    recovery_remaining: int = 0
    manager: str | None = None  # who this person reports to (see UserStore.chain_of)

    def public(self) -> dict:
        return {"user_id": self.user_id, "display_name": self.display_name or self.user_id, "roles": list(self.roles),
                "disabled": self.disabled, "must_change_password": self.must_change_password, "mfa_enabled": self.mfa_enabled,
                "mfa_required": self.mfa_required, "recovery_codes_remaining": self.recovery_remaining, "manager": self.manager}


def new_recovery_codes(count: int = RECOVERY_CODES) -> list[str]:
    """One-time codes for when the phone is lost: 10 characters (about 49 bits) from a CSPRNG, shown as ABCDE-FGHJK."""
    out = []
    for _ in range(count):
        raw = "".join(secrets.choice(RECOVERY_ALPHABET) for _ in range(10))
        out.append(f"{raw[:5]}-{raw[5:]}")
    return out


def normalise_recovery(text: str) -> str:
    return "".join(str(text).split()).replace("-", "").upper()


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
                 audit: Callable[[str, str, str, dict], None] | None = None, cipher: EnvelopeCipher | None = None,
                 mfa_required_roles: Iterable[str] = (), mfa_issuer: str = "Yoraito Expenses") -> None:
        self.users_path, self.sessions_path = Path(directory) / "users.json", Path(directory) / "sessions.json"
        self._pepper = pepper if callable(pepper) else (lambda: pepper)
        self._clock = clock
        self._audit = audit or (lambda *a: None)
        self._lock = threading.RLock()
        self._failures: OrderedDict[str, dict] = OrderedDict()
        self._dummy = hash_password("not-a-real-password-" + secrets.token_hex(8))  # so an unknown name costs a hash too
        self._cache: tuple[int, dict] | None = None
        self._sessions: dict | None = None
        self._sessions_seen: int | None = None  # the session file's timestamp when it was last read or written here
        self._touched: dict[str, float] = {}
        self._cipher = cipher  # None: two-factor is unavailable (its secrets are never stored unencrypted)
        self._mfa_required = frozenset(r.strip().lower() for r in mfa_required_roles if r.strip())
        self._mfa_issuer = mfa_issuer
        self._challenges: OrderedDict[str, dict] = OrderedDict()
        from .tokens import TokenStore  # here, not at the top: tokens.py uses this module's file helpers

        self.tokens = TokenStore(Path(directory) / "tokens.json", self._token_digest, clock, lambda *a: self._audit(*a))
        from .resets import ResetStore

        self.resets = ResetStore(Path(directory) / "password-resets.json", self._reset_digest, clock)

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

    def _sessions_stamp(self) -> int | None:
        try:
            return _retry(lambda: self.sessions_path.stat().st_mtime_ns)
        except FileNotFoundError:
            return None

    def _read_sessions(self) -> dict:
        """The live sessions, re-read when the file changed: ``yoraito-expenses user ...`` (another process) can end sessions
        while the daemon runs, and the daemon must then stop honouring them rather than serve a stale copy."""
        stamp = self._sessions_stamp()
        if self._sessions is None or stamp != self._sessions_seen:
            try:
                self._sessions = json.loads(_retry(lambda: self.sessions_path.read_text(encoding="utf-8"))).get("sessions", {})
            except (FileNotFoundError, ValueError):
                self._sessions = {}
            self._sessions_seen = stamp
        return self._sessions

    def _flush_sessions(self) -> None:
        _atomic_write(self.sessions_path, {"version": 1, "sessions": self._read_sessions()})
        self._sessions_seen = self._sessions_stamp()

    # ── accounts ────────────────────────────────────────────────────────────────────────────────────────────────
    def _user(self, user_id: str, rec: dict) -> User:
        mfa = rec.get("mfa") or {}
        enabled = bool(mfa.get("enabled"))
        return User(user_id, rec.get("display_name", ""), tuple(rec["roles"]), bool(rec.get("disabled")),
                    bool(rec.get("must_change_password")), float(rec.get("created_at", 0)), enabled,
                    bool(self._mfa_required & set(rec["roles"])), len(mfa.get("recovery", [])) if enabled else 0, rec.get("manager") or None)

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

    # ── who reports to whom ──
    def set_manager(self, user_id: str, manager_id: str | None, *, by: str = "operator") -> User:
        """Say who ``user_id`` reports to (``None`` clears it). A manager must be a real, enabled account that can approve
        (manager, finance, CFO or admin), and the chain of managers can never loop back to the person."""
        name = valid_user_id(user_id)
        boss = valid_user_id(manager_id) if manager_id else None

        def change(data: dict) -> tuple[User, str | None]:
            people = data["users"]
            if name not in people:
                raise AuthError("no_such_user", f"No account named {name}.")
            if boss is not None:
                if boss == name:
                    raise AuthError("bad_manager", "Nobody can be their own manager.")
                if boss not in people or people[boss].get("disabled"):
                    raise AuthError("bad_manager", f"{boss} is not an enabled account.")
                if not (APPROVING & set(people[boss]["roles"])):
                    raise AuthError("bad_manager", f"{boss} cannot approve expenses, so cannot be anyone's manager. Give them the manager role first.")
                walk, seen = boss, set()
                while walk and walk not in seen:  # going up from the new manager must never reach this person
                    if walk == name:
                        raise AuthError("bad_manager", f"That would make {name} their own manager through the chain above {boss}.")
                    seen.add(walk)
                    walk = people.get(walk, {}).get("manager")
            before = people[name].get("manager")
            if boss is None:
                people[name].pop("manager", None)
            else:
                people[name]["manager"] = boss
            return self._user(name, people[name]), before

        user, before = self._mutate_users(change)
        self._audit("user.manager_set", name, by, {"from": before, "to": boss})
        return user

    def manager_of(self, user_id: str) -> str | None:
        with self._lock:
            return self._read_users()["users"].get(user_id, {}).get("manager") or None

    def chain_of(self, user_id: str) -> list[str]:
        """Everyone above this person, nearest first, who can act today: enabled and still holding an approving role. A manager who
        no longer can is passed over (their own manager still counts), so a stale link never strands a team. Empty means nobody
        has been assigned, and the person's expenses are handled as they always were."""
        out: list[str] = []
        with self._lock:
            people = self._read_users()["users"]
            walk, seen = people.get(user_id, {}).get("manager"), set()
            while walk and walk not in seen and len(seen) < 25:
                seen.add(walk)
                rec = people.get(walk)
                if rec is None:
                    break
                if not rec.get("disabled") and APPROVING & set(rec["roles"]):
                    out.append(walk)
                walk = rec.get("manager")
        return out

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
        if not (rec.get("mfa") or {}).get("enabled"):
            # A right password ends the failure count only when that is the whole sign-in. With two-factor on it is half of it:
            # clearing here would let someone who knows the password guess codes forever (five guesses, re-enter the password,
            # five more), so the count is cleared only when the code is right too (see complete_challenge).
            with self._lock:
                self._failures.pop(name, None)
        if needs_rehash(rec["password"]):  # the cost was raised since this hash was made: upgrade it while we have the password
            new = hash_password(password)
            self._mutate_users(lambda data: data["users"][name].__setitem__("password", new))
        return self._user(name, rec)

    # ── two-factor ──────────────────────────────────────────────────────────────────────────────────────────────
    @staticmethod
    def _aad(user_id: str) -> bytes:
        return b"yoraito-expenses/mfa/" + user_id.encode("utf-8")

    def _seal(self, user_id: str, secret: bytes) -> dict:
        """The TOTP secret, encrypted (AES-256-GCM) and bound to this account, so it can neither be read from a copy of the
        file nor moved to another account."""
        if self._cipher is None:
            raise AuthError("mfa_unavailable", "Two-factor sign-in is not available on this install.")
        return self._cipher.encrypt(secret, aad=self._aad(user_id))

    def _unseal(self, user_id: str, envelope: dict) -> bytes:
        if self._cipher is None:
            raise AuthError("mfa_unavailable", "Two-factor sign-in is not available on this install.")
        try:
            return self._cipher.decrypt(envelope, aad=self._aad(user_id))
        except Exception:  # noqa: BLE001 - a changed install key, a moved or damaged secret: all the same to the person
            raise AuthError("mfa_unreadable", "This account's two-factor secret cannot be read (the install key changed?). "
                                              "An administrator must reset two-factor for it.") from None

    def _recovery_digest(self, code: str) -> str:
        return hmac.new(self._pepper(), b"recovery:" + normalise_recovery(code).encode("utf-8"), hashlib.sha256).hexdigest()

    def mfa_enabled(self, user_id: str) -> bool:
        user = self.get(user_id)
        return bool(user and user.mfa_enabled)

    def mfa_begin(self, user_id: str) -> dict:
        """Start enrolling: a fresh secret, kept (encrypted) as *pending* until a code from the app proves it works. Returns
        what the person needs to add it to their authenticator app: the secret as text and the otpauth link."""
        name = valid_user_id(user_id)
        secret = totp.new_secret()
        sealed = self._seal(name, secret)

        def change(data: dict) -> None:
            rec = data["users"].get(name)
            if rec is None:
                raise AuthError("no_such_user", f"No account named {name}.")
            if (rec.get("mfa") or {}).get("enabled"):
                raise AuthError("mfa_enabled", "Two-factor sign-in is already on for this account.")
            rec["mfa_pending"] = {"secret": sealed, "created_at": self._clock()}

        self._mutate_users(change)
        return {"secret": totp.to_base32(secret), "uri": totp.otpauth_uri(self._mfa_issuer, name, secret), "issuer": self._mfa_issuer}

    def mfa_enable(self, user_id: str, code: str) -> list[str]:
        """Finish enrolling with a code from the app. Turns two-factor on and returns the one-time recovery codes (shown once)."""
        name = valid_user_id(user_id)
        codes = new_recovery_codes()
        hashes = [self._recovery_digest(c) for c in codes]

        def change(data: dict):
            rec = data["users"].get(name)
            pending = (rec or {}).get("mfa_pending")
            if not pending:
                raise AuthError("mfa_not_started", "Start two-factor setup first.")
            secret = self._unseal(name, pending["secret"])
            step = totp.verify(secret, code, self._clock())
            if step is None:
                return None
            rec["mfa"] = {"enabled": True, "secret": pending["secret"], "last_step": step, "recovery": hashes, "enrolled_at": self._clock()}
            del rec["mfa_pending"]
            return True

        if not self._mutate_users(change):
            raise AuthError("invalid_code", "That code is not right. Check the clock on your phone and try the next one.")
        self._audit("user.mfa_enabled", name, name, {})
        return codes

    def _second_factor(self, name: str, code: str) -> tuple[str, int | None] | None:
        """Check a code against the account, atomically: ``("totp", None)``, ``("recovery", codes left)`` or None.

        Done under the account-file lock, so two sign-ins racing with the same code cannot both succeed (replay), and a
        recovery code is removed in the same step that accepts it."""
        def change(data: dict):
            rec = data["users"].get(name)
            mfa = (rec or {}).get("mfa")
            if not rec or rec.get("disabled") or not mfa or not mfa.get("enabled"):
                return None
            step = totp.verify(self._unseal(name, mfa["secret"]), code, self._clock(), int(mfa.get("last_step", -1)))
            if step is not None:
                mfa["last_step"] = step
                return ("totp", None)
            if normalise_recovery(code) and len(normalise_recovery(code)) == 10:
                wanted, hit = self._recovery_digest(code), None
                for stored in mfa.get("recovery", []):  # every one is compared, in constant time, with no early exit
                    if hmac.compare_digest(stored, wanted):
                        hit = stored
                if hit is not None:
                    mfa["recovery"].remove(hit)
                    return ("recovery", len(mfa["recovery"]))
            return None

        return self._mutate_users(change)

    def begin_challenge(self, user_id: str) -> str:
        """The second step of signing in, after the password was right: a short-lived token the code must come back with."""
        token, now = secrets.token_urlsafe(32), self._clock()
        with self._lock:
            for digest in [d for d, c in self._challenges.items() if c["expires"] <= now]:
                del self._challenges[digest]
            while len(self._challenges) >= MAX_CHALLENGES:
                self._challenges.popitem(last=False)
            self._challenges[self._digest("challenge:" + token)] = {"user": user_id, "expires": now + CHALLENGE_TTL, "attempts": 0}
        return token

    def complete_challenge(self, token: str, code: str) -> tuple[User, str]:
        """The account and how it proved itself (``totp`` or ``recovery``), or an :class:`AuthError`.

        A wrong code counts against the same name-level lockout as a wrong password, and a challenge allows only a few tries,
        so six digits cannot be ground through by guessing."""
        digest, now = self._digest("challenge:" + (token or "")), self._clock()
        with self._lock:
            challenge = self._challenges.get(digest)
            if challenge is None or challenge["expires"] <= now:
                self._challenges.pop(digest, None)
                raise AuthError("challenge_expired", "That sign-in timed out. Enter your password again.")
            name = challenge["user"]
            wait = self._locked_for(name)
            if wait:
                del self._challenges[digest]
                raise AuthError("locked", f"Too many failed attempts. Try again in {max(1, wait // 60)} minute(s), or ask an administrator.", wait)
        found = self._second_factor(name, code or "")
        with self._lock:
            if found is None:
                challenge["attempts"] += 1
                self._record_failure(name, known=True)
                wait = self._locked_for(name)
                spent = bool(wait) or challenge["attempts"] >= CHALLENGE_ATTEMPTS
                if spent:
                    self._challenges.pop(digest, None)
                if wait:
                    raise AuthError("locked", f"Too many failed attempts. Try again in {max(1, wait // 60)} minute(s), or ask an administrator.", wait)
                raise AuthError("invalid_code", "That code is not right." + (" Enter your password again to start over." if spent else ""))
            self._challenges.pop(digest, None)
            self._failures.pop(name, None)
        user = self.get(name)
        if user is None or user.disabled:
            raise AuthError("invalid_credentials", "That user name and password do not match.")
        if found[0] == "recovery":
            self._audit("auth.recovery_used", name, name, {"remaining": found[1]})
        return user, found[0]

    def _password_and_code(self, user_id: str, password: str, code: str) -> str:
        """Re-prove who is asking for a sensitive two-factor change: their password AND a current code. Returns the name."""
        name = valid_user_id(user_id)
        with self._lock:
            rec = self._read_users()["users"].get(name)
        if rec is None or not verify_password((password or "")[:ATTEMPT_LIMIT], rec["password"]):
            raise AuthError("invalid_credentials", "The password is not right.")
        if self._second_factor(name, code or "") is None:
            raise AuthError("invalid_code", "That code is not right.")
        return name

    def mfa_disable(self, user_id: str, password: str, code: str) -> User:
        """Turn two-factor off, with the password and a current code. Refused for roles that require it."""
        name = valid_user_id(user_id)
        user = self.get(name)
        if user is not None and user.mfa_required:
            raise AuthError("mfa_required", "Your role requires two-factor sign-in, so it cannot be turned off.")
        self._password_and_code(name, password, code)

        def change(data: dict) -> User:
            data["users"][name].pop("mfa", None)
            data["users"][name].pop("mfa_pending", None)
            return self._user(name, data["users"][name])

        result = self._mutate_users(change)
        self._audit("user.mfa_disabled", name, name, {})
        return result

    def mfa_new_recovery_codes(self, user_id: str, password: str, code: str) -> list[str]:
        """Replace the recovery codes (the old ones stop working). Needs the password and a current code."""
        name = self._password_and_code(user_id, password, code)
        codes = new_recovery_codes()
        hashes = [self._recovery_digest(c) for c in codes]
        self._mutate_users(lambda data: data["users"][name]["mfa"].__setitem__("recovery", hashes))
        self._audit("user.recovery_regenerated", name, name, {})
        return codes

    def mfa_reset(self, user_id: str, *, by: str = "operator") -> User:
        """An administrator (or the operator) clears someone's two-factor, for a lost phone and lost recovery codes. Ends their
        sessions; they enrol again at their next sign-in if their role requires it."""
        name = valid_user_id(user_id)

        def change(data: dict) -> User:
            rec = data["users"].get(name)
            if rec is None:
                raise AuthError("no_such_user", f"No account named {name}.")
            rec.pop("mfa", None)
            rec.pop("mfa_pending", None)
            return self._user(name, rec)

        user = self._mutate_users(change)
        self.revoke_user(name)
        self._audit("user.mfa_reset", name, by, {})
        return user

    # ── sessions ────────────────────────────────────────────────────────────────────────────────────────────────
    def _digest(self, token: str) -> str:
        return hmac.new(self._pepper(), token.encode("utf-8"), hashlib.sha256).hexdigest()

    def _token_digest(self, token: str) -> str:
        # its own domain: a session token can never be mistaken for an access token, nor the reverse
        return hmac.new(self._pepper(), b"access-token:" + token.encode("utf-8"), hashlib.sha256).hexdigest()

    def _reset_digest(self, token: str) -> str:
        return hmac.new(self._pepper(), b"password-reset:" + token.encode("utf-8"), hashlib.sha256).hexdigest()

    # ── password reset by email (see resets.py) ──
    def request_reset(self, user_id: str) -> str | None:
        """A reset link secret for an account that can use one (it exists and is enabled), or None. The caller must not say which."""
        try:
            name = valid_user_id(user_id)
        except AuthError:
            return None
        user = self.get(name)
        if user is None or user.disabled:
            return None
        secret = self.resets.issue(name)
        if secret is not None:
            self._audit("user.reset_requested", name, name, {})
        return secret

    def complete_reset(self, secret: str, new_password: str) -> User:
        """Choose a new password with a reset link. A password that is too weak does not use the link up. Two-factor still applies."""
        who = self.resets.peek(secret)
        if who is None:
            raise AuthError("invalid_reset", "This link has expired or has already been used. Ask for a new one.")
        check_password(new_password, who)
        who = self.resets.consume(secret)  # exactly one caller gets here with the link
        if who is None:
            raise AuthError("invalid_reset", "This link has expired or has already been used. Ask for a new one.")
        user = self.get(who)
        if user is None or user.disabled:
            raise AuthError("invalid_reset", "This link has expired or has already been used. Ask for a new one.")
        return self.reset_password(who, new_password, must_change=False, by="reset-link")

    # ── personal access tokens (see tokens.py) ──
    def create_token(self, user_id: str, name: str, scope: str, days: int | None = None) -> tuple[str, dict]:
        """A new access token for the account. ``full`` is refused to an account whose roles require two-factor sign-in."""
        user = self.get(user_id)
        if user is None or user.disabled:
            raise AuthError("no_such_user", "No such account.")
        if scope == "full" and user.mfa_required:
            raise AuthError("bad_token", "Your role requires two-factor sign-in, and a full-access token would sidestep it. "
                            "Use a read or propose token.")
        return self.tokens.create(user_id, name, scope, days)

    def resolve_token(self, secret: str | None) -> tuple[User, dict] | None:
        """The account and token for a bearer secret, or None. The account is read as it is now: disabled means refused."""
        rec = self.tokens.resolve(secret)
        if rec is None:
            return None
        with self._lock:
            row = self._read_users()["users"].get(rec["user"])
            if row is None or row.get("disabled"):
                return None
            return self._user(rec["user"], row), rec

    def open_session(self, user_id: str, method: str = "password") -> str:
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
        self._audit("auth.login", user_id, user_id, {"method": method})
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
        # a changed or reset password, a disabled account or a reset second factor also ends every access token: the usual reason
        # is that something may have leaked, and a token must not outlive the credential it was issued under
        self.resets.revoke_all(user_id)  # a reset link must not outlive the password change that made it unnecessary
        return len(gone) + self.tokens.revoke_all(user_id, "system")
