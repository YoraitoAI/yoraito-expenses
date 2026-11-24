"""Email notifications over SMTP: the person whose expense it is hears when it is approved, rejected or paid, and a
configured approvals address hears when one is submitted.

Same rules as the webhook (see ``notify.py``): off unless configured, minimal text by default (who and what happened, never the
vendor, amount or a rejection reason unless ``YORAITO_NOTIFY_DETAIL=full``), reads the log and changes nothing, delivered at
least once and in order, starting from now when first enabled.

Email-specific care:

* **Recipients are fixed by an administrator** (``YORAITO_NOTIFY_EMAILS``: ``alice=alice@example.com,...``). Nothing a user
  types ever becomes an address, so the daemon cannot be used to mail strangers. A person with no address is simply not mailed.
* **No header injection.** Addresses must be plain ``name@host`` with no spaces or line breaks, and names that appear in the
  text have control characters removed; headers are set through the standard library's message object.
* **Encrypted by default.** STARTTLS (port 587) or implicit TLS (port 465), with certificate checking. A password is never
  sent over an unencrypted connection, and no encryption at all is allowed only for localhost.
"""

from __future__ import annotations

import re
import smtplib
import ssl
from email.message import EmailMessage
from pathlib import Path

from .notify import DeliveryError, Notifier

_ADDRESS = re.compile(r"^[A-Za-z0-9._%+'-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*$")  # a single-label host (internal mail) is allowed
_CONTROL = re.compile(r"[\x00-\x1f\x7f]+")
LOCAL = ("localhost", "127.0.0.1", "::1")
TIMEOUT = 15.0


class SmtpConfig:
    def __init__(self, host: str, port: int, sender: str, security: str, user: str = "", password: str = "") -> None:
        self.host, self.port, self.sender, self.security, self.user, self.password = host, port, sender, security, user, password

    def __repr__(self) -> str:  # never shows the password
        return f"SmtpConfig({self.host}:{self.port}, {self.security}, from {self.sender})"


def _clean(text: object, n: int = 80) -> str:
    return _CONTROL.sub(" ", str(text or "")).strip()[:n]


def subject_for(ev: dict) -> str:
    return {"expense.submitted": "An expense is waiting for approval", "expense.approved": "Your expense was approved",
            "expense.rejected": "Your expense was rejected", "expense.paid": "Your expense was paid"}.get(ev["type"], "Expense update")


class EmailNotifier(Notifier):
    def __init__(self, config: SmtpConfig, people: dict[str, str], approvers: list[str], state_path: Path,
                 detail: str = "minimal", *, connect=None) -> None:
        super().__init__(lambda text: None, state_path, detail)
        self.config, self.people, self.approvers = config, people, approvers
        self.connect = connect or self._connect

    def recipients(self, ev: dict, expenses: dict[str, dict]) -> list[str]:
        if ev["type"] == "expense.submitted":
            names = self.approvers
        else:
            names = [expenses[ev["expense_id"]]["owner"]]
        return sorted({self.people[n] for n in names if n in self.people})

    def dispatch(self, text: str, ev: dict, expenses: dict[str, dict]) -> None:
        to = self.recipients(ev, expenses)
        if not to:  # nobody to tell (no address on file): handled, not retried forever
            return
        msg = EmailMessage()
        msg["From"], msg["To"], msg["Subject"] = self.config.sender, ", ".join(to), subject_for(ev)
        msg.set_content(_clean(text, 500) + "\n\nOpen Yoraito Expenses to see it.\n")
        try:
            with self.connect() as smtp:
                if self.config.user:
                    smtp.login(self.config.user, self.config.password)
                smtp.send_message(msg)
        except (smtplib.SMTPException, OSError, ssl.SSLError) as exc:
            raise DeliveryError(f"could not send the email: {type(exc).__name__}") from None

    def _connect(self):
        c = self.config
        if c.security == "ssl":
            return smtplib.SMTP_SSL(c.host, c.port, timeout=TIMEOUT, context=ssl.create_default_context())
        smtp = smtplib.SMTP(c.host, c.port, timeout=TIMEOUT)
        if c.security == "starttls":
            smtp.starttls(context=ssl.create_default_context())
        return smtp


