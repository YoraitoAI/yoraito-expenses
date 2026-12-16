"""FastAPI daemon for yoraito-expenses, guarded like every Yoraito local API.

Who is acting comes from the ``X-Yoraito-User`` and ``X-Yoraito-Roles`` headers.
That is enough while the daemon is single-machine and every call already needs
the per-install key; real per-user sign-in is a later, separate decision.
"""

from __future__ import annotations

import hmac
import os
import secrets
import re
import tempfile
from collections.abc import Callable
from datetime import date
from decimal import Decimal, InvalidOperation

from fastapi import Body, FastAPI, File, Form, Header, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from starlette.background import BackgroundTask
from yoraito_core import installkey
from yoraito_core.crypto import EnvelopeCipher
from yoraito_core.localapi import LocalGuard, loopback_hosts, loopback_origins, loopback_hosts, loopback_origins
from yoraito_core.aiboundary import PolicyError as AiPolicyError
from yoraito_core.llm import LLMError
from yoraito_core.mcp.values import jsonable
from yoraito_core.secretstore import KeyringSecretStore
from yoraito_core.storage import SnapshotStore

from . import __version__, accounting_link as accounting_mod, activity, ai_assist, ai_config, auth_web, cards, evidence, export, journals as journals_mod, mailbox as mailbox_mod, notify, receipts, report_pdf, reports, snapshots, visibility, webauth
from . import notify_email, resets as resets_mod
from . import trips as trips_mod
from .capture import ScanService, review
from .duplicates import find_duplicates
from .events import EventLog
from .paths import data_root, events_path, snapshot_root
from .policy import Policy, PolicyError, ROLES
from .service import Actor, ExpenseService, NotFound
from .states import TransitionError
from .users import AuthError, UserStore

APP_NAME = "expenses"
TENANT = os.environ.get("YORAITO_EXPENSES_TENANT", "default")


def _actor(user: str | None, roles: str | None) -> Actor:
    who = auth_web.current_identity.get()
    if who is auth_web.NOT_SIGNED_IN:  # per-user sign-in is on and nobody is signed in
        raise HTTPException(401, "Sign in to continue.")
    if who is not None:  # signed in: the account says who they are and what they may do; the headers are ignored
        return Actor(who.user_id, frozenset(who.roles))
    if not user:
        raise HTTPException(401, "X-Yoraito-User header is required")
    names = {r.strip() for r in (roles or "employee").split(",") if r.strip()}
    unknown = names - set(ROLES)
    if unknown:
        raise HTTPException(400, f"unknown role(s): {', '.join(sorted(unknown))}")
    return Actor(user, frozenset(names))


def _viewer(user: str | None, roles: str | None) -> Actor | None:
    """Who is reading, when people are signed in; None in the single-machine headers mode, where everything stays visible."""
    if auth_web.current_identity.get() is None:
        return None
    return _actor(user, roles)  # 401 if nobody is signed in


def _policy_from_env() -> Policy:
    """The default policy plus the mileage rate, the one setting a company must supply (YORAITO_MILEAGE_RATE per
    YORAITO_MILEAGE_UNIT, in the base currency). An unreadable rate stops startup rather than silently paying nothing."""
    raw = os.environ.get("YORAITO_MILEAGE_RATE", "").strip()
    if not raw:
        return Policy()
    try:
        rate = Decimal(raw)
    except InvalidOperation:
        raise SystemExit(f"YORAITO_MILEAGE_RATE must be a number such as 0.67, not {raw!r}") from None
    if rate < 0:
        raise SystemExit("YORAITO_MILEAGE_RATE cannot be negative")
    return Policy(mileage_rate=rate, mileage_unit=os.environ.get("YORAITO_MILEAGE_UNIT", "km").strip() or "km")


def _install_key() -> Callable[[], str]:
    key = os.environ.get("YORAITO_EXPENSES_KEY")  # containers have no OS keychain
    path = data_root() / "install-key"

    def install_key() -> str:
        if key:
            return key
        if path.is_file():
            saved = path.read_text(encoding="utf-8").strip()
            if saved:
                return saved
        try:
            value = installkey.load_or_create(KeyringSecretStore(), APP_NAME)
        except Exception:
            # A standalone daemon has no Electron parent to unlock the keychain (and a headless
            # launch may deny it). The file key is the same shared local secret the desktop app
            # writes, with 0600 permissions, so the MCP server can still authenticate.
            value = secrets.token_urlsafe(32)
        path.write_text(value + "\n", encoding="utf-8")
        try:
            path.chmod(0o600)
        except OSError:
            pass
        return value

    return install_key


def mfa_required_roles(env: dict[str, str]) -> list[str]:
    """Roles that must use two-factor sign-in (``YORAITO_EXPENSES_MFA_REQUIRED_ROLES``, comma separated). The default is the
    roles that approve and pay (admin, finance, cfo); set it to an empty value to require it of nobody. An unknown role stops
    startup rather than silently protecting nothing."""
    raw = env.get("YORAITO_EXPENSES_MFA_REQUIRED_ROLES")
    roles = ["admin", "finance", "cfo"] if raw is None else [r.strip().lower() for r in raw.split(",") if r.strip()]
    unknown = [r for r in roles if r not in ROLES]
    if unknown:
        raise SystemExit(f"YORAITO_EXPENSES_MFA_REQUIRED_ROLES names unknown role(s): {', '.join(unknown)}. Roles are {', '.join(ROLES)}.")
    return roles


def default_user_store(svc: ExpenseService, install_key: Callable[[], str]) -> UserStore:
    """The account store for this install. Sessions are keyed from the install key, and every account change goes in the
    audit log (who did what, never a credential)."""
    def pepper() -> bytes:
        return hmac.new(install_key().encode("utf-8"), b"yoraito-expenses/session/v1", "sha256").digest()

    class MfaKey:
        """The AES-256 key for two-factor secrets, derived from the install key (so a copy of the account file alone reveals
        nothing). Changing the install key makes existing secrets unreadable; an administrator then resets two-factor."""

        def key(self, key_id: str | None = None) -> tuple[str, bytes]:
            return "mfa-1", hmac.new(install_key().encode("utf-8"), b"yoraito-expenses/mfa/v1", "sha256").digest()

    return UserStore(data_root(), pepper, audit=lambda kind, subject, actor, payload: svc.log.append(kind, f"user:{subject}", actor, payload),
                     cipher=EnvelopeCipher(MfaKey()), mfa_required_roles=mfa_required_roles(dict(os.environ)))


_HOST = re.compile(r"^(\[[0-9a-f:]+\]|[a-z0-9][a-z0-9.-]*)(:\d{1,5})?$")
_LOOPBACK = {"localhost", "127.0.0.1", "[::1]"}


def allowed_hosts(env: dict[str, str]) -> list[str]:
    """Extra Host values to accept (``YORAITO_EXPENSES_ALLOWED_HOSTS``, comma separated, exactly as the browser sends them).

    Only for per-user sign-in, where people reach the daemon through a reverse proxy under a real name. Each must be a plain
    host (no wildcards), and any that is not loopback requires ``YORAITO_EXPENSES_COOKIE_SECURE=1``: a session cookie that
    could travel over plain HTTP across a network is a stolen session waiting to happen.
    """
    hosts = [h.strip().lower() for h in (env.get("YORAITO_EXPENSES_ALLOWED_HOSTS") or "").split(",") if h.strip()]
    for host in hosts:
        if not _HOST.match(host):
            raise SystemExit(f"YORAITO_EXPENSES_ALLOWED_HOSTS: {host!r} is not a host name (no wildcards, no scheme, no path)")
    if any(h.rsplit(":", 1)[0] not in _LOOPBACK for h in hosts) and env.get("YORAITO_EXPENSES_COOKIE_SECURE") != "1":
        raise SystemExit("YORAITO_EXPENSES_ALLOWED_HOSTS names a host that is not this computer, so sessions would cross a network. "
                         "Put the daemon behind an HTTPS proxy and set YORAITO_EXPENSES_COOKIE_SECURE=1.")
    return hosts


