"""Gmail / Microsoft 365 sign-in for the mailbox (XOAUTH2), against a fake provider, and receipts written in the message body."""

import json
import threading
import time
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from yoraito_expenses import mailbox, mailbox_oauth, receipts
from test_mailbox import FakeIMAP, mail


class Provider:
    """A fake token endpoint that records what it was asked."""

    def __init__(self, refresh_reply=None, status=200):
        self.requests, self.reply, self.status = [], refresh_reply or {"access_token": "AT1", "expires_in": 3600}, status
        outer = self

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                body = urllib.parse.parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
                outer.requests.append({k: v[0] for k, v in body.items()})
                self.send_response(outer.status)
                self.end_headers()
                self.wfile.write(json.dumps(outer.reply).encode())

            def log_message(self, *a):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.server.server_port}/token"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()


@pytest.fixture
def provider():
    made = []

    def make(*a, **k):
        made.append(Provider(*a, **k))
        return made[-1]

    yield make
    for p in made:
        p.close()


def oauth(tmp_path, provider, kind="google", secret=""):
    f = tmp_path / "tok.json"
    f.write_text(json.dumps({"refresh_token": "RT0"}))
    return mailbox_oauth.OAuth(kind, "client-1", secret, token_file=f, token_url=provider.url)


def test_xoauth2_initial_response_format():
    assert mailbox_oauth.xoauth2("a@b.c", "TOK") == b"user=a@b.c\x01auth=Bearer TOK\x01\x01"


def test_access_token_is_fetched_from_the_refresh_token_and_cached(tmp_path, provider):
    p = provider()
    src = mailbox_oauth.TokenSource(oauth(tmp_path, p, secret="shh"))
    assert src.access_token() == "AT1" and src.access_token() == "AT1"
    assert len(p.requests) == 1  # cached
    r = p.requests[0]
    assert r["grant_type"] == "refresh_token" and r["refresh_token"] == "RT0" and r["client_id"] == "client-1" and r["client_secret"] == "shh"


def test_microsoft_asks_for_its_scope_and_a_rotated_refresh_token_is_kept(tmp_path, provider):
    p = provider({"access_token": "AT2", "expires_in": 3600, "refresh_token": "RT1"})
    o = oauth(tmp_path, p, "microsoft")
    mailbox_oauth.TokenSource(o).access_token()
    assert "IMAP.AccessAsUser.All" in p.requests[0]["scope"]
    assert json.loads(o.token_file.read_text())["refresh_token"] == "RT1"


def test_a_revoked_sign_in_says_how_to_fix_it_and_leaks_no_token(tmp_path, provider):
    p = provider({"error": "invalid_grant"}, status=400)
    with pytest.raises(mailbox_oauth.OAuthError, match="mailbox-authorize") as e:
        mailbox_oauth.TokenSource(oauth(tmp_path, p)).access_token()
    assert "RT0" not in str(e.value)


def test_not_authorised_yet_is_a_clear_error(tmp_path, provider):
    o = oauth(tmp_path, provider())
    o.token_file.unlink()
    with pytest.raises(mailbox_oauth.OAuthError, match="not been authorised"):
        mailbox_oauth.TokenSource(o).access_token()


def test_provider_endpoints_are_fixed_in_code():
    g = mailbox_oauth.OAuth("google", "c")
    m = mailbox_oauth.OAuth("microsoft", "c", tenant="contoso.com")
    assert g.token_url == "https://oauth2.googleapis.com/token"
    assert m.token_url == "https://login.microsoftonline.com/contoso.com/oauth2/v2.0/token"
    assert "/" not in mailbox_oauth.OAuth("microsoft", "c", tenant="a/../b").token_url.split("microsoftonline.com/")[1].split("/oauth2")[0]


def test_authorize_runs_the_code_flow_with_pkce_and_state(tmp_path, provider):
    p = provider({"access_token": "A", "refresh_token": "RT-NEW"})
    o = mailbox_oauth.OAuth("google", "client-1", token_file=tmp_path / "t.json", token_url=p.url)
    shown = []

    def browser_comes_back():
        while not shown:
            time.sleep(0.05)
        q = urllib.parse.parse_qs(urllib.parse.urlparse(shown[0].split("\n  ")[1].split("\n")[0]).query)
        assert q["code_challenge_method"] == ["S256"] and q["scope"] == [mailbox_oauth.SCOPES["google"]]
        # a forged answer with the wrong state is refused and does not finish the flow
        bad = urllib.parse.urlparse(q["redirect_uri"][0])
        with pytest.raises(Exception):
            urllib.request.urlopen(f"{q['redirect_uri'][0]}?state=wrong&code=evil", timeout=5)
        urllib.request.urlopen(f"{q['redirect_uri'][0]}?state={q['state'][0]}&code=CODE1", timeout=5).read()

    t = threading.Thread(target=browser_comes_back)
    t.start()
    mailbox_oauth.authorize(o, open_browser=False, timeout=20, announce=shown.append)
    t.join()
    sent = p.requests[0]
    assert sent["grant_type"] == "authorization_code" and sent["code"] == "CODE1" and sent["code_verifier"]
    assert json.loads((tmp_path / "t.json").read_text()) == {"refresh_token": "RT-NEW"}


