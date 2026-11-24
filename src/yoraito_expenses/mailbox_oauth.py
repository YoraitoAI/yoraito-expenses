"""OAuth 2.0 for the receipts mailbox, so Gmail and Microsoft 365 work without a stored mailbox password.

Two parts. ``authorize`` runs once, from the command line: it opens the provider's consent page, receives the answer on a
loopback address (authorization code + PKCE, with a ``state`` check), and keeps only a *refresh token* in a file only the
owner can read. ``TokenSource`` runs in the daemon: it trades the refresh token for short-lived access tokens, and the
mailbox logs in with ``XOAUTH2``. Only the read-everything-in-this-mailbox scope each provider offers for IMAP is requested.

The provider's endpoints are fixed in code, never taken from settings, so a setting cannot point the daemon's token
requests at another host.
"""

from __future__ import annotations

import base64
import hashlib
import http.server
import json
import os
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from dataclasses import dataclass, field
from pathlib import Path

GOOGLE = "google"
MICROSOFT = "microsoft"
PROVIDERS = (GOOGLE, MICROSOFT)
DEFAULT_HOST = {GOOGLE: "imap.gmail.com", MICROSOFT: "outlook.office365.com"}
SCOPES = {GOOGLE: "https://mail.google.com/", MICROSOFT: "https://outlook.office.com/IMAP.AccessAsUser.All offline_access"}
TIMEOUT = 20


class OAuthError(RuntimeError):
    """The provider refused, or could not be reached. The message is safe to show: it never contains a token."""


@dataclass
class OAuth:
    provider: str
    client_id: str
    client_secret: str = field(default="", repr=False)
    tenant: str = "common"
    token_file: Path | None = None
    token_url: str = ""  # fixed per provider unless a test points it at a fake
    auth_url: str = ""

    def __post_init__(self) -> None:
        if self.provider not in PROVIDERS:
            raise ValueError(f"unknown provider {self.provider!r}")
        base = f"https://login.microsoftonline.com/{urllib.parse.quote(self.tenant, safe='')}/oauth2/v2.0"
        self.token_url = self.token_url or ("https://oauth2.googleapis.com/token" if self.provider == GOOGLE else base + "/token")
        self.auth_url = self.auth_url or ("https://accounts.google.com/o/oauth2/v2/auth" if self.provider == GOOGLE else base + "/authorize")


def xoauth2(user: str, token: str) -> bytes:
    """The SASL XOAUTH2 initial response IMAP servers expect."""
    return f"user={user}\x01auth=Bearer {token}\x01\x01".encode()


def _post(url: str, form: dict[str, str]) -> dict:
    req = urllib.request.Request(url, data=urllib.parse.urlencode(form).encode(), method="POST",
                                 headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:  # noqa: S310 - fixed https endpoint per provider
            return json.loads(r.read(1 << 20))
    except urllib.error.HTTPError as exc:
        try:
            detail = json.loads(exc.read(1 << 16)).get("error", "")
        except Exception:  # noqa: BLE001
            detail = ""
        hint = " The sign-in was revoked or expired: run  yoraito-expenses mailbox-authorize  again." if detail == "invalid_grant" else ""
        raise OAuthError(f"the provider refused ({exc.code} {str(detail)[:60]}).{hint}") from None
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise OAuthError(f"could not reach the provider: {type(exc).__name__}") from None


class TokenSource:
    """Short-lived access tokens from the stored refresh token."""

    def __init__(self, oauth: OAuth) -> None:
        self.oauth = oauth
        self._token = ""
        self._expires = 0.0
        self._lock = threading.Lock()

    def _refresh_token(self) -> str:
        try:
            return str(json.loads(self.oauth.token_file.read_text(encoding="utf-8"))["refresh_token"])  # type: ignore[union-attr]
        except (OSError, ValueError, KeyError, AttributeError):
            raise OAuthError("the mailbox has not been authorised yet: run  yoraito-expenses mailbox-authorize") from None

    def access_token(self) -> str:
        with self._lock:
            if self._token and time.time() < self._expires - 60:
                return self._token
            o = self.oauth
            form = {"grant_type": "refresh_token", "refresh_token": self._refresh_token(), "client_id": o.client_id}
            if o.client_secret:
                form["client_secret"] = o.client_secret
            if o.provider == MICROSOFT:
                form["scope"] = SCOPES[MICROSOFT]
            reply = _post(o.token_url, form)
            token = reply.get("access_token")
            if not token or not isinstance(token, str):
                raise OAuthError("the provider did not return an access token")
            self._token, self._expires = token, time.time() + float(reply.get("expires_in") or 300)
            if reply.get("refresh_token") and reply["refresh_token"] != form["refresh_token"]:
                _save(o.token_file, str(reply["refresh_token"]))  # Microsoft rotates them; keep the newest
            return token


def _save(path: Path | None, refresh_token: str) -> None:
    if path is None:
        raise OAuthError("no place is set to keep the sign-in")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump({"refresh_token": refresh_token}, f)
    tmp.replace(path)
    try:
        path.chmod(0o600)
    except OSError:
        pass


def _pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)
    return verifier, base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()


def authorize(oauth: OAuth, *, login_hint: str = "", open_browser: bool = True, timeout: float = 300.0,
              announce=print) -> None:
    """Run the consent flow once and keep the refresh token. Blocks until the browser comes back or ``timeout``."""
    verifier, challenge = _pkce()
    state = secrets.token_urlsafe(24)
    result: dict[str, str] = {}
    done = threading.Event()

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            q = {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).items()}
            if urllib.parse.urlparse(self.path).path != "/" or "state" not in q:
                self.send_response(404)
                self.end_headers()
                return
            ok = secrets.compare_digest(q.get("state", ""), state)
            if ok:
                result.update(q)
            done.set() if ok else None
            self.send_response(200 if ok else 400)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"Done. You can close this tab." if ok else b"That did not match this sign-in attempt.")

        def log_message(self, *a) -> None:  # silence
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    redirect = f"http://127.0.0.1:{server.server_port}/"
    params = {"client_id": oauth.client_id, "response_type": "code", "redirect_uri": redirect, "scope": SCOPES[oauth.provider],
              "state": state, "code_challenge": challenge, "code_challenge_method": "S256"}
    if oauth.provider == GOOGLE:
        params.update(access_type="offline", prompt="consent")
    if login_hint:
        params["login_hint"] = login_hint
    url = oauth.auth_url + "?" + urllib.parse.urlencode(params)
    thread = threading.Thread(target=lambda: [server.handle_request() for _ in range(5) if not done.is_set()], daemon=True)
    thread.start()
    try:
        announce("Open this address to let Yoraito read the receipts mailbox (read-only):\n\n  " + url + "\n")
        if open_browser:
            webbrowser.open(url)
        if not done.wait(timeout):
            raise OAuthError("no answer from the browser in time; run the command again")
    finally:
        server.server_close()
    if "code" not in result:
        raise OAuthError(f"the provider said: {result.get('error', 'no code')[:60]}")
    form = {"grant_type": "authorization_code", "code": result["code"], "redirect_uri": redirect,
            "client_id": oauth.client_id, "code_verifier": verifier}
    if oauth.client_secret:
        form["client_secret"] = oauth.client_secret
    reply = _post(oauth.token_url, form)
    if not reply.get("refresh_token"):
        raise OAuthError("the provider gave no refresh token (for Google, remove the app at myaccount.google.com/permissions and retry)")
    _save(oauth.token_file, str(reply["refresh_token"]))
    announce("Authorised. The daemon will use this sign-in; restart it if it is running.")
