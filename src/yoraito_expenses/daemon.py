"""FastAPI daemon for yoraito-expenses, guarded like every Yoraito local API.

Who is acting comes from the ``X-Yoraito-User`` and ``X-Yoraito-Roles`` headers.
That is enough while the daemon is single-machine and every call already needs
the per-install key; real per-user sign-in is a later, separate decision.
"""

from __future__ import annotations

import os
import tempfile
from datetime import date
from decimal import Decimal, InvalidOperation

from fastapi import Body, FastAPI, File, Header, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from starlette.background import BackgroundTask
from yoraito_core.aiboundary import PolicyError as AiPolicyError
from yoraito_core.llm import LLMError
from yoraito_core import installkey
from yoraito_core.localapi import LocalGuard, loopback_hosts, loopback_origins
from yoraito_core.mcp.values import jsonable
from yoraito_core.secretstore import KeyringSecretStore
from yoraito_core.storage import SnapshotStore

from . import __version__, activity, ai_assist, evidence, export, notify, receipts, report_pdf, reports, snapshots, webauth
from .capture import ScanService, review
from .duplicates import find_duplicates
from .events import EventLog
from .paths import data_root, events_path, snapshot_root
from .policy import Policy, PolicyError, ROLES
from .service import Actor, ExpenseService, NotFound
from .states import TransitionError

APP_NAME = "expenses"
TENANT = os.environ.get("YORAITO_EXPENSES_TENANT", "default")


def _actor(user: str | None, roles: str | None) -> Actor:
    if not user:
        raise HTTPException(401, "X-Yoraito-User header is required")
    names = {r.strip() for r in (roles or "employee").split(",") if r.strip()}
    unknown = names - set(ROLES)
    if unknown:
        raise HTTPException(400, f"unknown role(s): {', '.join(sorted(unknown))}")
    return Actor(user, frozenset(names))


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


def _assistant_from_env() -> ai_assist.Assistant | None:
    """The AI assistant if the company turned it on (YORAITO_EXPENSES_AI), else None. A bad setting stops startup."""
    try:
        settings = ai_assist.settings_from_env(dict(os.environ))
    except ai_assist.AiConfigError as exc:
        raise SystemExit(str(exc)) from None
    return ai_assist.Assistant(ai_assist.build_llm(settings, dict(os.environ)), settings) if settings else None


def public_port(listening: int, env: dict[str, str] | None = None) -> int:
    """The port the browser uses to reach the daemon: its own, unless it is published on another one.

    The loopback guard accepts only ``127.0.0.1:<port>`` (and ``localhost``, ``[::1]``) as the Host, which is what stops a
    web page on another site from reaching the daemon through DNS rebinding. In a container the port the daemon listens
    on (8787) can differ from the one published on the host (say 8800, after a clash), and the browser's Host then names
    the published one. ``YORAITO_EXPENSES_PUBLIC_PORT`` says which. The daemon then accepts **both** loopback ports: the
    published one for the browser, and its own for tools inside the container (the healthcheck, and ``docker exec ...
    yoraito-expenses open``), which reach it on the port it listens on. Neither adds a name: only the loopback names are
    ever allowed, so a page on another site is refused either way. A value that is not a port stops startup instead of
    being ignored.
    """
    raw = ((env if env is not None else os.environ).get("YORAITO_EXPENSES_PUBLIC_PORT") or "").strip()
    if not raw:
        return listening
    if not raw.isdigit() or not 1 <= int(raw) <= 65535:
        raise SystemExit(f"YORAITO_EXPENSES_PUBLIC_PORT must be a port number from 1 to 65535, not {raw!r}")
    return int(raw)


