"""Receipt capture: run OCR in the background and record how a person corrected it.

OCR takes seconds (RapidOCR is about 7 s a receipt on a laptop CPU), so an upload must not wait for it: the
receipt is stored, a scan job starts, and the caller polls. Results are cached on disk by receipt hash.

The scan result is only ever a *suggestion* (docs/decisions.md D6). When an expense is created from a receipt, the
daemon looks the scan up itself (a client cannot supply its own "OCR result") and records, field by field, what
OCR suggested, what the person confirmed, and whether they changed it. That record is the evidence that a human
checked every number.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from concurrent.futures import Executor, ThreadPoolExecutor
from decimal import Decimal, InvalidOperation
from pathlib import Path

from . import receipts
from .paths import scans_dir

PROCESSING, DONE, FAILED = "processing", "done", "failed"

# expense field -> OCR suggestion field
REVIEWED_FIELDS = {"amount": "total", "date": "date", "vendor": "vendor", "currency": "currency"}


def _default_scan(path: Path) -> dict:
    from .ocr import scan  # imported lazily: the OCR extra is optional

    return scan(path)


class ScanService:
    def __init__(self, root: Path | None = None, scan_fn: Callable[[Path], dict] | None = None,
                 executor: Executor | None = None) -> None:
        self.root = root
        self.scan_fn = scan_fn or _default_scan
        # One worker: OCR engines are heavy and not meant to run side by side on one machine.
        self.executor = executor or ThreadPoolExecutor(max_workers=1, thread_name_prefix="ocr")
        self._jobs: dict[str, str] = {}
        self._lock = threading.Lock()

    def _file(self, sha256: str) -> Path:
        return (self.root or scans_dir()) / f"{sha256}.json"

    def submit(self, stored: receipts.StoredReceipt) -> str:
        """Start scanning ``stored`` unless it is already done or running. Returns the current status."""
        with self._lock:
            if self._file(stored.sha256).exists():
                return self.status(stored.sha256)["status"]
            if self._jobs.get(stored.sha256) == PROCESSING:
                return PROCESSING
            self._jobs[stored.sha256] = PROCESSING
        self.executor.submit(self._run, stored)
        return self.status(stored.sha256)["status"]

    def _run(self, stored: receipts.StoredReceipt) -> None:
        try:
            if stored.extension == "pdf":
                raise RuntimeError("PDF receipts are stored but cannot be read automatically yet; "
                                   "enter the details by hand")
            result = self.scan_fn(stored.path)
            if result.get("error"):
                raise RuntimeError(result["error"])
            payload = {"status": DONE, "result": result}
        except Exception as exc:  # noqa: BLE001 - a failed scan is a state to report, never a crash
            payload = {"status": FAILED, "error": f"{type(exc).__name__}: {exc}"[:300]}
        self._file(stored.sha256).write_text(json.dumps(payload), encoding="utf-8")
        with self._lock:
            self._jobs[stored.sha256] = payload["status"]

    def status(self, sha256: str) -> dict:
        """``{"status": processing|done|failed|unknown, ...}``; ``result`` is the OCR suggestion when done."""
        file = self._file(sha256)
        if file.exists():
            return json.loads(file.read_text(encoding="utf-8"))
        return {"status": PROCESSING if self._jobs.get(sha256) == PROCESSING else "unknown"}

    def result(self, sha256: str) -> dict | None:
        state = self.status(sha256)
        return state.get("result") if state["status"] == DONE else None


def _same(field: str, suggested, confirmed) -> bool:
    if suggested is None or confirmed is None:
        return suggested is None and confirmed is None
    if field == "amount":
        try:
            return Decimal(str(suggested)) == Decimal(str(confirmed))
        except InvalidOperation:
            return False
    return str(suggested).strip().casefold() == str(confirmed).strip().casefold()


def review(scan: dict | None, confirmed: dict) -> dict:
    """What OCR suggested vs what the person confirmed, per field.

    ``confirmed`` uses the expense's field names (amount, date, vendor, currency). Each entry says whether the
    person changed the suggestion, and how confident OCR was, so reviewers can see where a human overrode it.
    """
    suggestion = (scan or {}).get("suggestion", {})
    out = {}
    for field, ocr_field in REVIEWED_FIELDS.items():
        decision = suggestion.get(ocr_field) or {}
        suggested, value = decision.get("value"), confirmed.get(field)
        out[field] = {"suggested": suggested, "confirmed": None if value is None else str(value),
                      "confidence": decision.get("confidence"), "changed": not _same(field, suggested, value)}
    return out