def _assistant_from_env() -> ai_assist.Assistant | None:
    """The AI assistant from saved AI settings or YORAITO_EXPENSES_AI* environment, else None."""
    try:
        return ai_config.build_assistant()
    except ai_assist.AiConfigError as exc:
        raise SystemExit(str(exc)) from None


def public_port(listening: int, env: dict[str, str] | None = None) -> int:
    """The port the browser uses to reach the daemon."""
    raw = ((env if env is not None else os.environ).get("YORAITO_EXPENSES_PUBLIC_PORT") or "").strip()
    if not raw:
        return listening
    if not raw.isdigit() or not 1 <= int(raw) <= 65535:
        raise SystemExit(f"YORAITO_EXPENSES_PUBLIC_PORT must be a port number from 1 to 65535, not {raw!r}")
    return int(raw)


def default_service() -> ExpenseService:
    """The service over this install's event log, with the policy taken from the environment."""
    return ExpenseService(EventLog(events_path()), _policy_from_env(),
                          base_currency=os.environ.get("YORAITO_BASE_CURRENCY", "USD"))


def create_app(service: ExpenseService | None = None, *, port: int | None = None, guard: bool = True,
               scans: ScanService | None = None, assistant: ai_assist.Assistant | None = None,
               users: UserStore | None = None, mailbox=None, mailer: notify_email.Mailer | None = None,
               public_url: str = "",
               accounting: accounting_mod.AccountingLink | None = None) -> FastAPI:
    svc = service or default_service()
    scans = scans or ScanService()
    app = FastAPI(title="yoraito-expenses", version=__version__)
    if assistant is None:
        try:
            assistant = ai_config.build_assistant()
        except ai_assist.AiConfigError as exc:
            raise SystemExit(str(exc)) from None
    ai_state = {"assistant": assistant}
    install_key = _install_key()
    # Per-user sign-in (YORAITO_EXPENSES_AUTH=users): identity and roles come from accounts, not from request headers.
    mode = (os.environ.get("YORAITO_EXPENSES_AUTH") or "headers").strip().lower()
    if mode not in ("headers", "users"):
        raise SystemExit(f"YORAITO_EXPENSES_AUTH must be headers or users, not {mode!r}")
    if users is None and mode == "users":
        users = default_user_store(svc, install_key)
    if users is not None:
        app.add_middleware(auth_web.IdentityMiddleware, store=users)
        svc.chain_of = users.chain_of  # the manager step follows who reports to whom

    def roles_of(viewer: Actor) -> set[str]:
        """The roles a reader holds today: their account's, plus any a delegator has handed them."""
        return set(viewer.roles) | svc.delegated_roles(viewer.user_id)

    def team_of(viewer: Actor) -> visibility.Team | None:
        """The reader's team, when accounts exist to say who reports to whom (per-user sign-in)."""
        return visibility.Team(users.chain_of, svc.acting_for(viewer.user_id)) if users is not None else None

    def scope(viewer: Actor | None, rows: list[dict]) -> list[dict]:
        return rows if viewer is None else visibility.visible(viewer.user_id, roles_of(viewer), rows, team_of(viewer))

    def money_roles(viewer: Actor | None, allowed) -> bool:
        return viewer is None or bool(allowed(roles_of(viewer)))

    def receipt_readable(viewer: Actor | None, sha: str) -> bool:
        if viewer is None:
            return True
        uploaders = [e["actor"] for e in svc.log.read(sha) if e["type"] == "receipt.uploaded"]
        return visibility.can_see_receipt(viewer.user_id, roles_of(viewer), sha, uploaders, svc.all().values(), team_of(viewer))

    can_reset = mailer is not None and bool(public_url)  # password reset by email needs a mailbox to send from and a link to send

    @app.get("/api/auth/mode")
    def auth_mode():
        """How people are identified here. Public, because the sign-in page needs it before anyone is signed in."""
        found = {"mode": "users" if users is not None else "headers"}
        if users is not None and can_reset:
            found["reset"] = True  # only said when it is true, so the answer is unchanged where reset is not set up
        return found

    @app.exception_handler(PolicyError)
    @app.exception_handler(TransitionError)
    async def _refused(request, exc):
        return JSONResponse({"error": str(exc)}, status_code=409)

    @app.exception_handler(NotFound)
    async def _missing(request, exc):
        return JSONResponse({"error": str(exc.args[0])}, status_code=404)

    @app.exception_handler(receipts.ReceiptError)
    async def _bad_receipt(request, exc):
        return JSONResponse({"error": str(exc)}, status_code=400)

    @app.exception_handler(ValueError)
    async def _invalid(request, exc):
        return JSONResponse({"error": str(exc)}, status_code=422)

    @app.get("/api/health")
    def health():
        return {"status": "ok", "version": __version__}

    @app.get("/api/config")
    def config():
        """What the interface needs to know before it shows a form: the base currency and the receipt rules."""
        return {"base_currency": svc.base_currency, "receipt_required_over": str(svc.policy.receipt_required_over),
                "max_receipt_bytes": receipts.MAX_BYTES,
                "segregation_of_duties": svc.policy.segregation_of_duties,
                "budget_warn_pct": str(svc.policy.budget_warn_pct), "budget_block_pct": str(svc.policy.budget_block_pct),
                "mileage_rate": str(svc.policy.mileage_rate), "mileage_unit": svc.policy.mileage_unit,
                "auth": "users" if users is not None else "headers",
                "ai": ai_state["assistant"].describe() if ai_state["assistant"] else None}

    @app.get("/api/ai/settings")
    def ai_settings_get():
        return ai_config.public_status()

    @app.post("/api/ai/settings")
    def ai_settings_save(body: dict = Body(...)):
        who = auth_web.current_identity.get()
        if isinstance(who, auth_web.Identity) and "admin" not in who.roles:
            raise HTTPException(403, "Only an administrator can change AI settings.")
        try:
            status = ai_config.save_settings(
                str(body.get("choice") or "off"), str(body.get("model") or ""),
                str(body.get("base_url") or ""), str(body.get("api_key") or ""),
                str(body.get("max_usd") or ""), bool(body.get("clear_api_key")))
        except (ai_assist.AiConfigError, ValueError) as error:
            raise HTTPException(400, str(error)) from None
        try:
            ai_state["assistant"] = ai_config.build_assistant()
        except ai_assist.AiConfigError as error:
            raise HTTPException(400, str(error)) from None
        return {**status, "saved": True}

    @app.get("/api/summary")
    def summary(x_yoraito_user: str | None = Header(None), x_yoraito_roles: str | None = Header(None)):
        """The headline numbers for the expense list: totals awaiting approval and unpaid, flags, the current budget."""
        viewer = _viewer(x_yoraito_user, x_yoraito_roles)
        budgets = svc.budget_positions() if money_roles(viewer, visibility.sees_budgets) else []
        out = reports.overview(scope(viewer, list(svc.all().values())), budgets, date.today())
        out["base_currency"] = out["base_currency"] or svc.base_currency
        return jsonable(out)

    @app.get("/api/expenses")
    def list_expenses(status: str | None = None, x_yoraito_user: str | None = Header(None), x_yoraito_roles: str | None = Header(None)):
        viewer = _viewer(x_yoraito_user, x_yoraito_roles)
        rows = [e for e in scope(viewer, list(svc.all().values())) if status in (None, e["status"])]
        return jsonable(sorted(rows, key=lambda e: e["created_at"]))

    @app.get("/api/expenses/{expense_id}")
    def get_expense(expense_id: str, x_yoraito_user: str | None = Header(None), x_yoraito_roles: str | None = Header(None)):
        viewer = _viewer(x_yoraito_user, x_yoraito_roles)
        expense = svc.get(expense_id)
        if viewer is not None and not scope(viewer, [expense]):
            raise NotFound(f"no expense {expense_id}")  # not "forbidden": whether it exists is not for this person to learn
        return jsonable(expense)

    @app.post("/api/expenses")
    def create_expense(body: dict = Body(...), x_yoraito_user: str | None = Header(None),
                       x_yoraito_roles: str | None = Header(None)):
        actor = _actor(x_yoraito_user, x_yoraito_roles)
        sha = body.get("receipt_sha256")
        ocr_result = None
        if sha:
            if not receipts.verify(sha):
                raise HTTPException(422, "receipt_sha256 does not match a stored receipt; upload it first")
            # The OCR result comes from the daemon's own scan, never from the client.
            scan = scans.result(sha)
            if scan is not None:
                ocr_result = {"scan": scan, "review": review(scan, body)}
        try:
            exp = svc.create(actor, body["amount"], body["currency"], body["vendor"], date.fromisoformat(body["date"]),
                             category_id=body.get("category_id"), description=body.get("description", ""),
                             department=body.get("department"), project_id=body.get("project_id"),
                             trip_id=body.get("trip_id"), fx_rate=body.get("fx_rate"), splits=body.get("splits"),
                             receipt_sha256=sha, ocr_result=ocr_result)
        except KeyError as exc:
            raise HTTPException(422, f"missing field: {exc.args[0]}") from None
        return jsonable(exp)

    @app.post("/api/expenses/mileage")
    def create_mileage(body: dict = Body(...), x_yoraito_user: str | None = Header(None),
                       x_yoraito_roles: str | None = Header(None)):
        """A mileage claim: the server works the amount out from the distance and the company rate."""
        actor = _actor(x_yoraito_user, x_yoraito_roles)
        try:
            exp = svc.create_mileage(actor, body["distance"], date.fromisoformat(body["date"]), body["origin"],
                                     body["destination"], round_trip=bool(body.get("round_trip")),
                                     purpose=str(body.get("purpose") or ""), category_id=body.get("category_id"),
                                     department=body.get("department"), project_id=body.get("project_id"))
        except KeyError as exc:
            raise HTTPException(422, f"missing field: {exc.args[0]}") from None
        return jsonable(exp)

    @app.get("/api/reports/summary")
    def report_summary(group_by: str = "category_id", start: str | None = None, end: str | None = None,
                       statuses: str | None = None, x_yoraito_user: str | None = Header(None),
                       x_yoraito_roles: str | None = Header(None)):
        """Exact totals in the base currency. Default: approved, scheduled and paid expenses only."""
        viewer = _viewer(x_yoraito_user, x_yoraito_roles)
        wanted = tuple(s.strip() for s in statuses.split(",") if s.strip()) if statuses else reports.DEFAULT_STATUSES
        return jsonable(reports.summarize(
            svc.with_gl_account(scope(viewer, list(svc.all().values()))), group_by, statuses=wanted,
            start=date.fromisoformat(start) if start else None, end=date.fromisoformat(end) if end else None))

    @app.get("/api/exports/expenses.csv")
    def export_expenses(status: str | None = None, start: str | None = None, end: str | None = None,
                        x_yoraito_user: str | None = Header(None), x_yoraito_roles: str | None = Header(None)):
        """Every expense the reader may see (or those in the given statuses and date range) as a spreadsheet-safe CSV."""
        viewer = _viewer(x_yoraito_user, x_yoraito_roles)
        try:
            lo = date.fromisoformat(start) if start else None
            hi = date.fromisoformat(end) if end else None
        except ValueError:
            raise HTTPException(422, "start and end must be dates like 2026-11-30") from None
        wanted = tuple(s.strip() for s in status.split(",") if s.strip()) if status else None
        names = {c["category_id"]: c.get("name") or c["category_id"] for c in svc.categories().values()}
        # a byte-order mark so Excel opens the file as UTF-8 and keeps accents in vendor names
        body = "\ufeff" + export.expenses_csv(svc.with_gl_account(scope(viewer, list(svc.all().values()))), names, statuses=wanted, start=lo, end=hi)
        return Response(body.encode("utf-8"), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="expenses.csv"'})

    @app.get("/api/exports/expenses.xlsx")
    def export_expenses_xlsx(status: str | None = None, start: str | None = None, end: str | None = None,
                             x_yoraito_user: str | None = Header(None), x_yoraito_roles: str | None = Header(None)):
        """The expenses the reader may see as an Excel workbook (an Expenses sheet and totals by category and GL account)."""
        viewer = _viewer(x_yoraito_user, x_yoraito_roles)
        try:
            lo = date.fromisoformat(start) if start else None
            hi = date.fromisoformat(end) if end else None
        except ValueError:
            raise HTTPException(422, "start and end must be dates like 2026-11-30") from None
        wanted = tuple(s.strip() for s in status.split(",") if s.strip()) if status else None
        names = {c["category_id"]: c.get("name") or c["category_id"] for c in svc.categories().values()}
        try:
            body = export.expenses_xlsx(svc.with_gl_account(scope(viewer, list(svc.all().values()))), names, statuses=wanted, start=lo, end=hi)
        except ImportError as exc:
            raise HTTPException(501, str(exc)) from None
        return Response(body, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": 'attachment; filename="expenses.xlsx"'})

    def _accounting_only(user: str | None, roles: str | None) -> None:
        # Checked against the caller's roles in either mode: journals are money, so even the claimed-identity mode asks.
        if not (roles_of(_actor(user, roles)) & svc.ACCOUNTING_ROLES):
            raise PolicyError("only finance can use the accounting journals")

    def _payable() -> str | None:
        return (os.environ.get("YORAITO_GL_PAYABLE") or "").strip() or None

    @app.get("/api/journals")
    def list_journals(x_yoraito_user: str | None = Header(None), x_yoraito_roles: str | None = Header(None)):
        """Past journals, and what is waiting to go into the next one (finance only)."""
        _accounting_only(x_yoraito_user, x_yoraito_roles)
        payable = _payable()
        waiting, skipped = svc.journal_ready(payable or "unset")
        past = sorted(svc.journals().values(), key=lambda j: (j["created_at"], j["journal_id"]), reverse=True)
        return jsonable({"payable_account": payable, "formats": list(journals_mod.FORMATS),
                         "waiting": {"count": len(waiting), "total": sum((Decimal(ln["debit"]) for e in waiting for ln in e["lines"]), Decimal(0))},
                         "skipped": skipped, "journals": [{k: v for k, v in j.items() if k != "entries"} for j in past]})

    @app.post("/api/journals")
    def create_journal(body: dict = Body(...), x_yoraito_user: str | None = Header(None), x_yoraito_roles: str | None = Header(None)):
        """Put every approved expense not yet exported into a new journal. Each expense goes into one journal, once."""
        try:
            lo = date.fromisoformat(body["start"]) if body.get("start") else None
            hi = date.fromisoformat(body["end"]) if body.get("end") else None
        except ValueError:
            raise HTTPException(422, "start and end must be dates like 2026-11-30") from None
        return jsonable(svc.create_journal(_actor(x_yoraito_user, x_yoraito_roles), str(body.get("format", "csv")), _payable(), lo, hi))

    def _linked() -> accounting_mod.AccountingLink:
        if accounting is None:
            raise HTTPException(404, "no accounting system is connected (see the README, \"Connect your accounting system\")")
        return accounting

    def _from_books(action):
        try:
            return action()
        except accounting_mod.LinkError as exc:
            raise HTTPException(502, str(exc)) from None

    @app.get("/api/accounting/link")
    def accounting_link_status(x_yoraito_user: str | None = Header(None), x_yoraito_roles: str | None = Header(None)):
        """Whether an accounting system is connected, and its chart of accounts (read, never written). Finance only."""
        _accounting_only(x_yoraito_user, x_yoraito_roles)
        if accounting is None:
            return {"connected": False}
        chart = _from_books(accounting.chart)
        return {**accounting.status(), "chart": chart}

    @app.post("/api/accounting/link/sync")
    def accounting_link_sync(x_yoraito_user: str | None = Header(None), x_yoraito_roles: str | None = Header(None)):
        _accounting_only(x_yoraito_user, x_yoraito_roles)
        _from_books(_linked().sync_chart)
        return {**_linked().status(), "chart": _linked().chart(sync=False)}

    @app.post("/api/journals/{journal_id}/check")
    def check_journal(journal_id: str, x_yoraito_user: str | None = Header(None), x_yoraito_roles: str | None = Header(None)):
        """Read the ledger back from the accounting system and say which of this journal's expenses are booked there."""
        _accounting_only(x_yoraito_user, x_yoraito_roles)
        found = svc.journals().get(journal_id)
        if found is None:
            raise NotFound(f"no journal {journal_id}")
        return _from_books(lambda: _linked().check(found))

    @app.get("/api/journals/{journal_id}/download")
    def download_journal(journal_id: str, date_format: str | None = None, x_yoraito_user: str | None = Header(None),
                         x_yoraito_roles: str | None = Header(None)):
        _accounting_only(x_yoraito_user, x_yoraito_roles)
        found = svc.journals().get(journal_id)
        if found is None:
            raise NotFound(f"no journal {journal_id}")
        text = journals_mod.render(found, found["format"], date_format)
        ext = {"csv": "csv", "xero": "csv", "quickbooks": "iif"}[found["format"]]
        return Response(("\ufeff" + text if ext == "csv" else text).encode("utf-8"),
                        media_type="text/csv; charset=utf-8" if ext == "csv" else "text/plain; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{journal_id}-{found["format"]}.{ext}"'})

    @app.get("/api/exports/report.pdf")
    def export_report_pdf(status: str | None = None, start: str | None = None, end: str | None = None,
                          with_receipts: bool = Query(True, alias="receipts"),
                          x_yoraito_user: str | None = Header(None), x_yoraito_roles: str | None = Header(None)):
        actor = _actor(x_yoraito_user, x_yoraito_roles)
        if with_receipts and not actor.roles & {"finance", "admin"}:
            raise PolicyError("only finance can include receipts in a report; ask for it without them (receipts=0)")
        try:
            lo = date.fromisoformat(start) if start else None
            hi = date.fromisoformat(end) if end else None
        except ValueError:
            raise HTTPException(422, "start and end must be dates like 2026-11-30") from None
        wanted = tuple(s.strip() for s in status.split(",") if s.strip()) if status else None
        rows = export.select(svc.with_gl_account(list(svc.all().values())), statuses=wanted, start=lo, end=hi)
        shown = len({e["receipt_sha256"] for e in rows if e.get("receipt_sha256")}) if with_receipts else 0
        if shown > report_pdf.MAX_RECEIPTS:
            raise HTTPException(422, f"{shown} receipts is more than one report holds ({report_pdf.MAX_RECEIPTS}); narrow the dates or status, or leave the receipts out (receipts=0)")
        events = svc.log.read()
        intact, broken_at = svc.log.verify()
        names = {c["category_id"]: c.get("name") or c["category_id"] for c in svc.categories().values()}
        tmp = tempfile.NamedTemporaryFile(prefix="report-", suffix=".pdf", delete=False)
        try:
            with tmp:
                report_pdf.build(tmp, rows, category_names=names, log_intact=intact, first_break_line=broken_at,
                                 events_in_log=len(events), generated_by=actor.user_id, include_receipts=with_receipts,
                                 filters={"status": ", ".join(wanted) if wanted else "", "from": start, "to": end})
        except ImportError as exc:
            os.unlink(tmp.name)
            raise HTTPException(501, str(exc)) from None
        except BaseException:
            os.unlink(tmp.name)
            raise
        return FileResponse(tmp.name, media_type="application/pdf", filename="expense-report.pdf",
                            background=BackgroundTask(os.unlink, tmp.name))

    @app.get("/api/exports/evidence.zip")
    def export_evidence(status: str | None = None, start: str | None = None, end: str | None = None,
                        x_yoraito_user: str | None = Header(None), x_yoraito_roles: str | None = Header(None)):
        """A ZIP for an audit: the expenses, their receipt files, their history and a manifest of hashes.

        Finance or admin only: it carries every employee's receipts, which the expense list does not.
        """
        actor = _actor(x_yoraito_user, x_yoraito_roles)
        if not actor.roles & {"finance", "admin"}:
            raise PolicyError("only finance can export an evidence pack")
        try:
            lo = date.fromisoformat(start) if start else None
            hi = date.fromisoformat(end) if end else None
        except ValueError:
            raise HTTPException(422, "start and end must be dates like 2026-11-30") from None
        wanted = tuple(s.strip() for s in status.split(",") if s.strip()) if status else None
        rows = export.select(svc.with_gl_account(scope(_viewer(x_yoraito_user, x_yoraito_roles), list(svc.all().values()))), statuses=wanted, start=lo, end=hi)
        intact, broken_at = svc.log.verify()
        names = {c["category_id"]: c.get("name") or c["category_id"] for c in svc.categories().values()}
        # a temporary file, not memory: a year of receipts can be large. It is removed once the response is sent.
        tmp = tempfile.NamedTemporaryFile(prefix="evidence-", suffix=".zip", delete=False)
        try:
            with tmp:
                evidence.build(tmp, rows, svc.log.read(), log_intact=intact, first_break_line=broken_at,
                               category_names=names, filters={"status": wanted, "start": start, "end": end})
        except BaseException:
            os.unlink(tmp.name)
            raise
        return FileResponse(tmp.name, media_type="application/zip", filename="evidence-pack.zip",
                            background=BackgroundTask(os.unlink, tmp.name))

    @app.get("/api/delegations")
    def list_delegations(x_yoraito_user: str | None = Header(None), x_yoraito_roles: str | None = Header(None)):
        """Delegations of approval authority, newest first, with their status today. Signed in, you see the ones you gave or
        received, unless you handle money (finance, CFO, admin), who see all of them."""
        viewer = _viewer(x_yoraito_user, x_yoraito_roles)
        rows = svc.delegation_list()
        if viewer is not None and not visibility.sees_payments(roles_of(viewer)):
            rows = [d for d in rows if viewer.user_id in (d["delegator"], d["delegate"])]
        return jsonable(rows)

    @app.post("/api/delegations")
    def create_delegation(body: dict = Body(...), x_yoraito_user: str | None = Header(None),
                          x_yoraito_roles: str | None = Header(None)):
        actor = _actor(x_yoraito_user, x_yoraito_roles)
        try:
            return jsonable(svc.delegate(actor, str(body["delegate"]), str(body["role"]),
                                         date.fromisoformat(body["start"]), date.fromisoformat(body["end"])))
        except KeyError as exc:
            raise HTTPException(422, f"missing field: {exc.args[0]}") from None

    @app.post("/api/delegations/{delegation_id}/revoke")
    def revoke_delegation(delegation_id: str, x_yoraito_user: str | None = Header(None),
                          x_yoraito_roles: str | None = Header(None)):
        return jsonable(svc.revoke_delegation(_actor(x_yoraito_user, x_yoraito_roles), delegation_id))

    @app.get("/api/trips")
    def list_trips(x_yoraito_user: str | None = Header(None), x_yoraito_roles: str | None = Header(None)):
        """Trips, newest first, each with what has been spent. A traveller sees their own; managers, finance, the CFO and admins
        (who decide them) see all. Drafts are counted only for the traveller."""
        viewer = _viewer(x_yoraito_user, x_yoraito_roles)
        everyone = viewer is None or bool(roles_of(viewer) & trips_mod.APPROVERS)
        everything = list(svc.all().values())
        rows = []
        for t in svc.trips().values():
            if not everyone and t["owner"] != viewer.user_id:
                continue
            mine = viewer is None or t["owner"] == viewer.user_id
            rows.append({**t, "summary": trips_mod.summarize(t, everything, owner_view=mine)})
        rows.sort(key=lambda t: (t["start"], t["trip_id"]), reverse=True)
        return jsonable(rows)

    @app.post("/api/trips")
    def request_trip(body: dict = Body(...), x_yoraito_user: str | None = Header(None), x_yoraito_roles: str | None = Header(None)):
        try:
            return jsonable(svc.request_trip(_actor(x_yoraito_user, x_yoraito_roles), str(body["name"]), str(body["destination"]),
                                             date.fromisoformat(body["start"]), date.fromisoformat(body["end"]),
                                             str(body.get("purpose") or ""), body.get("budget")))
        except KeyError as exc:
            raise HTTPException(422, f"missing field: {exc.args[0]}") from None

    def _trip_visible(trip_id: str, user: str | None, roles: str | None) -> None:
        viewer = _viewer(user, roles)
        found = svc.trips().get(trip_id)
        if found is None or (viewer is not None and not (roles_of(viewer) & trips_mod.APPROVERS) and found["owner"] != viewer.user_id):
            raise NotFound(f"no trip {trip_id}")  # someone else's trip looks the same as one that does not exist

    @app.post("/api/trips/{trip_id}/{action}")
    def decide_trip(trip_id: str, action: str, body: dict = Body(default={}), x_yoraito_user: str | None = Header(None),
                    x_yoraito_roles: str | None = Header(None)):
        _trip_visible(trip_id, x_yoraito_user, x_yoraito_roles)
        actor = _actor(x_yoraito_user, x_yoraito_roles)
        if action == "approve":
            return jsonable(svc.decide_trip(actor, trip_id, True, str(body.get("comment", ""))))
        if action == "reject":
            return jsonable(svc.decide_trip(actor, trip_id, False, str(body.get("comment", ""))))
        if action == "cancel":
            return jsonable(svc.cancel_trip(actor, trip_id))
        raise HTTPException(404, f"unknown action {action!r}")

    def card_view(viewer: Actor | None, only: str | None = None) -> dict:
        """Card lines as this viewer may see them."""
        lines = svc.card_lines()
        seeing_all = viewer is None or visibility.sees_payments(roles_of(viewer))
        rows = [ln for ln in lines.values() if seeing_all or ln["cardholder"] == viewer.user_id]
        everything = svc.all()
        readable = scope(viewer, list(everything.values()))
        taken = {ln["expense_id"] for ln in lines.values() if ln["expense_id"]}
        out = []
        for ln in sorted(rows, key=lambda r: (r["date"], r["line_id"]), reverse=True):
            mine = [e for e in readable if e["owner"] == ln["cardholder"]]
            out.append(cards.present(ln, everything, mine, taken))
        counts = {k: sum(1 for r in out if r["state"] == k) for k in ("matched", "suggested", "unmatched", "dismissed", "credit")}
        counts["missing_receipt"] = sum(1 for r in out if r["missing_receipt"])
        return {"lines": jsonable(out), "counts": counts}

    @app.get("/api/cards/lines")
    def card_lines(x_yoraito_user: str | None = Header(None), x_yoraito_roles: str | None = Header(None)):
        """Card charges and what is left to do about each. Cardholders see their own; finance sees everyone's."""
        return card_view(_viewer(x_yoraito_user, x_yoraito_roles))

    @app.post("/api/cards/import")
    async def import_card_statement(file: UploadFile = File(...), cardholder: str = Form(""), card_label: str = Form(""),
                                    date_order: str = Form(""), charges: str = Form(""),
                                    x_yoraito_user: str | None = Header(None), x_yoraito_roles: str | None = Header(None)):
        """Finance imports a CSV or OFX statement for one cardholder. Charges already imported are skipped."""
        actor = _actor(x_yoraito_user, x_yoraito_roles)
        data = await file.read(cards.MAX_BYTES + 1)
        return svc.import_statement(actor, cardholder, data, card_label=card_label, filename=file.filename or "",
                                    dayfirst={"day": True, "month": False}.get(date_order),
                                    charges_negative={"negative": True, "positive": False}.get(charges))

    def _line_visible(line_id: str, user: str | None, roles: str | None) -> None:
        viewer = _viewer(user, roles)
        found = svc.card_lines().get(line_id)
        if found is None or (viewer is not None and not visibility.sees_payments(roles_of(viewer))
                             and found["cardholder"] != viewer.user_id):
            raise NotFound(f"no card line {line_id}")  # someone else's charge looks the same as one that does not exist

    @app.post("/api/cards/lines/{line_id}/match")
    def match_card_line(line_id: str, body: dict = Body(...), x_yoraito_user: str | None = Header(None),
                        x_yoraito_roles: str | None = Header(None)):
        _line_visible(line_id, x_yoraito_user, x_yoraito_roles)
        viewer = _viewer(x_yoraito_user, x_yoraito_roles)
        expense_id = str(body.get("expense_id", ""))
        if viewer is not None and expense_id not in {e["id"] for e in scope(viewer, list(svc.all().values()))}:
            raise NotFound(f"no expense {expense_id}")
        svc.match_card_line(_actor(x_yoraito_user, x_yoraito_roles), line_id, expense_id)
        return card_view(viewer)

    @app.post("/api/cards/lines/{line_id}/unmatch")
    def unmatch_card_line(line_id: str, x_yoraito_user: str | None = Header(None), x_yoraito_roles: str | None = Header(None)):
        _line_visible(line_id, x_yoraito_user, x_yoraito_roles)
        svc.unmatch_card_line(_actor(x_yoraito_user, x_yoraito_roles), line_id)
        return card_view(_viewer(x_yoraito_user, x_yoraito_roles))

    @app.post("/api/cards/lines/{line_id}/dismiss")
    def dismiss_card_line(line_id: str, body: dict = Body(...), x_yoraito_user: str | None = Header(None),
                          x_yoraito_roles: str | None = Header(None)):
        _line_visible(line_id, x_yoraito_user, x_yoraito_roles)
        svc.dismiss_card_line(_actor(x_yoraito_user, x_yoraito_roles), line_id, str(body.get("note", "")))
        return card_view(_viewer(x_yoraito_user, x_yoraito_roles))

    @app.post("/api/cards/lines/{line_id}/restore")
    def restore_card_line(line_id: str, x_yoraito_user: str | None = Header(None), x_yoraito_roles: str | None = Header(None)):
        _line_visible(line_id, x_yoraito_user, x_yoraito_roles)
        svc.restore_card_line(_actor(x_yoraito_user, x_yoraito_roles), line_id)
        return card_view(_viewer(x_yoraito_user, x_yoraito_roles))

    @app.get("/api/activity")
    def my_activity(x_yoraito_user: str | None = Header(None), x_yoraito_roles: str | None = Header(None)):
        """What happened that concerns the caller, newest first. Derived from the event log; nothing is stored."""
        actor = _actor(x_yoraito_user, x_yoraito_roles)
        items = activity.feed(svc.log.read(), svc.all(), actor.user_id)
        return {"items": jsonable(items), "latest_seq": items[0]["seq"] if items else 0}

    @app.get("/api/proposals")
    def list_proposals(status: str | None = None, x_yoraito_user: str | None = Header(None), x_yoraito_roles: str | None = Header(None)):
        viewer = _viewer(x_yoraito_user, x_yoraito_roles)
        rows = svc.proposals(status)
        if viewer is not None and "admin" not in viewer.roles:
            rows = [r for r in rows if viewer.user_id in (r.get("on_behalf_of"), r.get("proposed_by"))]
        return jsonable(rows)

    @app.post("/api/proposals")
    def propose(body: dict = Body(...), x_yoraito_user: str | None = Header(None),
                x_yoraito_roles: str | None = Header(None)):
        """Suggest a change on behalf of the calling user. Records it; changes nothing until it is approved."""
        actor = _actor(x_yoraito_user, x_yoraito_roles)
        try:
            return jsonable(svc.propose(str(body.get("proposed_by") or "api"), actor.user_id, body["action"],
                                        body.get("payload") or {}, str(body.get("summary") or "")))
        except KeyError as exc:
            raise HTTPException(422, f"missing field: {exc.args[0]}") from None

    @app.post("/api/proposals/{proposal_id}/approve")
    def approve_proposal(proposal_id: str, x_yoraito_user: str | None = Header(None),
                         x_yoraito_roles: str | None = Header(None)):
        return jsonable(svc.approve_proposal(_actor(x_yoraito_user, x_yoraito_roles), proposal_id))

    @app.post("/api/proposals/{proposal_id}/reject")
    def reject_proposal(proposal_id: str, body: dict = Body(default={}), x_yoraito_user: str | None = Header(None),
                        x_yoraito_roles: str | None = Header(None)):
        return jsonable(svc.reject_proposal(_actor(x_yoraito_user, x_yoraito_roles), proposal_id,
                                            str(body.get("comment") or "")))

    @app.get("/api/categories")
    def list_categories():
        return jsonable(sorted(svc.categories().values(), key=lambda c: c["category_id"]))

    ai_categories: dict[str, str | None] = {}  # vendor -> what the model said, so a vendor is sent at most once per run

    def suggest_with_ai(who: Callable[[], Actor], vendor: str | None) -> dict | None:
        """Rules and history first. Only when they know nothing, and AI is on, ask the model about the vendor name.
        The answer is a low-confidence suggestion a person confirms; a failed call is simply no suggestion."""
        current = ai_state["assistant"]
        own = svc.suggest_category(vendor)
        if own is not None or current is None or not ai_assist.tidy_vendor(vendor):
            return own
        key = ai_assist.tidy_vendor(vendor).casefold()
        if key not in ai_categories:
            try:
                ai_categories[key] = current.categorize(vendor, list(svc.categories().values()))
            except (AiPolicyError, LLMError):
                return None  # not remembered, so it is tried again later
            desc = current.describe()
            svc.log.append("ai.categorize", f"vendor:{key[:40]}", who().user_id,
                           {"provider": desc["provider"], "model": desc["model"], "local": desc["local"],
                            "answered": ai_categories[key] is not None})
        found = ai_categories[key]
        if found is None:
            return None
        where = "on this computer" if current.describe()["local"] else "by a cloud provider"
        return {"category_id": found, "confidence": "low", "source": "ai",
                "reason": f"suggested by the AI model ({current.describe()['model']}, run {where}) from the vendor name alone"}

    @app.get("/api/categories/suggest")
    def suggest_category(vendor: str, x_yoraito_user: str | None = Header(None), x_yoraito_roles: str | None = Header(None)):
        return {"vendor": vendor, "suggestion": suggest_with_ai(lambda: _actor(x_yoraito_user, x_yoraito_roles), vendor)}

    @app.post("/api/categories")
    def set_category(body: dict = Body(...), x_yoraito_user: str | None = Header(None),
                     x_yoraito_roles: str | None = Header(None)):
        actor = _actor(x_yoraito_user, x_yoraito_roles)
        try:
            return jsonable(svc.set_category(
                actor, body["category_id"], body["name"], parent_id=body.get("parent_id"),
                gl_account_code=body.get("gl_account_code"), color=body.get("color"), icon=body.get("icon"),
                limit_amount=body.get("limit_amount")))
        except KeyError as exc:
            raise HTTPException(422, f"missing field: {exc.args[0]}") from None

    @app.delete("/api/categories/{category_id}")
    def remove_category(category_id: str, x_yoraito_user: str | None = Header(None),
                        x_yoraito_roles: str | None = Header(None)):
        svc.remove_category(_actor(x_yoraito_user, x_yoraito_roles), category_id)
        return {"removed": category_id}

    @app.get("/api/vendor-rules")
    def list_vendor_rules():
        return jsonable(list(svc.vendor_rules().values()))

    @app.post("/api/vendor-rules")
    def set_vendor_rule(body: dict = Body(...), x_yoraito_user: str | None = Header(None),
                        x_yoraito_roles: str | None = Header(None)):
        actor = _actor(x_yoraito_user, x_yoraito_roles)
        try:
            return jsonable(svc.set_vendor_rule(actor, body["pattern"], body["category_id"], body.get("rule_id")))
        except KeyError as exc:
            raise HTTPException(422, f"missing field: {exc.args[0]}") from None

    @app.delete("/api/vendor-rules/{rule_id}")
    def remove_vendor_rule(rule_id: str, x_yoraito_user: str | None = Header(None),
                           x_yoraito_roles: str | None = Header(None)):
        svc.remove_vendor_rule(_actor(x_yoraito_user, x_yoraito_roles), rule_id)
        return {"removed": rule_id}

    @app.get("/api/budgets")
    def list_budgets(x_yoraito_user: str | None = Header(None), x_yoraito_roles: str | None = Header(None)):
        viewer = _viewer(x_yoraito_user, x_yoraito_roles)
        return jsonable(svc.budget_positions() if money_roles(viewer, visibility.sees_budgets) else [])

    @app.post("/api/budgets")
    def set_budget(body: dict = Body(...), x_yoraito_user: str | None = Header(None),
                   x_yoraito_roles: str | None = Header(None)):
        actor = _actor(x_yoraito_user, x_yoraito_roles)
        try:
            return jsonable(svc.set_budget(actor, body["period"], body["amount"], category_id=body.get("category_id"),
                                           project_id=body.get("project_id"), department=body.get("department"),
                                           budget_id=body.get("budget_id")))
        except KeyError as exc:
            raise HTTPException(422, f"missing field: {exc.args[0]}") from None

    @app.delete("/api/budgets/{budget_id}")
    def remove_budget(budget_id: str, x_yoraito_user: str | None = Header(None),
                      x_yoraito_roles: str | None = Header(None)):
        svc.remove_budget(_actor(x_yoraito_user, x_yoraito_roles), budget_id)
        return {"removed": budget_id}

    @app.post("/api/receipts")
    async def upload_receipt(file: UploadFile = File(...), x_yoraito_user: str | None = Header(None),
                             x_yoraito_roles: str | None = Header(None)):
        """Store a receipt and start reading it. Poll ``/scan``; nothing is created until the person confirms."""
        actor = _actor(x_yoraito_user, x_yoraito_roles)
        data = await file.read(receipts.MAX_BYTES + 1)  # never buffer more than the cap
        stored = receipts.store(data)
        status = scans.submit(stored)
        if auth_web.current_identity.get() is not None and actor.user_id not in {
                e["actor"] for e in svc.log.read(stored.sha256) if e["type"] == "receipt.uploaded"}:
            svc.log.append("receipt.uploaded", stored.sha256, actor.user_id, {})  # so they can read it before it is on an expense
        return describe_receipt(actor, stored, status)

    def describe_receipt(actor: Actor, stored, status: str) -> dict:
        """What a person is told about a stored receipt: its type, reading status and any other expense it is already on."""
        everything = list(svc.all().values())
        found = [m.to_dict() for m in find_duplicates({"receipt_sha256": stored.sha256}, everything)]
        reply = {"sha256": stored.sha256, "media_type": stored.media_type, "already_stored": stored.already_stored,
                 "scan_status": status, "duplicates": found}
        if auth_web.current_identity.get() is not None:
            # Signed in: tell them of a duplicate on an expense they cannot read without saying whose it is.
            # A double claim must still be caught.
            seen = {e["id"] for e in scope(actor, everything)}
            reply["duplicates"] = [m for m in found if m["expense_id"] in seen]
            reply["hidden_duplicates"] = len(found) - len(reply["duplicates"])
        return reply

    @app.get("/api/receipts/{sha256}")
    def receipt_info(sha256: str, x_yoraito_user: str | None = Header(None), x_yoraito_roles: str | None = Header(None)):
        """An already-stored receipt (one that came by email, say) described as an upload is, so it can start an expense."""
        found = receipts.find(sha256)
        if found is None or not receipt_readable(_viewer(x_yoraito_user, x_yoraito_roles), sha256):
            raise NotFound(f"no receipt {sha256[:12]}")
        return describe_receipt(_actor(x_yoraito_user, x_yoraito_roles), found, scans.status(sha256)["status"])

    @app.get("/api/mailbox")
    def mailbox_ledger(x_yoraito_user: str | None = Header(None), x_yoraito_roles: str | None = Header(None)):
        """Every message the receipts mailbox has looked at. Finance and admin see all of it; everyone else, only their own."""
        if mailbox is None:
            return {"enabled": False, "entries": []}
        viewer = _viewer(x_yoraito_user, x_yoraito_roles)
        everyone = viewer is None or bool(roles_of(viewer) & {"finance", "cfo", "admin"})
        return {"enabled": True, "last_error": mailbox.last_error,
                "entries": mailbox.ledger(None if everyone else viewer.user_id)}

    @app.get("/api/receipts/{sha256}/scan")
    def receipt_scan(sha256: str, x_yoraito_user: str | None = Header(None), x_yoraito_roles: str | None = Header(None)):
        if receipts.find(sha256) is None or not receipt_readable(_viewer(x_yoraito_user, x_yoraito_roles), sha256):
            raise NotFound(f"no receipt {sha256[:12]}")
        state = scans.status(sha256)
        if state["status"] == "done":  # the vendor OCR read also gets a category suggestion
            vendor = state["result"].get("suggestion", {}).get("vendor", {}).get("value")
            state = {**state, "category_suggestion": suggest_with_ai(lambda: _actor(x_yoraito_user, x_yoraito_roles), vendor)}
        return state

    @app.post("/api/receipts/{sha256}/assist")
    def assist_receipt(sha256: str, x_yoraito_user: str | None = Header(None), x_yoraito_roles: str | None = Header(None)):
        """Ask the configured AI model to read this receipt's OCR text. A suggestion only; see ai_assist.py."""
        actor = _actor(x_yoraito_user, x_yoraito_roles)
        current = ai_state["assistant"]
        if current is None:
            raise HTTPException(501, "AI help is not turned on. Open AI settings to choose a model (or set YORAITO_EXPENSES_AI).")
        if receipts.find(sha256) is None:
            raise HTTPException(404, "no such receipt")
        scan = scans.result(sha256)
        if scan is None:
            raise HTTPException(409, "the receipt has not finished being read yet")
        try:
            result = current.read_receipt(ai_assist.receipt_text(scan), list(svc.categories().values()))
        except AiPolicyError as exc:
            raise HTTPException(409, str(exc)) from None
        except LLMError as exc:
            raise HTTPException(502, f"the AI model could not be reached or answered badly: {exc}") from None
        desc = current.describe()
        # Audit: who used which model, whether it was local, how much text, which fields came back. Never the text or reply.
        svc.log.append("ai.assist", sha256, actor.user_id, {"provider": desc["provider"], "model": desc["model"],
                                                            "local": desc["local"], "chars": result["chars"],
                                                            "fields": sorted(result["fields"]), "dropped": len(result["dropped"])})
        return {**ai_assist.as_suggestions(result, desc, scan), "dropped": result["dropped"], "ai": desc}

    @app.get("/api/receipts/{sha256}/file")
    def receipt_file(sha256: str, x_yoraito_user: str | None = Header(None), x_yoraito_roles: str | None = Header(None)):
        found = receipts.find(sha256)
        if found is None or not receipt_readable(_viewer(x_yoraito_user, x_yoraito_roles), sha256):
            raise NotFound(f"no receipt {sha256[:12]}")
        return FileResponse(found.path, media_type=found.media_type)

    @app.get("/api/receipts/{sha256}/preview")
    def receipt_preview(sha256: str, x_yoraito_user: str | None = Header(None), x_yoraito_roles: str | None = Header(None)):
        """A picture of the receipt a browser can show: the image itself, or page 1 of a PDF as a PNG."""
        if not receipt_readable(_viewer(x_yoraito_user, x_yoraito_roles), sha256):
            raise NotFound(f"no receipt {sha256[:12]}")
        shown = receipts.preview(sha256)
        if shown is None:
            raise NotFound(f"no receipt {sha256[:12]}")
        return FileResponse(shown[0], media_type=shown[1])

    @app.post("/api/expenses/{expense_id}/{action}")
    def act(expense_id: str, action: str, body: dict = Body(default={}), x_yoraito_user: str | None = Header(None),
            x_yoraito_roles: str | None = Header(None)):
        actor = _actor(x_yoraito_user, x_yoraito_roles)
        if action in ("submit", "recall", "resubmit", "void"):
            return jsonable(getattr(svc, action)(actor, expense_id))
        if action == "receipt":  # attach a stored receipt to a draft: its owner only, and only one they may read
            sha = str(body.get("sha256", ""))
            if receipts.find(sha) is None or not receipt_readable(_viewer(x_yoraito_user, x_yoraito_roles), sha):
                raise NotFound(f"no receipt {sha[:12]}")
            return jsonable(svc.update(actor, expense_id, receipt_sha256=sha))
        if action == "approve":
            return jsonable(svc.approve(actor, expense_id, body.get("comment", "")))
        if action == "reject":
            return jsonable(svc.reject(actor, expense_id, body.get("comment", "")))
        if action == "pay":
            return jsonable(svc.pay(actor, expense_id, date.fromisoformat(body["paid_date"]), body.get("reference", "")))
        raise HTTPException(404, f"unknown action {action!r}")

    @app.post("/api/batches")
    def schedule(body: dict = Body(...), x_yoraito_user: str | None = Header(None),
                 x_yoraito_roles: str | None = Header(None)):
        actor = _actor(x_yoraito_user, x_yoraito_roles)
        return jsonable(svc.schedule(actor, body["expense_ids"], body["method"], date.fromisoformat(body["scheduled_date"])))

    @app.get("/api/batches")
    def list_batches(x_yoraito_user: str | None = Header(None), x_yoraito_roles: str | None = Header(None)):
        """Reimbursement batches, newest first, with each person's payout and the batch's status (payment roles only)."""
        viewer = _viewer(x_yoraito_user, x_yoraito_roles)
        return jsonable(svc.batches() if money_roles(viewer, visibility.sees_payments) else [])

    @app.get("/api/batches/{batch_id}")
    def get_batch(batch_id: str, x_yoraito_user: str | None = Header(None), x_yoraito_roles: str | None = Header(None)):
        viewer = _viewer(x_yoraito_user, x_yoraito_roles)
        if not money_roles(viewer, visibility.sees_payments):
            raise NotFound(f"no batch {batch_id}")
        return jsonable(svc.batch(batch_id))

    @app.post("/api/batches/{batch_id}/pay")
    def pay_batch(batch_id: str, body: dict = Body(default={}), x_yoraito_user: str | None = Header(None),
                  x_yoraito_roles: str | None = Header(None)):
        """Record payment of everything in the batch still waiting for it, all or nothing."""
        actor = _actor(x_yoraito_user, x_yoraito_roles)
        try:
            paid_date = date.fromisoformat(body["paid_date"])
        except KeyError:
            raise HTTPException(422, "missing field: paid_date") from None
        return jsonable(svc.pay_batch(actor, batch_id, paid_date, str(body.get("reference") or "")))

    @app.get("/api/audit/verify")
    def verify():
        ok, line = svc.log.verify()
        return {"intact": ok, "first_break_line": line, "events": len(svc.log.read())}

    @app.post("/api/snapshots/sync")
    def sync(x_yoraito_user: str | None = Header(None), x_yoraito_roles: str | None = Header(None)):
        if not money_roles(_viewer(x_yoraito_user, x_yoraito_roles), visibility.sees_payments):
            raise PolicyError("only finance can write the analytics snapshots")
        store = SnapshotStore(snapshot_root())
        return {ds: {"snapshot_id": sid, "created": created}
                for ds, (sid, created) in snapshots.sync(store, TENANT, svc.log.read()).items()}

    if users is not None:
        def send_reset(user_id: str, secret: str) -> None:
            try:
                mailer.send(mailer.people[user_id], "Reset your Yoraito Expenses password",
                            "Someone asked to reset the password for your account.\n\n"
                            f"Open this link within 30 minutes to choose a new one (it works once):\n{resets_mod.link_for(public_url, secret)}\n\n"
                            "If it was not you, ignore this email: nothing changes unless the link is opened. "
                            "Two-factor sign-in, if you use it, still applies.\n")
            except Exception:  # nothing to tell the asker, and nothing secret to log
                pass

        auth_web.add_auth_routes(app, users, secure_cookie=os.environ.get("YORAITO_EXPENSES_COOKIE_SECURE") == "1",
                                 send_reset=send_reset if can_reset else None,
                                 address_of=(mailer.address if mailer else (lambda u: None)))
    if not guard:
        return app
    if port is None:
        raise ValueError("port is required when the loopback guard is on")
    if users is not None:
        if users.count_admins() == 0:
            raise SystemExit("Per-user sign-in is on but there is no administrator yet. Create one (the daemon must be stopped):\n"
                             "  yoraito-expenses user add NAME --role admin")
        extra = allowed_hosts(dict(os.environ))
        webauth.add_ui(app)
        guarded = auth_web.UserGuard(app, store=users, port=port, install_key=install_key,
                                     open_paths=("/api/health", "/", "/api/auth/mode", "/api/auth/login", "/api/auth/mfa",
                                                                   "/api/auth/reset/request", "/api/auth/reset/complete"), open_prefixes=("/assets/",))
        guarded.hosts |= set(extra)
        guarded.origins |= {f"{scheme}://{h}" for h in extra for scheme in ("http", "https")}
        published = public_port(port)
        if published != port:
            guarded.hosts |= loopback_hosts(published)
            guarded.origins |= loopback_origins(published)
        return guarded  # type: ignore[return-value]

    webauth.add_session_routes(app, install_key)
    webauth.add_ui(app)
    # The interface's own files are public code with no data; every /api/ call still needs the key or the cookie.
    guarded = LocalGuard(app, port=port, install_key=install_key,  # type: ignore[return-value]
                      open_paths=("/api/health", "/", "/login"), open_prefixes=("/assets/",))
    published = public_port(port)
    if published != port:
        guarded.hosts |= loopback_hosts(published)
        guarded.origins |= loopback_origins(published)
    return guarded  # type: ignore[return-value]


def desktop_app():
    """The ASGI app the desktop shell starts.

    It uses the default single-machine mode and creates the install key as a file beside the data, so
    Electron can mint a login code without a keychain prompt from a second process.
    """
    port = int(os.environ.get("YORAITO_PORT", "8787"))
    path = data_root() / "install-key"
    key = os.environ.get("YORAITO_EXPENSES_KEY")
    if not key and path.is_file():
        key = path.read_text(encoding="utf-8").strip()
    if not key:
        key = secrets.token_urlsafe(32)
        path.write_text(key + "\n", encoding="utf-8")
        try:
            path.chmod(0o600)
        except OSError:
            pass
    os.environ["YORAITO_EXPENSES_KEY"] = key
    return create_app(default_service(), port=port, scans=ScanService())


def run(host: str = "127.0.0.1", port: int = 8787) -> None:
    import uvicorn

    svc = default_service()
    scans = ScanService()
    # Receipts by email: only when a mailbox is configured. A forwarded receipt is that person's upload, scanned, never an expense.
    mailbox = None
    box = mailbox_mod.from_env(dict(os.environ), data_root() / "mailbox-oauth.json")
    if box is not None:
        def record(user: str, stored) -> None:
            if user not in {e["actor"] for e in svc.log.read(stored.sha256) if e["type"] == "receipt.uploaded"}:
                svc.log.append("receipt.uploaded", stored.sha256, user, {})
            scans.submit(stored)
        mailbox = mailbox_mod.Mailbox(box, data_root() / "mailbox-state.json", record)
        mailbox.start()
    # Only the channels that are configured (a webhook, email over SMTP); otherwise nothing is sent and no thread runs.
    # A bad setting stops startup here.
    for notifier in notify.all_from_env(dict(os.environ), data_root()):
        notifier.start(lambda: (svc.log.read(), svc.all()))
    uvicorn.run(create_app(svc, port=port, scans=scans, mailbox=mailbox, mailer=notify_email.mailer_from_env(dict(os.environ)),
                           public_url=resets_mod.public_url_from_env(dict(os.environ)),
                           accounting=accounting_mod.from_env(dict(os.environ), data_root())), host=host, port=port)
