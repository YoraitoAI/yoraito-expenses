"""The one-off Xero sign-in: read-only scopes, a state that must match, PKCE, and no secret on the screen."""

import base64
import hashlib
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from types import SimpleNamespace

import pytest
from yoraito_core.connectors.xero.auth import XeroAuthError

from yoraito_expenses import accounting_authorize as aa


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class FakeAuth:
    def __init__(self, orgs=None, fail=None):
        self.calls = []
        self.orgs = orgs if orgs is not None else [{"tenantId": "t-1", "tenantName": "Acme"}]
        self.fail = fail

    def exchange_code(self, code, verifier, redirect):
        self.calls.append((code, verifier, redirect))
        if self.fail:
            raise XeroAuthError(self.fail)
        return SimpleNamespace(auth_id="user-9", auth_event_id="evt-1")

    def connections(self, auth_id, auth_event_id=None):
        self.calls.append(("connections", auth_id, auth_event_id))
        return self.orgs


def run(env, auth, browser, timeout=10.0):
    """Run authorize() while a thread plays the browser: ``browser(url_params, port)`` is called with the consent address."""
    shown = []
    holder = {}

    def go():
        try:
            holder["result"] = aa.authorize(env, auth=auth, open_browser=False, timeout=timeout, announce=shown.append)
        except aa.AuthorizeError as exc:
            holder["error"] = str(exc)

    t = threading.Thread(target=go)
    t.start()
    for _ in range(200):
        if shown:
            break
        time.sleep(0.02)
    url = next(w for w in shown[0].split() if w.startswith("https://login.xero.com"))
    params = {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlparse(url).query).items()}
    browser(params, int(env["YORAITO_XERO_REDIRECT_PORT"]))
    t.join(timeout + 5)
    return holder, params, shown


def visit(port, query):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/callback?{urllib.parse.urlencode(query)}", timeout=5) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


def env():
    return {"YORAITO_XERO_CLIENT_ID": "client-abc", "YORAITO_XERO_REDIRECT_PORT": str(free_port())}


def test_the_consent_asks_for_read_access_only_and_uses_pkce():
    e = env()
    holder, params, _ = run(e, FakeAuth(), lambda p, port: visit(port, {"state": p["state"], "code": "c0de"}))
    scopes = params["scope"].split()
    assert scopes and all(s.endswith(".read") or s in ("openid", "profile", "email", "offline_access") for s in scopes)
    assert "write" not in params["scope"] and params["code_challenge_method"] == "S256"
    assert params["redirect_uri"] == f"http://localhost:{e['YORAITO_XERO_REDIRECT_PORT']}/callback" and params["client_id"] == "client-abc"
    assert holder["result"]["auth_id"] == "user-9"


def test_the_code_is_exchanged_with_the_verifier_that_made_the_challenge():
    auth = FakeAuth()
    holder, params, _ = run(env(), auth, lambda p, port: visit(port, {"state": p["state"], "code": "c0de"}))
    code, verifier, redirect = auth.calls[0]
    assert code == "c0de" and redirect == params["redirect_uri"]
    assert base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode() == params["code_challenge"]
    assert auth.calls[1] == ("connections", "user-9", "evt-1")  # only the organisations ticked in this sign-in
    assert holder["result"]["organisations"] == [{"tenant_id": "t-1", "name": "Acme"}]


def test_an_answer_with_the_wrong_state_is_refused_and_does_not_finish_the_sign_in():
    auth = FakeAuth()
    statuses = []
    holder, _, _ = run(env(), auth, lambda p, port: statuses.append(visit(port, {"state": "forged", "code": "c0de"})), timeout=1.5)
    assert statuses == [400] and holder["error"].startswith("no answer from the browser") and auth.calls == []


def test_a_refusal_in_the_consent_screen_is_a_clear_message():
    holder, _, _ = run(env(), FakeAuth(), lambda p, port: visit(port, {"state": p["state"], "error": "access_denied"}))
    assert "did not grant access (access_denied)" in holder["error"]


def test_a_failed_exchange_is_reported_without_a_secret():
    holder, _, _ = run(env(), FakeAuth(fail="Xero returned no refresh token"), lambda p, port: visit(port, {"state": p["state"], "code": "SECRET-CODE"}))
    assert "no refresh token" in holder["error"] and "SECRET-CODE" not in holder["error"]


def test_each_sign_in_has_its_own_state():
    a, b = env(), env()
    _, p1, _ = run(a, FakeAuth(), lambda p, port: visit(port, {"state": p["state"], "code": "x"}))
    _, p2, _ = run(b, FakeAuth(), lambda p, port: visit(port, {"state": p["state"], "code": "x"}))
    assert p1["state"] != p2["state"] and len(p1["state"]) >= 24


def test_the_settings_must_make_sense():
    with pytest.raises(aa.AuthorizeError, match="CLIENT_ID"):
        aa.authorize({}, auth=FakeAuth(), open_browser=False)
    for bad in ("80", "abc", "70000"):
        with pytest.raises(aa.AuthorizeError, match="PORT"):
            aa.redirect_for({"YORAITO_XERO_REDIRECT_PORT": bad})
    assert aa.redirect_for({}) == (aa.DEFAULT_PORT, f"http://localhost:{aa.DEFAULT_PORT}/callback")


def test_a_busy_port_says_which_setting_to_change():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        port = s.getsockname()[1]
        with pytest.raises(aa.AuthorizeError, match="YORAITO_XERO_REDIRECT_PORT"):
            aa.authorize({"YORAITO_XERO_CLIENT_ID": "c", "YORAITO_XERO_REDIRECT_PORT": str(port)}, auth=FakeAuth(), open_browser=False)


def test_the_settings_text_names_the_organisation_and_holds_no_secret():
    one = aa.settings_text({"auth_id": "user-9", "organisations": [{"tenant_id": "t-1", "name": "Acme"}]})
    assert "YORAITO_XERO_AUTH_ID=user-9" in one and "YORAITO_XERO_TENANT_ID=t-1    # Acme" in one
    many = aa.settings_text({"auth_id": "u", "organisations": [{"tenant_id": "t-1", "name": "A"}, {"tenant_id": "t-2", "name": "B"}]})
    assert "<one of these>" in many and "t-1" in many and "t-2" in many
    assert "connect one" in aa.settings_text({"auth_id": "u", "organisations": []})
