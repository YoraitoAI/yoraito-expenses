import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from yoraito_core import installkey

from yoraito_expenses import webauth
from yoraito_expenses.daemon import create_app
from yoraito_expenses.webauth import LoginCodes

KEY = "k" * 32
BASE = "http://127.0.0.1:8787"
KEY_HEADER = {installkey.KEY_HEADER: KEY}


@pytest.fixture
def web(svc, monkeypatch):
    monkeypatch.setenv("YORAITO_EXPENSES_KEY", KEY)
    return TestClient(create_app(svc, port=8787), base_url=BASE, follow_redirects=False)


def sign_in(c) -> str:
    code = c.post("/api/session/code", headers=KEY_HEADER).json()["code"]
    assert c.get("/login", params={"code": code}).status_code == 303
    return code


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


def test_codes_work_once():
    codes = LoginCodes()
    code = codes.mint()
    assert codes.redeem(code) is True and codes.redeem(code) is False
    assert codes.redeem("never-issued") is False and codes.redeem("") is False


def test_codes_expire():
    clock = Clock()
    codes = LoginCodes(clock)
    code = codes.mint()
    clock.now += webauth.CODE_TTL - 1
    assert codes.redeem(code) is True
    late = codes.mint()
    clock.now += webauth.CODE_TTL + 1
    assert codes.redeem(late) is False


def test_outstanding_codes_are_capped_and_the_oldest_goes_first():
    clock = Clock()
    codes = LoginCodes(clock)
    first = codes.mint()
    for _ in range(webauth.MAX_OUTSTANDING):
        clock.now += 0.01
        codes.mint()
    assert len(codes._codes) == webauth.MAX_OUTSTANDING and codes.redeem(first) is False


def test_the_interface_shell_is_public_but_the_api_is_not(web):
    assert web.get("/").status_code == 200 and "yoraito-expenses" in web.get("/").text
    assert web.get("/api/expenses").status_code == 401
    assert web.get("/api/budgets").status_code == 401
    assert web.get("/api/health").status_code == 200


def test_signing_in_trades_a_code_for_a_session_cookie_without_exposing_the_key(web):
    sign_in(web)
    cookie = web.cookies.get(installkey.SESSION_COOKIE)
    assert cookie and cookie != KEY and KEY not in cookie
    assert web.get("/api/expenses").status_code == 200  # the cookie alone is enough


def test_the_cookie_is_httponly_samesite_strict_and_the_login_redirects_home(web):
    code = web.post("/api/session/code", headers=KEY_HEADER).json()["code"]
    response = web.get("/login", params={"code": code})
    header = response.headers["set-cookie"].lower()
    assert response.headers["location"] == "/" and "httponly" in header and "samesite=strict" in header
    assert "max-age=" in header and "path=/" in header


def test_a_code_cannot_be_used_twice_or_guessed(web):
    code = web.post("/api/session/code", headers=KEY_HEADER).json()["code"]
    assert web.get("/login", params={"code": code}).status_code == 303
    assert web.get("/login", params={"code": code}).status_code == 401
    assert web.get("/login", params={"code": "guess"}).json() == {"error": "login_code_invalid"}
    assert web.get("/login").status_code == 401


def test_minting_a_code_needs_the_key_or_a_session(web):
    assert web.post("/api/session/code").status_code == 401
    assert web.post("/api/session/code", headers={installkey.KEY_HEADER: "wrong"}).status_code == 401


def test_login_links_use_the_daemons_own_address(web):
    body = web.post("/api/session/code", headers=KEY_HEADER).json()
    assert body["url"].startswith(f"{BASE}/login?code=") and body["expires_in"] == 60


def test_the_loopback_guard_still_applies_to_login(svc, monkeypatch):
    monkeypatch.setenv("YORAITO_EXPENSES_KEY", KEY)
    evil = TestClient(create_app(svc, port=8787), base_url="http://evil.example:8787", follow_redirects=False)
    assert evil.get("/login", params={"code": "x"}).status_code == 403  # DNS rebinding
    web = TestClient(create_app(svc, port=8787), base_url=BASE, follow_redirects=False)
    cross = web.post("/api/session/code", headers={**KEY_HEADER, "Origin": "https://evil.example"})
    assert cross.status_code == 403  # a website cannot ask for a login code


def test_logging_out_ends_the_session(web):
    sign_in(web)
    assert web.get("/api/expenses").status_code == 200
    assert web.post("/api/session/logout").json() == {"signed_out": True}
    web.cookies.clear()  # the browser drops the cookie the response deleted
    assert web.get("/api/expenses").status_code == 401


def test_rotating_the_key_ends_existing_sessions(svc, monkeypatch):
    monkeypatch.setenv("YORAITO_EXPENSES_KEY", KEY)
    c = TestClient(create_app(svc, port=8787), base_url=BASE, follow_redirects=False)
    sign_in(c)
    monkeypatch.setenv("YORAITO_EXPENSES_KEY", "r" * 32)
    rotated = TestClient(create_app(svc, port=8787), base_url=BASE, follow_redirects=False)
    rotated.cookies.set(installkey.SESSION_COOKIE, c.cookies.get(installkey.SESSION_COOKIE), domain="127.0.0.1")
    assert rotated.get("/api/expenses").status_code == 401


def test_static_files_are_served_and_cannot_escape_their_folder(tmp_path):
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<h1>built ui</h1>")
    (tmp_path / "assets" / "app.js").write_text("console.log(1)")
    (tmp_path.parent / "secret.txt").write_text("nope")
    app = FastAPI()
    webauth.add_ui(app, tmp_path)
    c = TestClient(app)
    assert "built ui" in c.get("/").text and c.get("/assets/app.js").text == "console.log(1)"
    for attack in ("/assets/../../secret.txt", "/assets/%2e%2e/%2e%2e/secret.txt", "/assets/..%2fsecret.txt"):
        assert c.get(attack).status_code in (404, 400), attack


def test_the_placeholder_is_shown_until_the_interface_is_built(tmp_path):
    app = FastAPI()
    webauth.add_ui(app, tmp_path / "missing")
    assert "not built into this install yet" in TestClient(app).get("/").text


def test_open_in_browser_signs_in_through_the_returned_url(web):
    opened = []
    url = webauth.open_in_browser(8787, KEY, http=web, opener=opened.append)
    assert opened == [url] and "/login?code=" in url
    assert web.get(url.replace(BASE, "")).status_code == 303 and web.get("/api/expenses").status_code == 200


def test_open_in_browser_can_print_instead_of_opening(web):
    opened = []
    assert "/login?code=" in webauth.open_in_browser(8787, KEY, no_browser=True, http=web, opener=opened.append)
    assert opened == []


def test_open_in_browser_explains_a_wrong_key_and_a_stopped_daemon(web):
    with pytest.raises(RuntimeError, match="install key"):
        webauth.open_in_browser(8787, "wrong", http=web)
    with pytest.raises(RuntimeError, match="serve"):
        webauth.open_in_browser(9, KEY)  # nothing listens on port 9
