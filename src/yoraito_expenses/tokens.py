"""Personal access tokens: a credential a person gives a program (an AI client, a script) so it can act as them, with less power.

A token is a long random secret shown once; only its keyed hash is kept. Presented as ``Authorization: Bearer yxp_...`` it
signs a request in as its owner, *as that account is now* (a disabled account, or changed roles, take effect at once), but never
with more than the token's scope allows:

* ``read``     look, never change: GET and HEAD only.
* ``propose``  read, and suggest changes. The only write it may make is to record a *proposal* (``POST /api/proposals``), which
               does nothing until the person approves it. This is the scope an AI client needs.
* ``full``     everything the person could do from the web, except the things below. Not available to an account whose roles
               require two-factor sign-in, because a token would sidestep the second factor.

Whatever the scope, a token can never manage credentials or accounts: it cannot create or revoke tokens, change a password,
touch two-factor sign-in, or manage users. A stolen token therefore cannot make itself permanent or lock the owner out; the
owner (or an administrator) revokes it, and changing a password, resetting two-factor or disabling the account revokes them all.

Tokens expire (90 days unless asked otherwise, 365 at most), at most ten are live per person, and each records when it was last
used, so a forgotten one is easy to spot.
"""

from __future__ import annotations

import secrets
import threading
from collections.abc import Callable
from pathlib import Path

from .users import AuthError, _atomic_write, _FileLock, _retry

PREFIX = "yxp_"
SCOPES = ("read", "propose", "full")
MAX_TOKENS = 10
DEFAULT_DAYS = 90
MAX_DAYS = 365
TOUCH_EVERY = 60  # last-used is written at most this often


def allows(scope: str, method: str, path: str) -> bool:
    """Whether a token of this scope may make this request. Credential and account management is never allowed."""
    method = method.upper()
    looking = method in ("GET", "HEAD")
    if path.startswith("/api/auth/"):
        return looking and path == "/api/auth/mode"
    if path == "/api/users" or path.startswith("/api/users/"):
        return looking  # an administrator's token may look at the accounts; managing them is for a person signed in
    if scope == "read":
        return looking
    if scope == "propose":
        return looking or (method == "POST" and path == "/api/proposals")
    return scope == "full"


class TokenStore:
    def __init__(self, path: Path, digest: Callable[[str], str], clock: Callable[[], float],
                 audit: Callable[[str, str, str, dict], None]) -> None:
        self.path, self._digest, self._clock, self._audit = Path(path), digest, clock, audit
        self._lock = threading.RLock()

    # the file is small and rarely written, so it is read fresh each time: another process (the CLI) may have revoked tokens
    def _read(self) -> dict:
        import json
        try:
            return json.loads(_retry(lambda: self.path.read_text(encoding="utf-8"))).get("tokens", {})
        except (FileNotFoundError, ValueError):
            return {}

    def _write(self, tokens: dict) -> None:
        _atomic_write(self.path, {"version": 1, "tokens": tokens})
        try:
            self.path.chmod(0o600)
        except OSError:
            pass

    @staticmethod
    def public(rec: dict, now: float) -> dict:
        return {"id": rec["id"], "name": rec["name"], "scope": rec["scope"], "created": rec["created"], "expires": rec["expires"],
                "last_used": rec.get("last_used"), "expired": rec["expires"] <= now}

    def create(self, user_id: str, name: str, scope: str, days: int | None) -> tuple[str, dict]:
        name = " ".join((name or "").split())[:60]
        if not name:
            raise AuthError("bad_token", "Give the token a name, so you can tell later what it is for.")
        if scope not in SCOPES:
            raise AuthError("bad_token", f"The scope must be one of: {', '.join(SCOPES)}.")
        days = DEFAULT_DAYS if days is None else int(days)
        if not 1 <= days <= MAX_DAYS:
            raise AuthError("bad_token", f"A token lasts between 1 and {MAX_DAYS} days.")
        now = self._clock()
        secret = PREFIX + secrets.token_urlsafe(32)
        with self._lock, _FileLock(self.path):
            tokens = self._read()
            live = [d for d, t in tokens.items() if t["user"] == user_id and t["expires"] > now]
            if len(live) >= MAX_TOKENS:
                raise AuthError("too_many_tokens", f"You already have {MAX_TOKENS} tokens. Revoke one you no longer use first.")
            for d in [d for d, t in tokens.items() if t["expires"] <= now - 30 * 86400]:  # forget long-expired ones
                del tokens[d]
            rec = {"id": "tok_" + secrets.token_hex(4), "user": user_id, "name": name, "scope": scope, "created": now,
                   "expires": now + days * 86400, "last_used": None}
            tokens[self._digest(secret)] = rec
            self._write(tokens)
        self._audit("token.created", user_id, user_id, {"token_id": rec["id"], "name": name, "scope": scope, "days": days})
        return secret, self.public(rec, now)

    def resolve(self, secret: str | None) -> dict | None:
        """The token's record if it is live, else None. The caller must still check the account."""
        if not secret or not secret.startswith(PREFIX):
            return None
        digest, now = self._digest(secret), self._clock()
        with self._lock:
            rec = self._read().get(digest)
            if rec is None or rec["expires"] <= now:
                return None
            if rec.get("last_used") is None or now - rec["last_used"] > TOUCH_EVERY:
                with _FileLock(self.path):
                    tokens = self._read()
                    if digest in tokens:
                        tokens[digest]["last_used"] = now
                        self._write(tokens)
                        rec = tokens[digest]
            return rec

    def list(self, user_id: str) -> list[dict]:
        now = self._clock()
        mine = [t for t in self._read().values() if t["user"] == user_id]
        return [self.public(t, now) for t in sorted(mine, key=lambda t: t["created"], reverse=True)]

    def revoke(self, user_id: str, token_id: str, by: str) -> bool:
        with self._lock, _FileLock(self.path):
            tokens = self._read()
            found = next((d for d, t in tokens.items() if t["user"] == user_id and t["id"] == token_id), None)
            if found is None:
                return False
            del tokens[found]
            self._write(tokens)
        self._audit("token.revoked", user_id, by, {"token_id": token_id})
        return True

    def revoke_all(self, user_id: str, by: str = "system") -> int:
        with self._lock, _FileLock(self.path):
            tokens = self._read()
            gone = [d for d, t in tokens.items() if t["user"] == user_id]
            for d in gone:
                del tokens[d]
            if gone:
                self._write(tokens)
        if gone:
            self._audit("token.revoked_all", user_id, by, {"count": len(gone)})
        return len(gone)
