"""The receipts mailbox: strict about what it accepts, read-only, and every message accounted for."""

from email.message import EmailMessage

import pytest

from yoraito_expenses import mailbox, receipts

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 40
PDF = b"%PDF-1.4\n" + b"x" * 40


def cfg(**kw):
    base = dict(host="imap.example.com", user="r@example.com", password="pw", senders={"alice@example.com": "alice"})
    return mailbox.Config(**{**base, **kw})


def mail(sender="alice@example.com", files=(("a.png", PNG, "image/png"),), auth="mx; dkim=pass header.d=example.com",
         mid="<1@x>", body="see attached"):
    m = EmailMessage()
    m["From"], m["To"], m["Subject"], m["Message-ID"] = f"Alice <{sender}>", "r@example.com", "lunch", mid
    if auth:
        m["Authentication-Results"] = auth
    m.set_content(body)
    for name, data, kind in files:
        main, _, sub = kind.partition("/")
        m.add_attachment(data, maintype=main, subtype=sub, filename=name)
    return m.as_bytes()


class FakeIMAP:
    """Records every command, so the tests can prove the mailbox is only ever read."""

    def __init__(self, messages, validity=7):
        self.messages, self.validity, self.log = messages, validity, []

    def login(self, u, p):
        self.log.append(("login",))

    def logout(self):
        self.log.append(("logout",))

    def select(self, folder, readonly=False):
        self.log.append(("select", readonly))
        return "OK", [b"1"]

    def response(self, name):
        return name, [str(self.validity).encode()]

    def uid(self, cmd, *args):
        self.log.append((cmd, *args))
        if cmd == "SEARCH":
            lo = int(args[1].split()[1].split(":")[0])
            return "OK", [" ".join(str(u) for u in self.messages if u >= lo).encode()]
        uid = int(args[0])
        if "SIZE" in args[1]:
            return "OK", [f"{uid} (UID {uid} RFC822.SIZE {len(self.messages[uid])})".encode()]
        return "OK", [(b"1 (BODY[] {n}", self.messages[uid]), b")"]


@pytest.fixture
def box(tmp_path, monkeypatch):
    monkeypatch.setattr(receipts, "receipts_dir", lambda: tmp_path / "r")
    got = []

    def make(messages, config=None, validity=7, fake=None):
        fake = fake or FakeIMAP(messages, validity)
        n = len(list(tmp_path.glob("state*.json")))
        b = mailbox.Mailbox(config or cfg(), tmp_path / f"state{n}.json", lambda u, s: got.append((u, s.sha256)),
                            connect=lambda: fake)
        return b, fake

    return make, got


def test_a_known_authenticated_sender_gets_the_receipt_stored_under_their_name(box):
    make, got = box
    b, _ = make({1: mail()})
    assert b.poll_once() == 1
    assert got and got[0][0] == "alice"
    row = b.ledger()[0]
    assert row["outcome"] == "stored" and row["user"] == "alice" and row["receipts"] == [got[0][1]]


def test_unknown_sender_stores_nothing_and_is_recorded(box):
    make, got = box
    b, _ = make({1: mail(sender="mallory@evil.test")})
    b.poll_once()
    assert got == [] and b.ledger()[0]["outcome"] == "rejected-unknown-sender"


def test_unauthenticated_mail_is_refused_unless_turned_off(box):
    make, got = box
    b, _ = make({1: mail(auth=None)})
    b.poll_once()
    assert got == [] and b.ledger()[0]["outcome"] == "rejected-unauthenticated"
    b2, _ = make({1: mail(auth="mx; dkim=fail")})
    b2.poll_once()
    assert got == []
    b3, _ = make({1: mail(auth=None)}, cfg(require_auth=False))
    b3.poll_once()
    assert len(got) == 1


def test_only_real_images_and_pdfs_are_kept(box):
    make, got = box
    files = (("evil.png", b"<html>not an image</html>", "image/png"),
             ("x.exe", b"MZ" + b"\0" * 30, "application/octet-stream"),
             ("r.pdf", PDF, "application/pdf"))
    b, _ = make({1: mail(files=files)})
    b.poll_once()
    assert len(got) == 1 and b.ledger()[0]["outcome"] == "stored"
    b2, _ = make({1: mail(files=(("evil.png", b"<html>", "image/png"),), mid="<2@x>")})
    b2.poll_once()
    assert b2.ledger()[0]["outcome"] == "unusable-attachment"


def test_message_with_no_attachment_is_recorded(box):
    make, got = box
    b, _ = make({1: mail(files=())})
    b.poll_once()
    assert got == [] and b.ledger()[0]["outcome"] == "no-receipt-attached"


def test_attachment_count_is_capped(box):
    make, got = box
    files = tuple((f"{i}.png", PNG + bytes([i]), "image/png") for i in range(20))
    b, _ = make({1: mail(files=files)})
    b.poll_once()
    assert len(got) == mailbox.MAX_ATTACHMENTS