def from_env(env: dict[str, str], state_path: Path) -> EmailNotifier | None:
    """``None`` unless ``YORAITO_NOTIFY_SMTP_HOST`` is set. A bad or unsafe setting stops startup with a clear message."""
    p = "YORAITO_NOTIFY_"
    host = (env.get(p + "SMTP_HOST") or "").strip()
    if not host:
        return None
    security = (env.get(p + "SMTP_SECURITY") or "starttls").strip().lower()
    if security not in ("starttls", "ssl", "none"):
        raise SystemExit(f"{p}SMTP_SECURITY must be starttls, ssl or none, not {security!r}")
    if security == "none" and host not in LOCAL:
        raise SystemExit(f"Email over the network must be encrypted. {p}SMTP_SECURITY=none is for localhost only.")
    user, password = (env.get(p + "SMTP_USER") or "").strip(), env.get(p + "SMTP_PASSWORD") or ""
    if user and not password:
        raise SystemExit(f"{p}SMTP_USER is set but {p}SMTP_PASSWORD is not")
    sender = (env.get(p + "SMTP_FROM") or "").strip()
    if not _ADDRESS.match(sender):
        raise SystemExit(f"{p}SMTP_FROM must be an address like expenses@example.com")
    try:
        port = int(env.get(p + "SMTP_PORT") or {"ssl": 465, "starttls": 587, "none": 25}[security])
    except ValueError:
        raise SystemExit(f"{p}SMTP_PORT must be a number") from None
    people: dict[str, str] = {}
    for pair in (env.get(p + "EMAILS") or "").split(","):
        if not pair.strip():
            continue
        name, sep, addr = pair.partition("=")
        if not sep or not name.strip() or not _ADDRESS.match(addr.strip()):
            raise SystemExit(f"{p}EMAILS must look like alice=alice@example.com,bob=bob@example.com (got {pair.strip()!r})")
        people[name.strip()] = addr.strip()
    if not people:
        raise SystemExit(f"Email notifications need {p}EMAILS: who to write to, as alice=alice@example.com,...")
    approvers = [a.strip() for a in (env.get(p + "EMAIL_APPROVERS") or "").split(",") if a.strip()]
    unknown = [a for a in approvers if a not in people]
    if unknown:
        raise SystemExit(f"{p}EMAIL_APPROVERS names someone with no address in {p}EMAILS: {', '.join(unknown)}")
    return EmailNotifier(SmtpConfig(host, port, sender, security, user, password), people, approvers, state_path,
                         env.get(p + "DETAIL", "minimal"))


class Mailer:
    """Sends one plain message to an address an administrator fixed. For mail that is not about an expense (password reset)."""

    def __init__(self, config: SmtpConfig, people: dict[str, str], *, connect=None) -> None:
        self.config, self.people = config, people
        self._notifier = EmailNotifier(config, people, [], Path("unused"), connect=connect)

    def address(self, user_id: str) -> str | None:
        return self.people.get(user_id)

    def send(self, to: str, subject: str, text: str) -> None:
        if not _ADDRESS.match(to):
            raise DeliveryError("not an address")
        msg = EmailMessage()
        msg["From"], msg["To"], msg["Subject"] = self.config.sender, to, _clean(subject, 120)
        msg.set_content(text)
        try:
            with self._notifier.connect() as smtp:
                if self.config.user:
                    smtp.login(self.config.user, self.config.password)
                smtp.send_message(msg)
        except (smtplib.SMTPException, OSError, ssl.SSLError) as exc:
            raise DeliveryError(f"could not send the email: {type(exc).__name__}") from None


def mailer_from_env(env: dict[str, str]) -> Mailer | None:
    """A mailer from the same settings as email notifications, or None when email is not set up."""
    found = from_env(env, Path("unused"))
    return Mailer(found.config, found.people) if found else None
