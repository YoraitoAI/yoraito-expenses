"""The one-off sign-in that lets Expenses *read* a Xero organisation: ``yoraito-expenses accounting-authorize xero``.

``yoraito-core`` has the pieces of Xero's login (the consent address, the code exchange, the list of organisations) but no command
that runs them, so this is that command. It is Xero's "authorization code with PKCE" flow for desktop apps: there is no client secret,
the consent comes back to a loopback address on this computer, and the refresh token is kept by core in the operating system's
keychain. The scopes are read only (settings, transactions, contacts, reports, journals, budgets): nothing here can change the books.

The command ends by printing the two settings the daemon needs (``YORAITO_XERO_AUTH_ID`` and ``YORAITO_XERO_TENANT_ID``).
"""

from __future__ import annotations

import http.server
import secrets
import threading
import urllib.parse
import webbrowser

DEFAULT_PORT = 53682  # Xero wants the redirect address registered exactly, so it is fixed (and can be changed)


class AuthorizeError(RuntimeError):
    """The sign-in did not complete. The message is safe to show."""


def redirect_for(env: dict[str, str]) -> tuple[int, str]:
    raw = (env.get("YORAITO_XERO_REDIRECT_PORT") or "").strip()
    if raw and not (raw.isdigit() and 1024 <= int(raw) <= 65535):
        raise AuthorizeError("YORAITO_XERO_REDIRECT_PORT must be a port number from 1024 to 65535")
    port = int(raw) if raw else DEFAULT_PORT
    return port, f"http://localhost:{port}/callback"


def authorize(env: dict[str, str], *, auth, open_browser: bool = True, timeout: float = 300.0, announce=print) -> dict:
    """Run the consent flow once. Returns ``{"auth_id", "organisations": [{"tenant_id", "name"}]}``.

    ``auth`` is core's ``XeroAuth``: it exchanges the code and keeps the refresh token. Nothing secret is printed.
    """
    from yoraito_core.connectors.xero import auth as xero_auth
    from yoraito_core.oauth.state import pkce_pair

    client_id = (env.get("YORAITO_XERO_CLIENT_ID") or "").strip()
    if not client_id:
        raise AuthorizeError("Set YORAITO_XERO_CLIENT_ID (the id of your Xero app) first.")
    port, redirect = redirect_for(env)
    verifier, challenge = pkce_pair()
    state = secrets.token_urlsafe(24)
    got: dict[str, str] = {}
    done = threading.Event()

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            query = {k: v[0] for k, v in urllib.parse.parse_qs(parsed.query).items()}
            if parsed.path != "/callback" or "state" not in query:
                self.send_response(404)
                self.end_headers()
                return
            ok = secrets.compare_digest(query.get("state", ""), state)
            if ok:
                got.update(query)
                done.set()
            self.send_response(200 if ok else 400)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"Done. You can close this tab." if ok else b"That did not match this sign-in attempt.")

        def log_message(self, *args) -> None:
            pass

    try:
        server = http.server.HTTPServer(("127.0.0.1", port), Handler)
    except OSError as exc:
        raise AuthorizeError(f"port {port} is busy ({exc.strerror}); set YORAITO_XERO_REDIRECT_PORT to another and register it in your Xero app") from None
    stop = threading.Event()
    server.timeout = 0.2

    def serve() -> None:
        while not (stop.is_set() or done.is_set()):
            server.handle_request()

    listener = threading.Thread(target=serve, daemon=True)
    listener.start()
    url = xero_auth.authorize_url(client_id, redirect, state, challenge)
    try:
        announce(f"Open this address and let Expenses READ your Xero organisation (it asks for read-only access):\n\n  {url}\n\n"
                 f"Your Xero app must list {redirect} as a redirect address.")
        if open_browser:
            webbrowser.open(url)
        if not done.wait(timeout):
            raise AuthorizeError("no answer from the browser in time; run the command again")
    finally:
        stop.set()
        listener.join(2)
        server.server_close()
    if got.get("error") or "code" not in got:
        raise AuthorizeError(f"Xero did not grant access ({got.get('error', 'no code')}).")
    try:
        login = auth.exchange_code(got["code"], verifier, redirect)
        organisations = auth.connections(login.auth_id, login.auth_event_id or None)
    except xero_auth.XeroAuthError as exc:
        raise AuthorizeError(str(exc)) from None
    return {"auth_id": login.auth_id,
            "organisations": [{"tenant_id": o.get("tenantId", ""), "name": o.get("tenantName", "")} for o in organisations]}


def settings_text(result: dict) -> str:
    """What to put in the daemon's settings after a successful sign-in (no secret in it)."""
    lines = [f"Signed in. Set these for the daemon (and YORAITO_ACCOUNTING=xero, YORAITO_XERO_CLIENT_ID as before):", "",
             f"  YORAITO_XERO_AUTH_ID={result['auth_id']}"]
    orgs = result["organisations"]
    if not orgs:
        lines.append("  (Xero lists no organisation for this login: connect one in the consent screen and run this again)")
    elif len(orgs) == 1:
        lines.append(f"  YORAITO_XERO_TENANT_ID={orgs[0]['tenant_id']}    # {orgs[0]['name']}")
    else:
        lines.append("  YORAITO_XERO_TENANT_ID=<one of these>")
        lines += [f"    {o['tenant_id']}    # {o['name']}" for o in orgs]
    return "\n".join(lines)
