"""The web side of per-user sign-in (``YORAITO_EXPENSES_AUTH=users``): login, sessions, who-am-I, and account management.

How a request becomes a person:

1. ``UserGuard`` (the daemon's outer door, a ``LocalGuard``) lets a request through only if its session cookie belongs to a
   live session. The install key no longer opens anything in this mode: it is the machine operator's secret, not a user.
2. ``IdentityMiddleware`` looks the session up again against the *current* account and stores who it is for the rest of the
   request. Every endpoint then asks ``current_identity`` and gets the roles from the account store: whatever
   ``X-Yoraito-User`` and ``X-Yoraito-Roles`` say is ignored.
3. An account flagged ``must_change_password`` can do nothing but change it (and sign out).

Hardening in this file: the session cookie is HttpOnly and SameSite=Strict (and Secure when the install is behind HTTPS);
login failures are uniform and locked out per name (see ``users.py``); at most a few password hashes run at once, because
each one deliberately takes tens of megabytes and an unbounded stampede of logins would otherwise exhaust memory; and the
user-management endpoints are administrator-only, with the last administrator protected.
"""

from __future__ import annotations

import contextvars
import threading
from collections.abc import Callable
from dataclasses import dataclass

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Receive, Scope, Send
from yoraito_core.localapi import LocalGuard

from . import tokens
from .policy import ADMIN
from .users import AuthError, User, UserStore

SESSION_COOKIE = "yx_session"
HASH_SLOTS = threading.BoundedSemaphore(4)  # password hashes running at once
HASH_WAIT = 8.0
# Everything a person may still do while something must happen first: choosing a new password, or enrolling in two-factor
# sign-in when their role requires it.
ALLOWED_WHILE_MUST_CHANGE = {"/api/me", "/api/auth/password", "/api/auth/logout", "/api/auth/mode",
                             "/api/auth/mfa/setup", "/api/auth/mfa/enable"}


@dataclass(frozen=True)
class Identity:
    """Who is making this request, as the server knows it."""

    user_id: str
    roles: tuple[str, ...]


class _NotSignedIn:
    def __repr__(self) -> str:
        return "NOT_SIGNED_IN"


NOT_SIGNED_IN = _NotSignedIn()
# None: headers mode (identity is claimed in headers). NOT_SIGNED_IN: users mode, nobody signed in. Identity: signed in.
current_identity: contextvars.ContextVar[Identity | _NotSignedIn | None] = contextvars.ContextVar("current_identity", default=None)


def bearer(headers: Headers) -> str | None:
    """The secret in ``Authorization: Bearer ...``, or None if the request carries no such header."""
    scheme, _, value = headers.get("authorization", "").partition(" ")
    return value.strip() if scheme.lower() == "bearer" else None


def _cookie(header: str, name: str) -> str | None:
    for part in header.split(";"):
        key, _, value = part.strip().partition("=")
        if key == name:
            return value
    return None


class UserGuard(LocalGuard):
    """``LocalGuard`` that admits a live user session instead of the install key (host and origin checks are unchanged)."""

    def __init__(self, app: ASGIApp, *, store: UserStore, **kwargs) -> None:
        super().__init__(app, **kwargs)
        self._store = store

    def _authorized(self, headers: Headers) -> bool:
        secret = bearer(headers)
        if secret is not None:  # a bearer header is judged by itself: a bad token is not rescued by a cookie that came along
            return self._store.resolve_token(secret) is not None
        return self._store.resolve(_cookie(headers.get("cookie", ""), SESSION_COOKIE)) is not None

    @staticmethod
    async def _deny(scope: Scope, receive: Receive, send: Send, status: int, code: str) -> None:
        # LocalGuard says "install_key_required"; in this mode nobody is asked for an install key, they are asked to sign in
        await LocalGuard._deny(scope, receive, send, status, "sign_in_required" if code == "install_key_required" else code)