def test_oauth_mailbox_logs_in_with_xoauth2_not_a_password(tmp_path, provider, monkeypatch):
    monkeypatch.setattr(receipts, "receipts_dir", lambda: tmp_path / "r")
    p = provider()
    cfg = mailbox.Config("imap.gmail.com", "me@gmail.com", "", {"alice@example.com": "alice"}, oauth=oauth(tmp_path, p))
    got = []

    class OA(FakeIMAP):
        def authenticate(self, mech, fn):
            self.log.append(("authenticate", mech, fn(b"")))
            return "OK", []

        def login(self, *a):
            raise AssertionError("must not use a password")

    fake = OA({1: mail()})
    b = mailbox.Mailbox(cfg, tmp_path / "s.json", lambda u, s: got.append(u), connect=lambda: fake)
    assert b.poll_once() == 1 and got == ["alice"]
    assert ("authenticate", "XOAUTH2", b"user=me@gmail.com\x01auth=Bearer AT1\x01\x01") in fake.log


def test_env_config_for_google_and_microsoft(tmp_path):
    p = "YORAITO_EXPENSES_IMAP_"
    base = {p + "AUTH": "google", p + "USER": "me@gmail.com", p + "SENDERS": "a@b.c=alice", p + "OAUTH_CLIENT_ID": "cid"}
    c = mailbox.from_env(base, tmp_path / "t.json")
    assert c.host == "imap.gmail.com" and c.oauth.provider == "google" and c.tls and c.password == ""
    assert mailbox.from_env({**base, p + "AUTH": "microsoft"}).host == "outlook.office365.com"
    with pytest.raises(SystemExit, match="OAUTH_CLIENT_ID"):
        mailbox.from_env({k: v for k, v in base.items() if "CLIENT_ID" not in k})
    with pytest.raises(SystemExit, match="AUTH must be"):
        mailbox.from_env({**base, p + "AUTH": "basic"})
    assert "cid-secret" not in repr(mailbox_oauth.OAuth("google", "c", "cid-secret"))


# ── receipts written in the message body ──

ORDER = "Thanks for your order!\nOrder #123\nBlue Bottle Coffee\nTotal: $18.40\nPaid with Visa"


@pytest.fixture
def stored(tmp_path, monkeypatch):
    monkeypatch.setattr(receipts, "receipts_dir", lambda: tmp_path / "r")
    got = []
    n = [0]

    def run(raw, **kw):
        n[0] += 1
        b = mailbox.Mailbox(mailbox.Config("h", "u", "p", {"alice@example.com": "alice"}, **kw), tmp_path / f"s{n[0]}.json",
                            lambda u, s: got.append(s.sha256), connect=lambda: FakeIMAP({1: raw}))
        b.poll_once()
        return b.ledger()[0], got

    return run


def test_an_order_confirmation_in_the_body_becomes_a_pdf_receipt(stored):
    row, got = stored(mail(files=(), body=ORDER))
    assert row["outcome"] == "stored" and row.get("from_body") and len(got) == 1
    data = receipts.find(got[0]).path.read_bytes()
    assert data.startswith(b"%PDF-")


def test_html_body_is_reduced_to_text_with_no_script_links_or_markup_injection(stored):
    html = ("<html><head><title>x</title><style>p{}</style></head><body><script>alert(1)</script>"
            "<p>Order <a href='http://evil.test/track'>tracking</a></p><p>Total: $9.99 &lt;b&gt;</p>"
            "<img src='file:///etc/passwd'></body></html>")
    from email.message import EmailMessage

    m = EmailMessage()
    m["From"], m["Subject"], m["Message-ID"] = "alice@example.com", "<para>x</para>", "<h@x>"
    m["Authentication-Results"] = "mx; dkim=pass"
    m.set_content(html, subtype="html")
    parsed = __import__("email").message_from_bytes(m.as_bytes(), policy=__import__("email.policy", fromlist=["x"]).default)
    text = mailbox.body_text(parsed)
    assert "alert" not in text and "evil.test" not in text and "passwd" not in text
    row, got = stored(m.as_bytes())
    assert row["outcome"] == "stored"  # the subject's markup did not break the PDF build


def test_chatter_is_not_turned_into_a_receipt(stored):
    row, got = stored(mail(files=(), body="Lunch was great, see you Thursday at 12.30!"))
    assert row["outcome"] == "no-receipt-attached" and got == []


def test_body_text_is_capped():
    from email import message_from_bytes, policy

    big = mail(files=(), body="Total $1.00 " + "x " * 50000)
    assert len(mailbox.body_text(message_from_bytes(big, policy=policy.default))) <= mailbox.MAX_BODY_CHARS


def test_same_body_gives_the_same_file(stored):
    (_, a), (_, b) = stored(mail(files=(), body=ORDER, mid="<a@x>")), stored(mail(files=(), body=ORDER, mid="<b@x>"))
    assert a[0] == b[-1]  # one stored receipt, not two
