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
    parser.print_help()
    return 0