class IdentityMiddleware:
    """Resolve the session cookie once per request and make the account available to every endpoint (pure ASGI, so the
    context variable reaches the threadpool that runs synchronous endpoints)."""

    def __init__(self, app: ASGIApp, store: UserStore) -> None:
        self.app, self.store = app, store

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        secret = bearer(headers)
        if secret is not None:
            found = self.store.resolve_token(secret)
            user, rec = (found if found else (None, None))
            if rec is not None and scope["path"].startswith("/api/") and not tokens.allows(rec["scope"], scope["method"], scope["path"]):
                await JSONResponse({"error": f"This access token ({rec['scope']}) is not allowed to do that. Tokens can never manage "
                                    "tokens, passwords, two-factor sign-in or accounts.", "code": "token_scope"},
                                   status_code=403)(scope, receive, send)
                return
        else:
            user = self.store.resolve(_cookie(headers.get("cookie", ""), SESSION_COOKIE))
        # Only API calls are held back. The interface's own files (/ and /assets/) carry no data and must still load, or a
        # person who reloads the page while their password change is pending would see a raw error instead of the form.
        path = scope["path"]
        held = user is not None and path.startswith("/api/") and path not in ALLOWED_WHILE_MUST_CHANGE
        if held and user.must_change_password:
            await JSONResponse({"error": "You must choose a new password before doing anything else.", "code": "password_change_required"},
                               status_code=403)(scope, receive, send)
            return
        if held and user.mfa_required and not user.mfa_enabled:
            await JSONResponse({"error": "Your role requires two-factor sign-in. Set it up before doing anything else.",
                                "code": "mfa_enrolment_required"}, status_code=403)(scope, receive, send)
            return
        value = Identity(user.user_id, user.roles) if user else NOT_SIGNED_IN
        token = current_identity.set(value)
        try:
            await self.app(scope, receive, send)
        finally:
            current_identity.reset(token)


def me(request: Request, store: UserStore, *, allow_token: bool = False) -> User:
    """The signed-in account for this request, or a 401. Account management needs a person signed in, not a token."""
    secret = bearer(request.headers) if allow_token else None
    if secret is not None:
        found = store.resolve_token(secret)
        user = found[0] if found else None
    else:
        user = store.resolve(request.cookies.get(SESSION_COOKIE))
    if user is None:
        raise HTTPException(401, "Sign in to continue.")
    return user


def _refuse(error: AuthError) -> JSONResponse:
    status = {"locked": 429, "invalid_credentials": 401, "weak_password": 422, "bad_user": 422, "bad_roles": 422, "exists": 409,
              "no_such_user": 404, "bad_manager": 422, "last_admin": 409, "busy": 503, "invalid_code": 401, "challenge_expired": 401,
              "bad_token": 422, "too_many_tokens": 409, "mfa_not_started": 409, "mfa_enabled": 409, "mfa_required": 409, "mfa_unreadable": 409, "mfa_unavailable": 501}.get(error.code, 400)
    headers = {"Retry-After": str(error.retry_after)} if error.retry_after else {}
    return JSONResponse({"error": str(error), "code": error.code}, status_code=status, headers=headers)


