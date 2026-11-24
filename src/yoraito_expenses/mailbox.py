"""Receipts by email: forward a receipt to a mailbox and it arrives in your account, read-only and unattended.

Everything that comes in through an inbox is untrusted, so the rules are strict:

* The mailbox is only ever *read* (``EXAMINE`` and ``BODY.PEEK``): nothing is deleted, moved or marked seen.
* Only attachments that really are PNG, JPEG, WebP or PDF are kept (``receipts.store`` checks the bytes, not the name).
  Text, HTML and links in a message are never read or followed. Attachment count and size are capped.
* A message is accepted only from a sender an administrator mapped to an account (``SENDERS``), and, by default, only if
  the mailbox provider's own ``Authentication-Results`` says DKIM or DMARC passed. Anything else stores nothing, sends no
  reply (no backscatter), and is written to the ledger as rejected. Limit: that header is the provider's word; use a
  provider that strips a forged one, which the large ones do.
* Nothing is created from a receipt. It lands as that person's upload and is scanned; they confirm the expense.
* Each message is processed once (by Message-ID, and each file by its SHA-256), and every message seen, accepted or not,
  is in the ledger, so "did my receipt arrive?" always has an answer.
"""

from __future__ import annotations

import email
import imaplib
import json
import os
import re
import threading
from dataclasses import dataclass, field
from email import policy
from email.message import EmailMessage
from email.utils import parseaddr
from pathlib import Path
from typing import Callable

from . import receipts

INTERVAL = 300.0
MAX_MESSAGE_BYTES = 25 * 1024 * 1024
MAX_ATTACHMENTS = 5
LEDGER_LIMIT = 1000
_KINDS = ("image/png", "image/jpeg", "image/webp", "application/pdf")
_AUTH_PASS = re.compile(r"\b(dkim|dmarc)\s*=\s*pass\b", re.I)


@dataclass
class Config:
    host: str
    user: str
    password: str = field(repr=False)
    senders: dict[str, str]
    port: int = 993
    folder: str = "INBOX"
    tls: bool = True
    require_auth: bool = True
    interval: float = INTERVAL


def from_env(env: dict[str, str]) -> Config | None:
    """``None`` when no mailbox is configured. A half-configured or unsafe one stops startup with a clear message."""
    p = "YORAITO_EXPENSES_IMAP_"
    host = (env.get(p + "HOST") or "").strip()
    if not host:
        return None
    tls = (env.get(p + "TLS") or "1").strip() != "0"
    if not tls and host not in ("localhost", "127.0.0.1", "::1"):
        raise SystemExit("A mailbox over the network must use TLS. YORAITO_EXPENSES_IMAP_TLS=0 is for localhost only.")
    missing = [n for n in ("USER", "PASSWORD", "SENDERS") if not (env.get(p + n) or "").strip()]
    if missing:
        raise SystemExit("The mailbox is half set up. Also set: " + ", ".join(p + n for n in missing))
    senders: dict[str, str] = {}
    for pair in env[p + "SENDERS"].split(","):
        addr, sep, name = pair.partition("=")
        if not sep or not addr.strip() or not name.strip():
            raise SystemExit(f"{p}SENDERS must look like alice@example.com=alice,bob@example.com=bob (got {pair!r})")
        senders[addr.strip().lower()] = name.strip()
    try:
        port = int(env.get(p + "PORT") or (993 if tls else 143))
        interval = float(env.get(p + "INTERVAL") or INTERVAL)
    except ValueError:
        raise SystemExit(f"{p}PORT and {p}INTERVAL must be numbers") from None
    return Config(host, env[p + "USER"], env[p + "PASSWORD"], senders, port, (env.get(p + "FOLDER") or "INBOX").strip(),
                  tls, (env.get(p + "REQUIRE_AUTH") or "1").strip() != "0", max(30.0, interval))


def attachments(msg: EmailMessage) -> list[bytes]:
    """The bytes of each image or PDF attachment (never more than ``MAX_ATTACHMENTS``). Nothing else is read."""
    out: list[bytes] = []
    for part in msg.walk():
        if part.is_multipart() or part.get_content_type() not in _KINDS:
            continue
        data = part.get_payload(decode=True)
        if data:
            out.append(data)
        if len(out) >= MAX_ATTACHMENTS:
            break
    return out


def authenticated(msg: EmailMessage) -> bool:
    return any(_AUTH_PASS.search(str(h)) for h in msg.get_all("Authentication-Results", []))


def _clean(text: object, n: int) -> str:
    return re.sub(r"[\x00-\x1f\x7f]+", " ", str(text or "")).strip()[:n]


