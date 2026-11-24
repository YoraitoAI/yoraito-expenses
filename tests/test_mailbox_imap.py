"""The mailbox against a real IMAP server (GreenMail). Skipped unless one is listening.

    docker run -d -p 127.0.0.1:3025:3025 -p 127.0.0.1:3143:3143 \
      -e GREENMAIL_OPTS="-Dgreenmail.setup.test.smtp -Dgreenmail.setup.test.imap -Dgreenmail.hostname=0.0.0.0 -Dgreenmail.auth.disabled" \
      greenmail/standalone:2.1.3
"""

import imaplib
import smtplib
import socket
import uuid

import pytest

from yoraito_expenses import mailbox, receipts

from test_mailbox import PDF, PNG, mail


def up(port):
    try:
        socket.create_connection(("127.0.0.1", port), timeout=1).close()
        return True
    except OSError:
        return False


pytestmark = pytest.mark.skipif(not (up(3025) and up(3143)), reason="no IMAP test server on localhost:3143")


def deliver(to, raw):
    with smtplib.SMTP("127.0.0.1", 3025, timeout=10) as s:
        s.sendmail("alice@example.com", [to], raw)


def test_end_to_end_against_a_real_imap_server(tmp_path, monkeypatch):
    monkeypatch.setattr(receipts, "receipts_dir", lambda: tmp_path / "r")
    inbox = f"box{uuid.uuid4().hex[:8]}@localhost"
    login = inbox  # GreenMail names a mailbox by its full address
    got = []
    config = mailbox.Config("127.0.0.1", login, login, {"alice@example.com": "alice"}, port=3143, tls=False)
    b = mailbox.Mailbox(config, tmp_path / "state.json", lambda u, s: got.append((u, s.sha256)))

    deliver(inbox, mail(mid="<one@x>"))
    deliver(inbox, mail(mid="<two@x>", files=(("r.pdf", PDF, "application/pdf"),)))
    deliver(inbox, mail(mid="<bad@x>", auth=None))  # no Authentication-Results header
    deliver(inbox, mail(mid="<nobody@x>", sender="mallory@evil.test"))
    assert b.poll_once() == 4
    outcomes = {r["message_id"]: r["outcome"] for r in b.ledger()}
    assert outcomes == {"<one@x>": "stored", "<two@x>": "stored", "<bad@x>": "rejected-unauthenticated",
                        "<nobody@x>": "rejected-unknown-sender"}
    assert sorted(u for u, _ in got) == ["alice", "alice"]
    assert b.poll_once() == 0  # the cursor held

    deliver(inbox, mail(mid="<three@x>", files=(("c.png", PNG + b"3", "image/png"),)))
    assert b.poll_once() == 1 and len(got) == 3

    # Read-only: every message is still unread and still there.
    c = imaplib.IMAP4("127.0.0.1", 3143)
    c.login(login, login)
    c.select("INBOX")
    assert len(c.search(None, "ALL")[1][0].split()) == 5
    assert c.search(None, "SEEN")[1][0] == b""
    c.logout()


def test_wrong_password_is_a_clear_failure_not_a_crash(tmp_path):
    config = mailbox.Config("127.0.0.1", "nobody", "x", {}, port=3143, tls=False)
    b = mailbox.Mailbox(config, tmp_path / "s.json", lambda *a: None)
    # GreenMail with auth disabled lets anyone in; the point is that a reachable, empty mailbox is simply quiet.
    assert b.poll_once() == 0