def _assistant_from_env() -> ai_assist.Assistant | None:
    """The AI assistant if the company turned it on (YORAITO_EXPENSES_AI), else None. A bad setting stops startup."""
    try:
        settings = ai_assist.settings_from_env(dict(os.environ))
    except ai_assist.AiConfigError as exc:
        raise SystemExit(str(exc)) from None
    return ai_assist.Assistant(ai_assist.build_llm(settings, dict(os.environ)), settings) if settings else None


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
               scans: ScanService | None = None, assistant: ai_assist.Assistant | None = None) -> FastAPI:
    svc = service or default_service()
    scans = scans or ScanService()
    app = FastAPI(title="yoraito-expenses", version=__version__)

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
                # null when the company has not turned AI on; otherwise only what is safe to show (never a key or URL)
                "ai": assistant.describe() if assistant else None}

    @app.get("/api/summary")
    def summary():
        """The headline numbers for the expense list: totals awaiting approval and unpaid, flags, the current budget."""
        out = reports.overview(list(svc.all().values()), svc.budget_positions(), date.today())
        out["base_currency"] = out["base_currency"] or svc.base_currency
        return jsonable(out)

    @app.get("/api/expenses")
    def list_expenses(status: str | None = None):
        rows = [e for e in svc.all().values() if status in (None, e["status"])]
        return jsonable(sorted(rows, key=lambda e: e["created_at"]))

    @app.get("/api/expenses/{expense_id}")
    def get_expense(expense_id: str):
        return jsonable(svc.get(expense_id))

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
                             fx_rate=body.get("fx_rate"), splits=body.get("splits"),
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
                       statuses: str | None = None):
        """Exact totals in the base currency. Default: approved, scheduled and paid expenses only."""
        wanted = tuple(s.strip() for s in statuses.split(",") if s.strip()) if statuses else reports.DEFAULT_STATUSES
        return jsonable(reports.summarize(
            svc.with_gl_account(list(svc.all().values())), group_by, statuses=wanted,
            start=date.fromisoformat(start) if start else None, end=date.fromisoformat(end) if end else None))

    @app.get("/api/exports/expenses.csv")
    def export_expenses(status: str | None = None, start: str | None = None, end: str | None = None):
        """Every expense (or those in the given comma-separated statuses and date range) as a spreadsheet-safe CSV."""
        try:
            lo = date.fromisoformat(start) if start else None
            hi = date.fromisoformat(end) if end else None
        except ValueError:
            raise HTTPException(422, "start and end must be dates like 2026-11-30") from None
        wanted = tuple(s.strip() for s in status.split(",") if s.strip()) if status else None
        names = {c["category_id"]: c.get("name") or c["category_id"] for c in svc.categories().values()}
        # a byte-order mark so Excel opens the file as UTF-8 and keeps accents in vendor names
        body = "\ufeff" + export.expenses_csv(svc.with_gl_account(list(svc.all().values())), names, statuses=wanted, start=lo, end=hi)
        return Response(body.encode("utf-8"), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="expenses.csv"'})

    @app.get("/api/exports/expenses.xlsx")
    def export_expenses_xlsx(status: str | None = None, start: str | None = None, end: str | None = None):
        """The expenses as an Excel workbook (an Expenses sheet and totals by category and GL account)."""
        try:
            lo = date.fromisoformat(start) if start else None
            hi = date.fromisoformat(end) if end else None
        except ValueError:
            raise HTTPException(422, "start and end must be dates like 2026-11-30") from None
        wanted = tuple(s.strip() for s in status.split(",") if s.strip()) if status else None
        names = {c["category_id"]: c.get("name") or c["category_id"] for c in svc.categories().values()}
        try:
            body = export.expenses_xlsx(svc.with_gl_account(list(svc.all().values())), names, statuses=wanted, start=lo, end=hi)
        except ImportError as exc:
            raise HTTPException(501, str(exc)) from None
        return Response(body, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": 'attachment; filename="expenses.xlsx"'})

    @app.get("/api/exports/report.pdf")
    def export_report_pdf(status: str | None = None, start: str | None = None, end: str | None = None,
                          with_receipts: bool = Query(True, alias="receipts"),
                          x_yoraito_user: str | None = Header(None), x_yoraito_roles: str | None = Header(None)):
        """A printable report: the expenses, totals by category and GL account, and (by default) the receipt images.

        Receipts are everyone's, so including them is finance or admin only; without them (``receipts=0``) the report holds
        what the CSV export already shows, and any identified person may have it.
        """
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
            raise HTTPException(422, f"{shown} receipts is more than one report holds ({report_pdf.MAX_RECEIPTS}); narrow the "
                                     "dates or status, or leave the receipts out (receipts=0)")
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
        rows = export.select(svc.with_gl_account(list(svc.all().values())), statuses=wanted, start=lo, end=hi)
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
    def list_delegations():
        """Every delegation of approval authority, newest first, with its status today."""
        return jsonable(svc.delegation_list())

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

    @app.get("/api/activity")
    def my_activity(x_yoraito_user: str | None = Header(None), x_yoraito_roles: str | None = Header(None)):
        """What happened that concerns the caller, newest first. Derived from the event log; nothing is stored."""
        actor = _actor(x_yoraito_user, x_yoraito_roles)
        items = activity.feed(svc.log.read(), svc.all(), actor.user_id)
        return {"items": jsonable(items), "latest_seq": items[0]["seq"] if items else 0}

    @app.get("/api/proposals")
    def list_proposals(status: str | None = None):
        return jsonable(svc.proposals(status))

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

    @app.get("/api/categories/suggest")
    def suggest_category(vendor: str):
        return {"vendor": vendor, "suggestion": svc.suggest_category(vendor)}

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
    def list_budgets():
        return jsonable(svc.budget_positions())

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
        _actor(x_yoraito_user, x_yoraito_roles)
        data = await file.read(receipts.MAX_BYTES + 1)  # never buffer more than the cap
        stored = receipts.store(data)
        status = scans.submit(stored)
        duplicates = [m.to_dict() for m in find_duplicates({"receipt_sha256": stored.sha256}, list(svc.all().values()))]
        return {"sha256": stored.sha256, "media_type": stored.media_type, "already_stored": stored.already_stored,
                "scan_status": status, "duplicates": duplicates}

    @app.get("/api/receipts/{sha256}/scan")
    def receipt_scan(sha256: str):
        if receipts.find(sha256) is None:
            raise NotFound(f"no receipt {sha256[:12]}")
        state = scans.status(sha256)
        if state["status"] == "done":  # the vendor OCR read also gets a category suggestion
            vendor = state["result"].get("suggestion", {}).get("vendor", {}).get("value")
            state = {**state, "category_suggestion": svc.suggest_category(vendor)}
        return state

    @app.post("/api/receipts/{sha256}/assist")
    def assist_receipt(sha256: str, x_yoraito_user: str | None = Header(None), x_yoraito_roles: str | None = Header(None)):
        """Ask the configured AI model to read this receipt's OCR text. A suggestion only; see ai_assist.py."""
        actor = _actor(x_yoraito_user, x_yoraito_roles)
        if assistant is None:
            raise HTTPException(501, "AI help is not turned on. Set YORAITO_EXPENSES_AI to local or cloud (see the README).")
        if receipts.find(sha256) is None:
            raise HTTPException(404, "no such receipt")
        scan = scans.result(sha256)
        if scan is None:
            raise HTTPException(409, "the receipt has not finished being read yet")
        try:
            result = assistant.read_receipt(ai_assist.receipt_text(scan), list(svc.categories().values()))
        except AiPolicyError as exc:  # the boundary refused: a spend or token ceiling
            raise HTTPException(409, str(exc)) from None
        except LLMError as exc:
            raise HTTPException(502, f"the AI model could not be reached or answered badly: {exc}") from None
        desc = assistant.describe()
        # Audit: who used which model, whether it was local, how much text, which fields came back. Never the text or reply.
        svc.log.append("ai.assist", sha256, actor.user_id, {"provider": desc["provider"], "model": desc["model"],
                                                            "local": desc["local"], "chars": result["chars"],
                                                            "fields": sorted(result["fields"]), "dropped": len(result["dropped"])})
        return {**ai_assist.as_suggestions(result, desc, scan), "dropped": result["dropped"], "ai": desc}

    @app.get("/api/receipts/{sha256}/file")
    def receipt_file(sha256: str):
        found = receipts.find(sha256)
        if found is None:
            raise NotFound(f"no receipt {sha256[:12]}")
        return FileResponse(found.path, media_type=found.media_type)

    @app.get("/api/receipts/{sha256}/preview")
    def receipt_preview(sha256: str):
        """A picture of the receipt a browser can show: the image itself, or page 1 of a PDF as a PNG."""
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
    def list_batches():
        """Reimbursement batches, newest first, with each person's payout and the batch's status."""
        return jsonable(svc.batches())

    @app.get("/api/batches/{batch_id}")
    def get_batch(batch_id: str):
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
    def sync():
        store = SnapshotStore(snapshot_root())
        return {ds: {"snapshot_id": sid, "created": created}
                for ds, (sid, created) in snapshots.sync(store, TENANT, svc.log.read()).items()}

    if not guard:
        return app
    if port is None:
        raise ValueError("port is required when the loopback guard is on")
    key = os.environ.get("YORAITO_EXPENSES_KEY")  # containers have no OS keychain

    def install_key() -> str:
        return key or installkey.load_or_create(KeyringSecretStore(), APP_NAME)

    webauth.add_session_routes(app, install_key)
    webauth.add_ui(app)
    # The interface's own files are public code with no data; every /api/ call still needs the key or the cookie.
    guarded = LocalGuard(app, port=port, install_key=install_key,
                         open_paths=("/api/health", "/", "/login"), open_prefixes=("/assets/",))
    published = public_port(port)
    if published != port:  # reached on another host port: accept that loopback name too, alongside the listening one
        guarded.hosts |= loopback_hosts(published)
        guarded.origins |= loopback_origins(published)
    return guarded  # type: ignore[return-value]


def run(host: str = "127.0.0.1", port: int = 8787) -> None:
    import uvicorn

    svc = default_service()
    # Only when a webhook is configured; otherwise nothing is sent and no thread runs. A bad setting stops startup here.
    notifier = notify.from_env(dict(os.environ), data_root() / "notify-state.json")
    if notifier is not None:
        notifier.start(lambda: (svc.log.read(), svc.all()))
    uvicorn.run(create_app(svc, port=port, assistant=_assistant_from_env()), host=host, port=port)
