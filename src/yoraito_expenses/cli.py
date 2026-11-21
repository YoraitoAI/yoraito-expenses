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

    args = parser.parse_args(argv)
    if args.command == "serve":
        from .daemon import run

        run(args.host, args.port)
        return 0
    if args.command == "verify":
        log = EventLog(events_path())
        ok, line = log.verify()
        print(json.dumps({"intact": ok, "first_break_line": line, "events": len(log.read())}))
        return 0 if ok else 1
    parser.print_help()
    return 0
