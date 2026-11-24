"""Email notifications: the right people, minimal text, no header injection, encrypted unless local, retried on failure."""

import imaplib
import smtplib
import socket
import uuid
from datetime import date

import pytest
from conftest import ALICE, BOB, CAROL

from yoraito_expenses import notify, notify_email
from yoraito_expenses.notify import DeliveryError
from yoraito_expenses.notify_email import EmailNotifier, SmtpConfig

NOV = date(2026, 11, 10)
P = "YORAITO_NOTIFY_"
PEOPLE = {"alice": "alice@example.com", "bob": "bob@example.com", "carol": "carol@example.com"}


class FakeSMTP:
    def __init__(self, sent, fail=None):
        self.sent, self.fail, self.logins = sent, fail, []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def login(self, u, p):
        self.logins.append((u, p))

    def send_message(self, msg):
        if self.fail:
            raise self.fail
        self.sent.append(msg)


def make(tmp_path, sent, approvers=("bob",), detail="minimal", fail=None, user=""):
    cfg = SmtpConfig("smtp.example.com", 587, "expenses@example.com", "starttls", user, "pw" if user else "")
    return EmailNotifier(cfg, PEOPLE, list(approvers), tmp_path / "state.json", detail, connect=lambda: FakeSMTP(sent, fail))


def submitted(svc, vendor="Secret Clinic", amount="480.50"):
    eid = svc.create(ALICE, amount, "USD", vendor, NOV, receipt_sha256="ab" * 32)["id"]
    svc.submit(ALICE, eid)
    return eid


def run(svc, n):
    return n.deliver(svc.log.read(), svc.all())


def test_approvers_hear_of_a_submission_and_the_owner_hears_of_the_decision(svc, tmp_path):
    sent = []
    n = make(tmp_path, sent)
    n.start_from_now([])
    eid = submitted(svc)
    svc.approve(BOB, eid)
    run(svc, n)
    assert [(m["To"], m["Subject"]) for m in sent] == [("bob@example.com", "An expense is waiting for approval"),
                                                       ("alice@example.com", "Your expense was approved")]


def test_default_text_never_carries_the_vendor_or_amount_but_full_detail_does(svc, tmp_path):
    sent = []
    n = make(tmp_path, sent)
    n.start_from_now([])
    submitted(svc)
    run(svc, n)
    body = sent[0].get_content()
    assert "alice submitted an expense for approval" in body and "Secret Clinic" not in body and "480" not in body
    sent2 = []
    n2 = make(tmp_path / "x", sent2, detail="full")
    n2.start_from_now([])
    submitted(svc, vendor="Visible Cafe")
    run(svc, n2)
    assert "Visible Cafe" in sent2[-1].get_content()


def test_a_person_with_no_address_is_not_mailed_and_is_not_retried_forever(svc, tmp_path):
    sent = []
    n = make(tmp_path, sent, approvers=())  # nobody to tell about submissions
    n.start_from_now([])
    submitted(svc)
    assert run(svc, n) == 1 and sent == []
    assert run(svc, n) == 0  # remembered


def test_a_failed_send_is_retried_and_credentials_are_used(svc, tmp_path):
    sent = []
    n = make(tmp_path, sent, fail=smtplib.SMTPServerDisconnected("down"), user="smtpuser")
    n.start_from_now([])
    submitted(svc)
    assert run(svc, n) == 0 and sent == []
    n.connect = lambda: FakeSMTP(sent)
    assert run(svc, n) == 1 and len(sent) == 1


def test_an_error_message_never_contains_the_password(svc, tmp_path):
    n = make(tmp_path, [], fail=smtplib.SMTPAuthenticationError(535, b"bad pw"), user="u")
    with pytest.raises(DeliveryError) as e:
        n.dispatch("x", {"type": "expense.submitted", "expense_id": "e"}, {"e": {"owner": "alice"}})
    assert "pw" not in str(e.value) and "535" not in str(e.value)