def add_auth_routes(app: FastAPI, store: UserStore, *, secure_cookie: bool,
                    send_reset: Callable[[str, str], None] | None = None,
                    address_of: Callable[[str], str | None] = lambda u: None) -> None:
    from .users import SESSION_ABSOLUTE

    def set_cookie(response: JSONResponse, token: str) -> None:
        response.set_cookie(SESSION_COOKIE, token, max_age=SESSION_ABSOLUTE, httponly=True, samesite="strict", secure=secure_cookie, path="/")

    def admin(request: Request, *, token_ok: bool = False) -> User:
        user = me(request, store, allow_token=token_ok)
        if ADMIN not in user.roles:
            raise HTTPException(409, "only an administrator can manage accounts")
        return user

    @app.post("/api/auth/login")
    def login(request: Request, body: dict = Body(...)):
        """Sign in with a user name and password. Every failure looks the same; repeated failures lock the name."""
        if not HASH_SLOTS.acquire(timeout=HASH_WAIT):
            return JSONResponse({"error": "The server is busy; try again in a moment.", "code": "busy"}, status_code=503)
        try:
            user = store.authenticate(str(body.get("user", "")), str(body.get("password", "")))
        except AuthError as error:
            return _refuse(error)
        finally:
            HASH_SLOTS.release()
        if user.mfa_enabled:
            # The password is right, but that is half of it: no session and no cookie until the code is too. The challenge is
            # a short-lived, single-use token that only a correct code can redeem (a few tries, counted against the lockout).
            return {"mfa_required": True, "challenge": store.begin_challenge(user.user_id)}
        response = JSONResponse({"user": user.public()})
        set_cookie(response, store.open_session(user.user_id))  # always a new token, so an old one cannot be fixated
        return response

    @app.post("/api/auth/reset/request")
    def reset_request(body: dict = Body(...)):
        """Ask for a password-reset link by email. The answer is the same whoever is asked about, and whatever happens."""
        if send_reset is None:
            return JSONResponse({"error": "Password reset by email is not set up here. Ask an administrator.", "code": "reset_unavailable"},
                                status_code=404)
        name = str(body.get("user", "")).strip().lower()[:64]
        if store.resets.allow_request() and address_of(name):  # no address on file: nothing to send, and nothing is said
            secret = store.request_reset(name)
            if secret is not None:
                threading.Thread(target=send_reset, args=(name, secret), daemon=True).start()  # in the background: timing says nothing
        return {"ok": True, "message": "If that account can be reset by email, a link is on its way. It works for 30 minutes, once."}

    @app.post("/api/auth/reset/complete")
    def reset_complete(body: dict = Body(...)):
        """Choose a new password with the link from the email. It does not sign anyone in, and two-factor still applies."""
        if not HASH_SLOTS.acquire(timeout=HASH_WAIT):
            return JSONResponse({"error": "The server is busy; try again in a moment.", "code": "busy"}, status_code=503)
        try:
            store.complete_reset(str(body.get("token", "")), str(body.get("password", "")))
        except AuthError as error:
            return _refuse(error)
        finally:
            HASH_SLOTS.release()
        return {"ok": True}

    @app.post("/api/auth/mfa")
    def second_step(body: dict = Body(...)):
        """The second step of signing in: the challenge from the password step, and a code from the app (or a recovery code)."""
        try:
            user, method = store.complete_challenge(str(body.get("challenge", "")), str(body.get("code", "")))
        except AuthError as error:
            return _refuse(error)
        response = JSONResponse({"user": user.public()})
        set_cookie(response, store.open_session(user.user_id, method=f"password+{method}"))
        return response

    @app.post("/api/auth/logout")
    def logout(request: Request):
        store.close_session(request.cookies.get(SESSION_COOKIE))
        response = JSONResponse({"signed_out": True})
        response.delete_cookie(SESSION_COOKIE, path="/")
        return response

    @app.get("/api/me")
    def whoami(request: Request):
        return {"user": me(request, store, allow_token=True).public()}

    @app.post("/api/auth/password")
    def change_password(request: Request, body: dict = Body(...)):
        user = me(request, store)
        if not HASH_SLOTS.acquire(timeout=HASH_WAIT):
            return JSONResponse({"error": "The server is busy; try again in a moment.", "code": "busy"}, status_code=503)
        try:
            changed = store.change_password(user.user_id, str(body.get("current", "")), str(body.get("new", "")),
                                            keep_session=request.cookies.get(SESSION_COOKIE))
        except AuthError as error:
            return _refuse(error)
        finally:
            HASH_SLOTS.release()
        return {"user": changed.public()}

    @app.post("/api/auth/mfa/setup")
    def mfa_setup(request: Request):
        """Start (or restart) enrolling: a fresh secret as text and as an otpauth link for an authenticator app."""
        try:
            return store.mfa_begin(me(request, store).user_id)
        except AuthError as error:
            return _refuse(error)

    @app.post("/api/auth/mfa/enable")
    def mfa_enable(request: Request, body: dict = Body(...)):
        """Finish enrolling with a code from the app. The recovery codes are returned once and never again."""
        user = me(request, store)
        try:
            codes = store.mfa_enable(user.user_id, str(body.get("code", "")))
        except AuthError as error:
            return _refuse(error)
        return {"recovery_codes": codes, "user": store.get(user.user_id).public()}

    def sensitive(request: Request, body: dict, action):
        user = me(request, store)
        if not HASH_SLOTS.acquire(timeout=HASH_WAIT):
            return JSONResponse({"error": "The server is busy; try again in a moment.", "code": "busy"}, status_code=503)
        try:
            return action(user)
        except AuthError as error:
            return _refuse(error)
        finally:
            HASH_SLOTS.release()

    @app.post("/api/auth/mfa/disable")
    def mfa_disable(request: Request, body: dict = Body(...)):
        return sensitive(request, body, lambda u: {"user": store.mfa_disable(u.user_id, str(body.get("password", "")), str(body.get("code", ""))).public()})

    @app.post("/api/auth/mfa/recovery")
    def mfa_recovery(request: Request, body: dict = Body(...)):
        """New recovery codes (the old ones stop working), for someone who proves the password and a current code."""
        return sensitive(request, body, lambda u: {"recovery_codes": store.mfa_new_recovery_codes(u.user_id, str(body.get("password", "")), str(body.get("code", "")))})

    # administrators manage accounts
    # personal access tokens: managed by a person signed in, never by a token (the middleware refuses a token here)
    @app.get("/api/auth/tokens")
    def list_tokens(request: Request):
        user = me(request, store)
        return {"tokens": store.tokens.list(user.user_id), "scopes": list(tokens.SCOPES), "max_days": tokens.MAX_DAYS,
                "default_days": tokens.DEFAULT_DAYS, "full_allowed": not user.mfa_required}

    @app.post("/api/auth/tokens")
    def create_token(request: Request, body: dict = Body(...)):
        user = me(request, store)
        try:
            days = body.get("days")
            secret, rec = store.create_token(user.user_id, str(body.get("name", "")), str(body.get("scope", "")),
                                             None if days in (None, "") else int(days))
        except (TypeError, ValueError) as error:
            if isinstance(error, AuthError):
                return _refuse(error)
            return JSONResponse({"error": "days must be a whole number", "code": "bad_token"}, status_code=422)
        return {"token": secret, "record": rec, "note": "Copy this now: it is shown only once and cannot be recovered."}

    @app.post("/api/auth/tokens/{token_id}/revoke")
    def revoke_token(token_id: str, request: Request):
        user = me(request, store)
        if not store.tokens.revoke(user.user_id, token_id, user.user_id):
            return JSONResponse({"error": "No such token.", "code": "no_such_token"}, status_code=404)
        return {"revoked": token_id}

    @app.get("/api/users")
    def list_users(request: Request):
        admin(request, token_ok=True)  # looking only: the middleware refuses a token anything else under /api/users
        return {"users": [u.public() for u in store.list()]}

    @app.post("/api/users")
    def create_user(request: Request, body: dict = Body(...)):
        actor = admin(request)
        try:
            user = store.create(str(body.get("user_id", "")), str(body.get("password", "")), body.get("roles") or [],
                                display_name=str(body.get("display_name", "")), must_change=True, by=actor.user_id)
        except AuthError as error:
            return _refuse(error)
        return JSONResponse({"user": user.public()}, status_code=201)

    def change(request: Request, user_id: str, action: Callable[[User], User]):
        actor = admin(request)
        try:
            return {"user": action(actor).public()}
        except AuthError as error:
            return _refuse(error)

    @app.post("/api/users/{user_id}/roles")
    def set_roles(request: Request, user_id: str, body: dict = Body(...)):
        return change(request, user_id, lambda actor: store.set_roles(user_id, body.get("roles") or [], by=actor.user_id))

    @app.post("/api/users/{user_id}/manager")
    def set_manager(user_id: str, request: Request, body: dict = Body(...)):
        actor = admin(request)
        try:
            boss = body.get("manager")
            return {"user": store.set_manager(user_id, str(boss) if boss else None, by=actor.user_id).public()}
        except AuthError as error:
            return _refuse(error)

    @app.post("/api/users/{user_id}/disable")
    def disable(request: Request, user_id: str):
        return change(request, user_id, lambda actor: store.set_disabled(user_id, True, by=actor.user_id))

    @app.post("/api/users/{user_id}/enable")
    def enable(request: Request, user_id: str):
        return change(request, user_id, lambda actor: store.set_disabled(user_id, False, by=actor.user_id))

    @app.post("/api/users/{user_id}/password")
    def reset_password(request: Request, user_id: str, body: dict = Body(...)):
        """An administrator sets a new password for someone, who must change it at their next sign-in."""
        return change(request, user_id, lambda actor: store.reset_password(user_id, str(body.get("password", "")), by=actor.user_id))

    @app.post("/api/users/{user_id}/mfa/reset")
    def mfa_reset(request: Request, user_id: str):
        """For a lost phone and lost recovery codes: clears their two-factor and ends their sessions. Audited."""
        return change(request, user_id, lambda actor: store.mfa_reset(user_id, by=actor.user_id))

    @app.post("/api/users/{user_id}/unlock")
    def unlock(request: Request, user_id: str):
        def act(actor: User) -> User:
            store.unlock(user_id, by=actor.user_id)
            found = store.get(user_id)
            if found is None:
                raise AuthError("no_such_user", f"No account named {user_id}.")
            return found

        return change(request, user_id, act)
