"""Browser sign-in and the web interface's static files.

``yoraito_core.localapi.LocalGuard`` already accepts a session cookie derived from the install key, but nothing
issues it. This does, without ever putting the install key in a URL or handing it to the page's JavaScript:

1. ``yoraito-expenses open`` asks the running daemon for a login code (authenticating with the install key it
   already holds, from the keychain or ``YORAITO_EXPENSES_KEY``);
2. it opens ``/login?code=...`` in the browser;
3. the daemon trades the code, once, for the session cookie (HttpOnly, SameSite=Strict) and redirects to ``/``.

Codes are random, last 60 seconds and work once. The interface's own files (``/`` and ``/assets/``) are public
code with no data in them; every ``/api/`` call still needs the key or the cookie.
"""

from __future__ import annotations

import secrets
import threading
import time
import webbrowser
from collections.abc import Callable
from pathlib import Path

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from yoraito_core import installkey

CODE_TTL = 60.0
MAX_OUTSTANDING = 20
SESSION_SECONDS = 8 * 3600
STATIC_DIR = Path(__file__).parent / "static"

PLACEHOLDER = """<!doctype html><meta charset="utf-8"><title>yoraito-expenses</title>
<body style="font:16px system-ui;max-width:36rem;margin:4rem auto;padding:0 1rem">
<h1>yoraito-expenses is running</h1>
<p>You are signed in, but the web interface is not built into this install yet. The API is available under
<code>/api/</code>.</p></body>"""


class LoginCodes:
    """Short-lived, single-use login codes, held in memory only (a restart simply invalidates them)."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._codes: dict[str, float] = {}
        self._lock = threading.Lock()

    def _expire(self) -> None:
        now = self._clock()
        for code in [c for c, until in self._codes.items() if until <= now]:
            del self._codes[code]

    def mint(self) -> str:
        with self._lock:
            self._expire()
            if len(self._codes) >= MAX_OUTSTANDING:  # a loop of requests cannot grow this without bound
                oldest = min(self._codes, key=self._codes.get)
                del self._codes[oldest]
            code = secrets.token_urlsafe(24)
            self._codes[code] = self._clock() + CODE_TTL
            return code

    def redeem(self, code: str) -> bool:
        """True once per valid code; a used, expired or unknown code is refused."""
        with self._lock:
            self._expire()
            return self._codes.pop(code, None) is not None


def add_session_routes(app: FastAPI, install_key: Callable[[], str], codes: LoginCodes | None = None) -> LoginCodes:
    codes = codes or LoginCodes()

    @app.post("/api/session/code")
    def mint_code(request: Request):
        """A login code for the caller, who must already hold the install key (or a session)."""
        code = codes.mint()
        return {"code": code, "expires_in": int(CODE_TTL),
                "url": f"{str(request.base_url).rstrip('/')}/login?code={code}"}

    @app.get("/login", include_in_schema=False)
    def login(code: str = ""):
        if not codes.redeem(code):
            return JSONResponse({"error": "login_code_invalid"}, status_code=401)
        response = RedirectResponse("/", status_code=303)
        response.set_cookie(installkey.SESSION_COOKIE, installkey.browser_session_token(install_key()),
                            max_age=SESSION_SECONDS, httponly=True, samesite="strict", path="/")
        return response

    @app.post("/api/session/logout")
    def logout():
        response = JSONResponse({"signed_out": True})
        response.delete_cookie(installkey.SESSION_COOKIE, path="/")
        return response

    return codes


def add_ui(app: FastAPI, static_dir: Path = STATIC_DIR) -> None:
    """Serve the built interface at ``/`` (a plain placeholder until it is built into the install)."""

    @app.get("/", include_in_schema=False)
    def index():
        page = static_dir / "index.html"
        return FileResponse(page) if page.is_file() else HTMLResponse(PLACEHOLDER)

    if (static_dir / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=static_dir / "assets"), name="assets")


def open_in_browser(port: int, key: str, *, no_browser: bool = False, http: httpx.Client | None = None,
                    opener: Callable[[str], object] = webbrowser.open) -> str:
    """Ask the running daemon for a login URL and open it. Returns the URL; raises ``RuntimeError`` with advice."""
    client = http or httpx.Client(timeout=10.0)
    try:
        response = client.post(f"http://127.0.0.1:{port}/api/session/code", headers={installkey.KEY_HEADER: key})
    except httpx.ConnectError:
        raise RuntimeError(f"nothing is listening on port {port}. Start the daemon with `yoraito-expenses serve`.") from None
    if response.status_code == 401:
        raise RuntimeError("the daemon refused the install key. Is YORAITO_EXPENSES_KEY the same one it was started with?")
    response.raise_for_status()
    url = response.json()["url"]
    if not no_browser:
        opener(url)
    return url