def test_control_characters_cannot_split_a_header_or_the_body(tmp_path):
    sent = []
    n = make(tmp_path, sent)
    n.dispatch("hello\r\nBcc: evil@example.com\r\n\r\nspam", {"type": "expense.approved", "expense_id": "e"}, {"e": {"owner": "alice"}})
    msg = sent[0]
    assert msg["Bcc"] is None and msg["To"] == "alice@example.com"
    first_paragraph = msg.get_content().split("\n\n")[0]
    assert "\n" not in first_paragraph and "Bcc: evil@example.com spam" in first_paragraph  # one flat line
    assert [k for k in msg.keys() if k.lower() == "bcc"] == []


def test_config_from_env(tmp_path):
    s = tmp_path / "s.json"
    base = {P + "SMTP_HOST": "smtp.example.com", P + "SMTP_FROM": "expenses@example.com", P + "EMAILS": "alice=alice@example.com,bob=bob@example.com",
            P + "EMAIL_APPROVERS": "bob"}
    assert notify_email.from_env({}, s) is None
    n = notify_email.from_env(base, s)
    assert n.config.port == 587 and n.config.security == "starttls" and n.approvers == ["bob"]
    assert notify_email.from_env({**base, P + "SMTP_SECURITY": "ssl"}, s).config.port == 465
    bad = [({**base, P + "SMTP_SECURITY": "none"}, "encrypted"), ({**base, P + "SMTP_SECURITY": "plain"}, "SMTP_SECURITY"),
           ({**base, P + "SMTP_FROM": "not an address"}, "SMTP_FROM"), ({**base, P + "SMTP_FROM": "a@b.c\r\nBcc: x@y.z"}, "SMTP_FROM"),
           ({**base, P + "EMAILS": "alice=bad address"}, "EMAILS"), ({**base, P + "EMAILS": ""}, "EMAILS"),
           ({**base, P + "EMAIL_APPROVERS": "zed"}, "no address"), ({**base, P + "SMTP_USER": "u"}, "SMTP_PASSWORD")]
    for env, word in bad:
        with pytest.raises(SystemExit, match=word):
            notify_email.from_env(env, s)
    assert notify_email.from_env({**base, P + "SMTP_HOST": "localhost", P + "SMTP_SECURITY": "none"}, s).config.port == 25
    assert "hunter2" not in repr(SmtpConfig("h", 1, "a@b.c", "ssl", "u", "hunter2"))


def test_all_from_env_starts_each_configured_channel(tmp_path):
    base = {P + "SMTP_HOST": "smtp.example.com", P + "SMTP_FROM": "e@example.com", P + "EMAILS": "alice=alice@example.com"}
    assert notify.all_from_env({}, tmp_path) == []
    assert len(notify.all_from_env(base, tmp_path)) == 1
    both = notify.all_from_env({**base, P + "WEBHOOK": "https://hooks.example.com/x"}, tmp_path)
    assert len(both) == 2


# ── a real SMTP server (GreenMail), read back over IMAP ──

def _up(port):
    try:
        socket.create_connection(("127.0.0.1", port), timeout=1).close()
        return True
    except OSError:
        return False


@pytest.mark.skipif(not (_up(3025) and _up(3143)), reason="no SMTP/IMAP test server on localhost")
def test_a_real_smtp_server_receives_the_message(svc, tmp_path):
    box = f"al{uuid.uuid4().hex[:8]}@localhost"
    people = {"alice": box, "bob": "bob@localhost"}
    cfg = SmtpConfig("127.0.0.1", 3025, "expenses@localhost", "none")
    n = EmailNotifier(cfg, people, ["bob"], tmp_path / "s.json", "minimal")
    n.start_from_now([])
    eid = submitted(svc)
    svc.approve(BOB, eid)
    assert run(svc, n) == 2
    c = imaplib.IMAP4("127.0.0.1", 3143)
    c.login(box, "x")
    c.select("INBOX")
    ids = c.search(None, "ALL")[1][0].split()
    assert len(ids) == 1
    raw = c.fetch(ids[0], "(RFC822)")[1][0][1].decode()
    c.logout()
    assert "Subject: Your expense was approved" in raw and "alice's expense was approved by bob" in raw and "Secret Clinic" not in raw
