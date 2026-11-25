"""Command line for yoraito-expenses."""

from __future__ import annotations

import argparse
import json

from . import __version__
from .events import EventLog
from .paths import events_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="yoraito-expenses", description="Local-first expense management")
    parser.add_argument("--version", action="version", version=f"yoraito-expenses {__version__}")
    sub = parser.add_subparsers(dest="command")

    serve = sub.add_parser("serve", help="Run the local daemon")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8787)

    sub.add_parser("verify", help="Check the audit trail's hash chain")

    opn = sub.add_parser("open", help="Open the web interface in your browser, already signed in")
    opn.add_argument("--port", type=int, default=8787)
    opn.add_argument("--no-browser", action="store_true", help="print the one-time sign-in URL instead")

    scan = sub.add_parser("ocr", help="Read a receipt with the local OCR ensemble (suggestions only)")
    scan.add_argument("file")
    scan.add_argument("--engines", help="comma-separated, default: every installed offline engine")
    scan.add_argument("--variant", default="raw", choices=["raw", "clean"])

    ev = sub.add_parser("ocr-eval", help="Benchmark OCR engines on a CORD-v2 parquet file")
    ev.add_argument("dataset")
    ev.add_argument("--engines")
    ev.add_argument("--limit", type=int, default=50)
    ev.add_argument("--variant", default="raw", choices=["raw", "clean"])
    ev.add_argument("--cache", default=None, help="folder for cached engine output")
    ev.add_argument("--report", default=None, help="write the JSON report here")

    usr = sub.add_parser("user", help="Create and manage accounts for per-user sign-in (stop the daemon first)")
    usr.add_argument("--port", type=int, default=8787, help="the daemon's port, only to check it is stopped")
    users_sub = usr.add_subparsers(dest="user_command")
    add = users_sub.add_parser("add", help="Create an account (the password is asked for, hidden)")
    add.add_argument("name")
    add.add_argument("--role", action="append", choices=["manager", "finance", "cfo", "admin"], help="repeat for several; employee is implied")
    add.add_argument("--display-name", default="")
    add.add_argument("--password-stdin", action="store_true", help="read the password from standard input (for scripts)")
    add.add_argument("--must-change", action="store_true", help="make them choose a new password at first sign-in")
    users_sub.add_parser("list", help="List accounts")
    passwd = users_sub.add_parser("passwd", help="Set a new password for an account (ends its sessions, clears a lock)")
    passwd.add_argument("name")
    passwd.add_argument("--password-stdin", action="store_true")
    passwd.add_argument("--must-change", action="store_true")
    roles = users_sub.add_parser("roles", help="Replace an account's roles")
    roles.add_argument("name")
    roles.add_argument("roles", nargs="*", help="manager, finance, cfo, admin (employee is implied)")
    mgr = users_sub.add_parser("manager", help="Say who an account reports to (a manager sees and approves their team's expenses)")
    mgr.add_argument("name")
    mgr.add_argument("manager", nargs="?", default=None, help="the manager's account name; leave out to clear it")
    for name, text in (("disable", "Disable an account and end its sessions"), ("enable", "Enable an account again"),
                       ("unlock", "Clear an account's failed-attempt lock"),
                       ("mfa-reset", "Clear an account's two-factor sign-in (lost phone and recovery codes) and end its sessions")):
        users_sub.add_parser(name, help=text).add_argument("name")

    ai = sub.add_parser("ai-eval", help="Measure the configured AI model on a CORD-v2 parquet file (needs YORAITO_EXPENSES_AI)")
    ai.add_argument("dataset")
    ai.add_argument("--limit", type=int, default=20)
    ai.add_argument("--cache", default=None, help="folder of cached OCR output, to skip re-running OCR")
    ai.add_argument("--report", default=None, help="write the JSON report here")

    mb = sub.add_parser("mailbox-authorize", help="Let the daemon read a Gmail or Microsoft 365 receipts mailbox (one-off browser sign-in)")
    mb.add_argument("--no-browser", action="store_true", help="print the address instead of opening it")

    ac = sub.add_parser("accounting-authorize", help="Let Expenses READ your accounting system (one-off browser sign-in; Xero so far)")
    ac.add_argument("provider", choices=["xero"])
    ac.add_argument("--no-browser", action="store_true", help="print the address instead of opening it")

    args = parser.parse_args(argv)
    if args.command == "accounting-authorize":
        import os

        import httpx
        from yoraito_core.connectors.xero.auth import XeroAuth
        from yoraito_core.secretstore import KeyringSecretStore

        from . import accounting_authorize as aa

        env = dict(os.environ)
        try:
            client_id = (env.get("YORAITO_XERO_CLIENT_ID") or "").strip()
            if not client_id:
                raise aa.AuthorizeError("Set YORAITO_XERO_CLIENT_ID (the id of your Xero app) first.")
            result = aa.authorize(env, auth=XeroAuth(client_id, KeyringSecretStore(), httpx.Client(timeout=30.0)),
                                  open_browser=not args.no_browser)
        except aa.AuthorizeError as exc:
            print(f"Not authorised: {exc}")
            return 1
        print(aa.settings_text(result))
        return 0
    if args.command == "mailbox-authorize":
        import os

        from . import mailbox, mailbox_oauth
        from .paths import data_root

        try:
            cfg = mailbox.from_env(dict(os.environ), data_root() / "mailbox-oauth.json")
            if cfg is None or cfg.oauth is None:
                print("Set YORAITO_EXPENSES_IMAP_AUTH=google (or microsoft), ..._IMAP_USER, ..._IMAP_OAUTH_CLIENT_ID and ..._IMAP_SENDERS first.")
                return 2
            mailbox_oauth.authorize(cfg.oauth, login_hint=cfg.user, open_browser=not args.no_browser)
        except mailbox_oauth.OAuthError as exc:
            print(f"Not authorised: {exc}")
            return 1
        return 0
    if args.command == "user":
        from .user_cli import run as run_user

        return run_user(args)
    if args.command == "serve":
        from .daemon import run

        run(args.host, args.port)
        return 0
    if args.command == "open":
        import os

        from yoraito_core import installkey
        from yoraito_core.secretstore import KeyringSecretStore

        from .webauth import open_in_browser

        key = os.environ.get("YORAITO_EXPENSES_KEY") or installkey.load_or_create(KeyringSecretStore(), "expenses")
        try:
            url = open_in_browser(args.port, key, no_browser=args.no_browser)
        except RuntimeError as exc:
            print(f"error: {exc}")
            return 1
        print(url if args.no_browser else "Opened your browser. The sign-in link works once and expires in a minute.")
        return 0
    if args.command == "verify":
        log = EventLog(events_path())
        ok, line = log.verify()
        print(json.dumps({"intact": ok, "first_break_line": line, "events": len(log.read())}))
        return 0 if ok else 1
    if args.command == "ocr":
        from .ocr import scan as run_scan

        names = args.engines.split(",") if args.engines else None
        print(json.dumps(run_scan(args.file, names, args.variant), indent=2))
        return 0
    if args.command == "ocr-eval":
        from pathlib import Path

        from .ocr.eval import evaluate

        names = args.engines.split(",") if args.engines else None
        report = evaluate(Path(args.dataset), names, args.limit, args.variant, Path(args.cache) if args.cache else None,
                          progress=lambda n: print(".", end="", flush=True))
        print()
        print(report.render())
        if args.report:
            Path(args.report).parent.mkdir(parents=True, exist_ok=True)
            Path(args.report).write_text(json.dumps(report.to_dict(), indent=2), encoding="utf-8")
        return 0
    if args.command == "ai-eval":
        import os
        from pathlib import Path

        from . import ai_assist
        from .ai_eval import evaluate as evaluate_ai

        try:
            settings = ai_assist.settings_from_env(dict(os.environ))
        except ai_assist.AiConfigError as exc:
            print(f"error: {exc}")
            return 1
        if settings is None:
            print("error: AI help is off. Set YORAITO_EXPENSES_AI=local (or cloud) and YORAITO_EXPENSES_LLM_MODEL first.")
            return 1
        assistant = ai_assist.Assistant(ai_assist.build_llm(settings, dict(os.environ)), settings)
        report = evaluate_ai(Path(args.dataset), assistant, args.limit, Path(args.cache) if args.cache else None,
                          progress=lambda n: print(".", end="", flush=True))
        print()
        print(report.render())
        if args.report:
            Path(args.report).parent.mkdir(parents=True, exist_ok=True)
            Path(args.report).write_text(json.dumps(report.to_dict(), indent=2), encoding="utf-8")
        return 0
    parser.print_help()
    return 0
