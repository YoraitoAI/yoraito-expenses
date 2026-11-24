"""Password reset by email: a one-time link, sent only to an address an administrator fixed, that lets a person choose a new password.

* **Off unless set up**: it needs email (``YORAITO_NOTIFY_SMTP_*`` and ``YORAITO_NOTIFY_EMAILS``, as for notifications) and
  ``YORAITO_EXPENSES_PUBLIC_URL``, the address people open the app at. The link is built from that setting, never from the
  request's ``Host`` header, so nobody can make the app mail a link that points at their own site.
* **No hint about who exists.** Asking for a reset always gets the same answer, whether the name exists, is disabled, has no
  address on file, or is being asked too often. The email is sent in the background so even the time taken says nothing.
* **The link is a long random secret** kept only as a keyed hash, valid for 30 minutes, usable once, and the newest request
  replaces older ones. It lives in the part of the address after ``#``, which a browser never sends to any server or log.
* **Limited**: three requests an hour per account, and a ceiling across the install, so it cannot be used to flood a mailbox.
* **It is not a way around anything.** A reset changes the password only: two-factor sign-in still applies. It ends the person's
  sessions and access tokens (the usual reason to reset is that something leaked), clears a lockout, and is recorded in the log.
"""

from __future__ import annotations

import secrets
import threading
from collections import deque
from collections.abc import Callable
from pathlib import Path

from .users import _atomic_write, _FileLock, _retry

PREFIX = "yxr_"
LIFETIME = 30 * 60
PER_ACCOUNT = 3  # requests per hour
PER_HOUR_ALL = 30
HOUR = 3600


class ResetStore:
    def __init__(self, path: Path, digest: Callable[[str], str], clock: Callable[[], float]) -> None:
        self.path, self._digest, self._clock = Path(path), digest, clock
        self._lock = threading.RLock()
        self._recent: deque[float] = deque()

    def _read(self) -> dict:
        import json
        try:
            return json.loads(_retry(lambda: self.path.read_text(encoding="utf-8"))).get("resets", {})
        except (FileNotFoundError, ValueError):
            return {}

    def _write(self, resets: dict) -> None:
        _atomic_write(self.path, {"version": 1, "resets": resets})
        try:
            self.path.chmod(0o600)
        except OSError:
            pass

    def allow_request(self) -> bool:
        """The install-wide ceiling. Asking counts whether or not the name exists."""
        now = self._clock()
        with self._lock:
            while self._recent and self._recent[0] <= now - HOUR:
                self._recent.popleft()
            if len(self._recent) >= PER_HOUR_ALL:
                return False
            self._recent.append(now)
            return True

    def issue(self, user_id: str) -> str | None:
        """A new link secret for the account, replacing any older one; None if the account has asked too often this hour."""
        now = self._clock()
        with self._lock, _FileLock(self.path):
            resets = self._read()
            # one record per account; it remembers when links were asked for, so replacing a link does not reset the count
            old = next((r for r in resets.values() if r["user"] == user_id), {})
            asked = [t for t in old.get("asked", []) if t > now - HOUR]
            kept = {d: r for d, r in resets.items() if r["user"] != user_id and r["expires"] > now - HOUR}
            if len(asked) >= PER_ACCOUNT:
                if old:
                    kept[next(d for d, r in resets.items() if r["user"] == user_id)] = {**old, "asked": asked}
                self._write(kept)
                return None
            secret = PREFIX + secrets.token_urlsafe(32)
            kept[self._digest(secret)] = {"user": user_id, "created": now, "expires": now + LIFETIME, "asked": asked + [now]}
            self._write(kept)
            return secret

    def peek(self, secret: str | None) -> str | None:
        """The account a live link belongs to, without using it up."""
        rec = self._read().get(self._digest(secret)) if secret else None
        return rec["user"] if rec and rec["expires"] > self._clock() else None

    def consume(self, secret: str | None) -> str | None:
        """Use the link up. Returns the account, or None if it is unknown, expired or already used. Only one caller can win."""
        if not secret or not secret.startswith(PREFIX):
            return None
        digest, now = self._digest(secret), self._clock()
        with self._lock, _FileLock(self.path):
            resets = self._read()
            rec = resets.pop(digest, None)
            if rec is None:
                return None
            self._write(resets)
        return rec["user"] if rec["expires"] > now else None

    def revoke_all(self, user_id: str) -> None:
        """A password change by any route ends the account's pending links (the hourly count is kept)."""
        with self._lock, _FileLock(self.path):
            resets = self._read()
            gone = [d for d, r in resets.items() if r["user"] == user_id]
            for d in gone:
                resets[d]["expires"] = 0
            if gone:
                self._write(resets)


def public_url_from_env(env: dict[str, str]) -> str:
    """``YORAITO_EXPENSES_PUBLIC_URL`` (where people open the app), or "" if unset. Must be a plain http(s) address, and https
    unless it is this computer, because the link carries a secret."""
    from urllib.parse import urlsplit

    raw = (env.get("YORAITO_EXPENSES_PUBLIC_URL") or "").strip().rstrip("/")
    if not raw:
        return ""
    parts = urlsplit(raw)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.query or parts.fragment or parts.username or " " in raw:
        raise SystemExit("YORAITO_EXPENSES_PUBLIC_URL must look like https://expenses.example.com (no query, no #, no login)")
    if parts.scheme == "http" and parts.hostname not in ("localhost", "127.0.0.1", "::1"):
        raise SystemExit("YORAITO_EXPENSES_PUBLIC_URL must be https unless it is this computer: the reset link carries a secret")
    return raw


def link_for(public_url: str, secret: str) -> str:
    """The address emailed. The secret sits after ``#``, which browsers never send to a server or write in its log."""
    return f"{public_url}/#/reset?token={secret}"