def test_same_message_is_never_processed_twice(box):
    make, got = box
    b, _ = make({1: mail(), 2: mail()})  # a second copy with the same Message-ID
    b.poll_once()
    assert [r["outcome"] for r in reversed(b.ledger())] == ["stored", "already-seen"]
    assert len(got) == 1
    b.poll_once()  # nothing new: the cursor moved on
    assert len(b.ledger()) == 2


def test_cursor_picks_up_only_new_mail_and_a_rebuilt_mailbox_is_read_again(box):
    make, got = box
    pdf = (("b.pdf", PDF, "application/pdf"),)
    b, fake = make({1: mail(mid="<1@x>")})
    b.poll_once()
    fake.messages[2] = mail(mid="<2@x>", files=pdf)
    assert b.poll_once() == 1
    fake.validity = 99  # the server rebuilt the folder: UIDs mean something else
    fake.messages = {1: mail(mid="<2@x>", files=pdf), 5: mail(mid="<5@x>", files=(("c.png", PNG + b"1", "image/png"),))}
    assert b.poll_once() == 2
    assert [r["outcome"] for r in b.ledger()][:2] == ["stored", "already-seen"]


def test_the_mailbox_is_only_ever_read(box):
    make, _ = box
    b, fake = make({1: mail()})
    b.poll_once()
    assert ("select", True) in fake.log
    fetches = [c for c in fake.log if c[0] == "FETCH"]
    assert fetches and all("BODY.PEEK" in c[2] or "SIZE" in c[2] for c in fetches)
    assert not [c for c in fake.log if c[0] in ("STORE", "COPY", "EXPUNGE", "MOVE")]


def test_a_malformed_message_cannot_block_the_ones_after_it(box):
    make, got = box

    class Bad(FakeIMAP):
        def uid(self, cmd, *a):
            if cmd == "FETCH" and a[0] == "1" and "BODY" in a[1]:
                raise OSError("boom")
            return super().uid(cmd, *a)

    b, _ = make(None, fake=Bad({1: b"junk", 2: mail(mid="<2@x>")}))
    b.poll_once()
    assert [r["outcome"] for r in reversed(b.ledger())] == ["error", "stored"]


def test_ledger_is_scoped_to_the_sender(box):
    make, _ = box
    b, _ = make({1: mail(), 2: mail(sender="bob@example.com", mid="<b@x>")},
                cfg(senders={"alice@example.com": "alice", "bob@example.com": "bob"}))
    b.poll_once()
    assert len(b.ledger()) == 2 and [r["user"] for r in b.ledger("alice")] == ["alice"]


def test_config_from_env():
    p = "YORAITO_EXPENSES_IMAP_"
    assert mailbox.from_env({}) is None
    with pytest.raises(SystemExit, match="half set up"):
        mailbox.from_env({p + "HOST": "imap.example.com"})
    with pytest.raises(SystemExit, match="TLS"):
        mailbox.from_env({p + "HOST": "imap.example.com", p + "TLS": "0", p + "USER": "u", p + "PASSWORD": "p",
                          p + "SENDERS": "a@b.c=a"})
    with pytest.raises(SystemExit, match="SENDERS"):
        mailbox.from_env({p + "HOST": "h.example", p + "USER": "u", p + "PASSWORD": "p", p + "SENDERS": "nonsense"})
    c = mailbox.from_env({p + "HOST": "h.example", p + "USER": "u", p + "PASSWORD": "p", p + "SENDERS": "A@B.c=alice"})
    assert c.senders == {"a@b.c": "alice"} and c.port == 993 and c.tls and c.require_auth
    assert "hunter2" not in repr(mailbox.Config("h", "u", "hunter2", {}))


def test_ledger_endpoint_shows_everyone_to_finance_and_only_their_own_to_others(box, tmp_path, svc, monkeypatch):
    from fastapi.testclient import TestClient
    from yoraito_expenses import users as users_mod
    from yoraito_expenses.daemon import create_app
    from yoraito_expenses.users import UserStore

    monkeypatch.setattr(users_mod, "SCRYPT", {"n": 2 ** 4, "r": 8, "p": 1, "dklen": 32})
    make, _ = box
    b, _ = make({1: mail(), 2: mail(sender="bob@example.com", mid="<b@x>")},
                cfg(senders={"alice@example.com": "alice", "bob@example.com": "bob"}))
    b.poll_once()
    store = UserStore(tmp_path / "auth", b"p")
    pw = "correct horse battery staple"
    for name, roles in (("root", ["admin"]), ("alice", []), ("bob", []), ("carol", ["finance"])):
        store.create(name, pw, roles, must_change=False)
    app = create_app(svc, port=8787, users=store, mailbox=b)

    def ledger(who):
        c = TestClient(app, base_url="http://127.0.0.1:8787")
        assert c.post("/api/auth/login", json={"user": who, "password": pw}).status_code == 200
        return c.get("/api/mailbox").json()

    assert [r["user"] for r in ledger("alice")["entries"]] == ["alice"]
    assert {r["user"] for r in ledger("carol")["entries"]} == {"alice", "bob"}  # finance sees all
    assert "pw" not in str(ledger("carol")["entries"]) and "password" not in str(ledger("carol"))
    assert TestClient(create_app(svc, guard=False)).get("/api/mailbox").json() == {"enabled": False, "entries": []}
