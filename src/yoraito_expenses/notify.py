"""Optional channel notifications: tell a Slack-style webhook when an expense is submitted, decided or paid.

This is the one place data can leave the machine, so it is strict:

* **Off unless configured.** With no ``YORAITO_NOTIFY_WEBHOOK`` nothing is sent and nothing here runs.
* **Minimal by default.** A message says who and what happened ("alice's expense was approved by bob"), never the vendor,
  the amount, a rejection reason or a receipt. ``YORAITO_NOTIFY_DETAIL=full`` adds vendor and amount (and the reason) for
  a private channel the company trusts with that.
* **The URL is checked** with yoraito-core's ``netguard``: http(s) only, no credentials in the URL, and no private,
  loopback, link-local or cloud-metadata target, checked again (with a DNS lookup) at every send. Redirects are not
  followed, so a webhook cannot bounce the daemon to an internal address. Set ``YORAITO_NOTIFY_ALLOW_PRIVATE=1`` to point
  at a self-hosted receiver on your own network.
* **Reads the log, changes nothing.** What was sent is remembered as a log position in a small file; a failed send
  stops there and is tried again, so a message is delivered at least once and in order. The first time it is enabled it
  starts from now, so turning it on does not announce the whole history.
"""

from __future__ import annotations

import json
import logging
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable

from yoraito_core import netguard

log = logging.getLogger("yoraito_expenses.notify")

TIMEOUT = 5.0
MAX_PER_PASS = 50
INTERVAL = 30.0


class DeliveryError(RuntimeError):
    """The webhook did not accept a message (it is retried on the next pass)."""


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # a redirect is a failure, never followed
        return None


def message_for(ev: dict, expenses: dict[str, dict], detail: str = "minimal") -> str | None:
    """The text to send for one event, or None if it is not worth a message."""
    etype, eid, p = ev["type"], ev["expense_id"], ev["payload"]
    exp = expenses.get(eid)
    if exp is None or not etype.startswith("expense."):
        return None
    owner = exp["owner"]
    what = f"{owner}'s expense"
    if detail == "full":
        what += f" ({exp.get('vendor') or 'no vendor'}, {exp['base_amount']} {exp['base_currency']})"
    if etype == "expense.submitted":
        return f"{owner} submitted an expense for approval" + (
            f" ({exp.get('vendor') or 'no vendor'}, {exp['base_amount']} {exp['base_currency']})" if detail == "full" else "")
    if etype == "expense.approved":
        return f"{what} was approved" + (" automatically" if p.get("auto") else f" by {ev['actor']}")
    if etype == "expense.rejected":
        reason = f": {p['comment']}" if detail == "full" and p.get("comment") else ""
        return f"{what} was rejected by {ev['actor']}{reason}"
    if etype == "expense.paid":
        return f"{what} was paid"
    return None


class Webhook:
    def __init__(self, url: str, *, allow_private: bool = False, timeout: float = TIMEOUT, resolve: bool = True) -> None:
        netguard.guard_url(url, allow_private=allow_private)  # refuse a bad URL when configured, not at the first send
        self.url, self.allow_private, self.timeout, self.resolve = url.strip(), allow_private, timeout, resolve
        self._opener = urllib.request.build_opener(_NoRedirects)

    def send(self, text: str) -> None:
        try:
            netguard.check_url(self.url, allow_private=self.allow_private, resolve=self.resolve).require()
            request = urllib.request.Request(self.url, data=json.dumps({"text": text}).encode("utf-8"), method="POST",
                                             headers={"Content-Type": "application/json", "User-Agent": "yoraito-expenses"})
            with self._opener.open(request, timeout=self.timeout) as response:
                if not 200 <= response.status < 300:
                    raise DeliveryError(f"the webhook answered {response.status}")
        except DeliveryError:
            raise
        except netguard.BlockedUrl as exc:
            raise DeliveryError(f"the webhook address is not allowed: {exc}") from None
        except urllib.error.HTTPError as exc:
            raise DeliveryError(f"the webhook answered {exc.code}") from None
        except (urllib.error.URLError, OSError, ValueError) as exc:
            raise DeliveryError(f"could not reach the webhook: {exc}") from None