class Mailbox:
    """Reads new mail from a configured inbox and hands receipts to ``record(user, stored)``."""

    def __init__(self, config: Config, state_path: Path, record: Callable[[str, receipts.StoredReceipt], None],
                 *, connect: Callable[[], "imaplib.IMAP4"] | None = None) -> None:
        self.config = config
        self.path = state_path
        self.record = record
        self.connect = connect or self._connect
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self.last_error = ""

    # ── state ──
    def _load(self) -> dict:
        try:
            state = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(state, dict):
                return state
        except (OSError, ValueError):
            pass
        return {"uidvalidity": None, "last_uid": 0, "entries": []}

    def _save(self, state: dict) -> None:
        state["entries"] = state["entries"][-LEDGER_LIMIT:]
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state), encoding="utf-8")
        tmp.replace(self.path)

    def ledger(self, user: str | None = None) -> list[dict]:
        """Newest first. ``user`` limits it to what that person sent; ``None`` is everything (finance and admin)."""
        rows = self._load()["entries"]
        if user is not None:
            rows = [r for r in rows if r.get("user") == user]
        return list(reversed(rows))

    # ── one message ──
    def handle(self, raw: bytes, uid: int, state: dict) -> dict:
        msg = email.message_from_bytes(raw, policy=policy.default)
        mid = _clean(msg.get("Message-ID"), 200) or f"uid:{uid}"
        sender = parseaddr(str(msg.get("From") or ""))[1].lower()
        entry = {"uid": uid, "message_id": mid, "from": _clean(sender, 120), "subject": _clean(msg.get("Subject"), 120),
                 "date": _clean(msg.get("Date"), 60), "user": None, "outcome": "", "receipts": []}
        if any(e["message_id"] == mid and e["outcome"] != "error" for e in state["entries"]):
            entry["outcome"] = "already-seen"
            return entry
        user = self.config.senders.get(sender)
        if user is None:
            entry["outcome"] = "rejected-unknown-sender"
            return entry
        entry["user"] = user
        if self.config.require_auth and not authenticated(msg):
            entry["outcome"] = "rejected-unauthenticated"
            return entry
        files = attachments(msg)
        if not files:
            entry["outcome"] = "no-receipt-attached"
            return entry
        problems = 0
        for data in files:
            try:
                stored = receipts.store(data)
            except receipts.ReceiptError:
                problems += 1
                continue
            self.record(user, stored)
            if stored.sha256 not in entry["receipts"]:
                entry["receipts"].append(stored.sha256)
        entry["outcome"] = "stored" if entry["receipts"] else "unusable-attachment"
        return entry

    # ── one pass ──
    def poll_once(self) -> int:
        """Fetch and process everything new. Returns how many messages were looked at."""
        with self._lock:
            state = self._load()
            client = self.connect()
            seen = 0
            try:
                client.login(self.config.user, self.config.password)
                status, _ = client.select(self.config.folder, readonly=True)  # EXAMINE: nothing can be changed
                if status != "OK":
                    raise RuntimeError(f"cannot open folder {self.config.folder!r}")
                validity = _uidvalidity(client)
                if state["uidvalidity"] != validity:  # a rebuilt mailbox: UIDs mean something else now, so read again
                    state["uidvalidity"], state["last_uid"] = validity, 0  # (Message-ID stops a second copy)
                _, data = client.uid("SEARCH", None, f"UID {state['last_uid'] + 1}:*")
                uids = sorted(int(u) for u in (data[0] or b"").split() if int(u) > state["last_uid"])
                for uid in uids:
                    state["entries"].append(self._fetch_one(client, uid, state))
                    state["last_uid"] = uid  # advance past a bad message too: one cannot block the rest
                    self._save(state)
                    seen += 1
            finally:
                try:
                    client.logout()
                except Exception:  # noqa: BLE001
                    pass
            return seen

    def _fetch_one(self, client, uid: int, state: dict) -> dict:
        blank = {"uid": uid, "message_id": f"uid:{uid}", "from": "", "subject": "", "date": "", "user": None,
                 "receipts": []}
        try:
            _, size = client.uid("FETCH", str(uid), "(RFC822.SIZE)")
            m = re.search(rb"RFC822\.SIZE (\d+)", size[0] if isinstance(size[0], bytes) else size[0][0])
            if m and int(m.group(1)) > MAX_MESSAGE_BYTES:
                return {**blank, "outcome": "too-large"}
            _, parts = client.uid("FETCH", str(uid), "(BODY.PEEK[])")  # PEEK: does not mark it read
            raw = next(p[1] for p in parts if isinstance(p, tuple))
            return self.handle(raw, uid, state)
        except Exception as exc:  # noqa: BLE001 - a malformed message is a ledger line, never a crash
            return {**blank, "outcome": "error", "error": _clean(f"{type(exc).__name__}: {exc}", 160)}

    def _connect(self) -> "imaplib.IMAP4":
        c = self.config
        return imaplib.IMAP4_SSL(c.host, c.port, timeout=30) if c.tls else imaplib.IMAP4(c.host, c.port, timeout=30)

    # ── background ──
    def run_forever(self) -> None:
        while not self._stop.is_set():
            try:
                self.poll_once()
                self.last_error = ""
            except Exception as exc:  # noqa: BLE001 - a mailbox that is down is retried, not fatal
                self.last_error = _clean(f"{type(exc).__name__}: {exc}", 200)
            self._stop.wait(self.config.interval)

    def start(self) -> threading.Thread:
        t = threading.Thread(target=self.run_forever, name="mailbox", daemon=True)
        t.start()
        return t

    def stop(self) -> None:
        self._stop.set()


def _uidvalidity(client) -> int:
    _, data = client.response("UIDVALIDITY")
    return int(data[0]) if data and data[0] else 0
