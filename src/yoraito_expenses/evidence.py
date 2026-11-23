"""The evidence pack: one ZIP an auditor can check without access to this install.

It holds, for the expenses chosen:

* ``expenses.csv``: the same spreadsheet as the CSV export;
* ``receipts/<sha256>.<ext>``: each receipt file, written only after its bytes are re-hashed and found to match the name
  (a receipt that is missing or was altered is listed in the manifest, never silently included or skipped);
* ``history.jsonl``: every event about those expenses, line for line as it is stored in the append-only log (who
  created, edited, approved, rejected, scheduled and paid each one, and when), and the batches they were paid in;
* ``manifest.json``: when and what was exported, whether the whole log's hash chain was intact at that moment, and the
  SHA-256 of every other file, so any change after the export is detectable.

Nothing here is a signature: the manifest proves the pack is consistent with itself and with the log at export time,
not who made it. The README in the pack says so.
"""

from __future__ import annotations

import hashlib
import json
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import IO

from . import receipts
from .export import expenses_csv

README = """Expense evidence pack

expenses.csv     the expenses in this pack
receipts/        the receipt file behind each expense, named by its SHA-256
history.jsonl    every recorded event about these expenses, as stored (one JSON object per line)
manifest.json    when this was exported, the state of the event log, and the SHA-256 of each file here

To check a file: compute its SHA-256 and compare it with manifest.json. A receipt's file name is also its SHA-256.
The manifest shows the log's hash chain was intact when the pack was made. It is not a signature and does not say who
made the pack.
"""


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _line(event: dict) -> str:
    return json.dumps(event, sort_keys=True, default=str)


def build(dest: IO[bytes], expenses: list[dict], events: list[dict], *, log_intact: bool, first_break_line: int | None,
          category_names: dict[str, str] | None = None, receipts_root: Path | None = None,
          filters: dict | None = None, now: datetime | None = None) -> dict:
    """Write the pack to ``dest`` and return the manifest (also stored inside as ``manifest.json``)."""
    now = now or datetime.now(timezone.utc)
    stamp = (now.year, now.month, now.day, now.hour, now.minute, now.second)
    ids = {e["id"] for e in expenses}
    files: dict[str, dict] = {}
    included: list[str] = []
    missing: list[str] = []
    altered: list[str] = []

    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as zf:
        def put(name: str, data: bytes) -> None:
            zf.writestr(zipfile.ZipInfo(name, stamp), data, zipfile.ZIP_DEFLATED)
            files[name] = {"sha256": _sha(data), "bytes": len(data)}

        put("expenses.csv", expenses_csv(expenses, category_names).encode("utf-8"))

        for sha in sorted({e["receipt_sha256"] for e in expenses if e.get("receipt_sha256")}):
            found = receipts.find(sha, receipts_root)
            if found is None:
                missing.append(sha)
            else:
                data = found.path.read_bytes()
                if _sha(data) != sha:
                    altered.append(sha)
                else:
                    put(f"receipts/{sha}.{found.extension}", data)
                    included.append(sha)

        history = [ev for ev in events if ev["expense_id"] in ids
                   or (ev["type"] == "batch.created" and ids & set(ev["payload"].get("expense_ids", [])))]
        put("history.jsonl", "".join(_line(ev) + "\n" for ev in history).encode("utf-8"))
        put("README.txt", README.encode("utf-8"))

        manifest = {
            "generated_at": now.isoformat(), "filters": filters or {}, "expenses": len(expenses), "events": len(history),
            "receipts": {"included": len(included), "missing": missing, "altered": altered},
            "log": {"intact": log_intact, "first_break_line": first_break_line, "events_in_log": len(events)},
            "files": files,
        }
        zf.writestr(zipfile.ZipInfo("manifest.json", stamp), json.dumps(manifest, indent=2, sort_keys=True),
                    zipfile.ZIP_DEFLATED)
    return manifest