class Notifier:
    def __init__(self, send: Callable[[str], None], state_path: Path, detail: str = "minimal") -> None:
        self.send, self.state_path = send, Path(state_path)
        self.detail = "full" if detail == "full" else "minimal"
        self._lock = threading.Lock()
        self._stop = threading.Event()

    def dispatch(self, text: str, ev: dict, expenses: dict[str, dict]) -> None:
        """Deliver one message. A channel that needs to know who it is for (email) overrides this."""
        self.send(text)

    # the position in the log up to which everything has been dealt with
    def _load(self) -> int | None:
        try:
            n = json.loads(self.state_path.read_text(encoding="utf-8")).get("sent_through_seq")
            return n if isinstance(n, int) and n >= 0 else None
        except (OSError, ValueError, AttributeError):
            return None

    def _save(self, seq: int) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"sent_through_seq": seq}), encoding="utf-8")
        tmp.replace(self.state_path)

    def start_from_now(self, events: list[dict]) -> None:
        """On first use, skip history so enabling notifications does not announce everything that ever happened."""
        with self._lock:
            if self._load() is None:
                self._save(events[-1]["seq"] if events else 0)

    def deliver(self, events: list[dict], expenses: dict[str, dict]) -> int:
        """Send what is new, oldest first. Stops at the first failure (retried next pass). Returns how many were sent."""
        with self._lock:
            done = self._load()
            if done is None:
                done = events[-1]["seq"] if events else 0
                self._save(done)
            sent, last = 0, done
            for ev in events:
                if ev["seq"] <= done:
                    continue
                text = message_for(ev, expenses, self.detail)
                if text is not None:
                    if sent >= MAX_PER_PASS:
                        break
                    try:
                        self.dispatch(text, ev, expenses)
                    except DeliveryError as exc:
                        log.warning("notification not delivered, will retry: %s", exc)
                        break  # keep what was already sent; this one is tried again next pass
                    sent += 1
                    self._save(ev["seq"])  # right after each send, so a crash repeats at most one message
                last = ev["seq"]
            else:
                if last > done:
                    self._save(last)
            return sent

    def run_forever(self, read: Callable[[], tuple[list[dict], dict[str, dict]]], interval: float = INTERVAL) -> None:
        while not self._stop.wait(interval):
            try:
                self.deliver(*read())
            except Exception:  # a notification problem must never take the daemon down
                log.exception("notifier pass failed")

    def start(self, read: Callable[[], tuple[list[dict], dict[str, dict]]], interval: float = INTERVAL) -> threading.Thread:
        self.start_from_now(read()[0])
        thread = threading.Thread(target=self.run_forever, args=(read, interval), name="notifier", daemon=True)
        thread.start()
        return thread

    def stop(self) -> None:
        self._stop.set()


def all_from_env(env: dict[str, str], root: Path) -> list[Notifier]:
    """Every channel that is configured: the webhook and/or email. Each remembers its own place in the log."""
    from . import notify_email

    found = [from_env(env, root / "notify-state.json"), notify_email.from_env(env, root / "notify-email-state.json")]
    return [n for n in found if n is not None]


def from_env(env: dict[str, str], state_path: Path) -> Notifier | None:
    """A notifier if ``YORAITO_NOTIFY_WEBHOOK`` is set, else None (nothing is sent). A bad setting stops startup."""
    url = (env.get("YORAITO_NOTIFY_WEBHOOK") or "").strip()
    if not url:
        return None
    try:
        hook = Webhook(url, allow_private=env.get("YORAITO_NOTIFY_ALLOW_PRIVATE") == "1")
    except netguard.BlockedUrl as exc:
        raise SystemExit(f"YORAITO_NOTIFY_WEBHOOK is not allowed ({exc}); set YORAITO_NOTIFY_ALLOW_PRIVATE=1 for a private receiver") from None
    return Notifier(hook.send, state_path, env.get("YORAITO_NOTIFY_DETAIL", "minimal"))
