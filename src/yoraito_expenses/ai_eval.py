"""Measure the AI model on labelled receipts before anyone trusts it, the way the OCR engines were measured.

For each receipt it runs the real OCR ensemble, then the configured model on the OCR text, and compares both with the
dataset's ground truth for the **total** (the one field CORD labels for every receipt). It reports, with exact decimals:

* how often OCR's reading was right, and how often the model's (validated and grounded) reading was;
* **rescues**: receipts where OCR was wrong or empty and the model was right, the value the feature exists to add;
* **harms**: receipts where OCR was right and the model gave a different total. The shipped behaviour never lets the model
  override OCR, so a harm costs only a spurious alternative, but the count says how noisy the second opinion is;
* the accuracy of the policy actually shipped (OCR's value, or the model's where OCR read nothing);
* how many model answers the receipt-text check discarded, and how long each call took.

Nothing is sent anywhere but the model the company configured (``YORAITO_EXPENSES_AI``), and with ``local`` that is this
computer. The dataset is a local file.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

from . import ai_assist
from .ocr.engines import get_engines
from .ocr.eval import _gt_value, iter_cord
from .ocr.pipeline import analyse, run_engines


def _dec(value) -> Decimal | None:
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError):
        return None


@dataclass
class AiReport:
    receipts: int = 0
    labelled: int = 0  # receipts with a clean ground-truth total (the denominator for everything below)
    ocr_correct: int = 0
    ocr_empty: int = 0
    model_answered: int = 0  # a total survived validation and the receipt-text check
    model_correct: int = 0
    model_discarded: int = 0  # the model gave a total that failed validation or was not on the receipt
    model_no_answer: int = 0  # the model returned null for the total
    model_failed: int = 0  # the call itself failed
    rescues: int = 0
    harms: int = 0
    shipped_correct: int = 0
    seconds: float = 0.0
    failures: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        def rate(a: int, b: int):
            return round(a / b, 4) if b else None

        called = self.labelled - self.model_failed
        return {
            "receipts": self.receipts, "labelled": self.labelled,
            "ocr_accuracy": rate(self.ocr_correct, self.labelled), "ocr_empty": self.ocr_empty,
            "model_answered": self.model_answered, "model_precision_when_answering": rate(self.model_correct, self.model_answered),
            "model_accuracy_overall": rate(self.model_correct, self.labelled),
            "model_discarded_by_checks": self.model_discarded, "model_returned_null": self.model_no_answer,
            "model_calls_failed": self.model_failed,
            "rescues": self.rescues, "harms_if_it_could_override": self.harms,
            "shipped_policy_accuracy": rate(self.shipped_correct, self.labelled),
            "seconds_per_call": round(self.seconds / called, 2) if called else None,
        }

    def render(self, model: str, local: bool) -> str:
        d = self.to_dict()
        pct = lambda v: "  n/a" if v is None else f"{v * 100:5.1f}%"  # noqa: E731
        return "\n".join([
            f"model {model} ({'on this computer' if local else 'cloud'}), {d['labelled']} labelled receipts of {d['receipts']}",
            f"  OCR ensemble total accuracy        {pct(d['ocr_accuracy'])}   (empty: {d['ocr_empty']})",
            f"  model total accuracy, overall      {pct(d['model_accuracy_overall'])}",
            f"  model precision when it answers    {pct(d['model_precision_when_answering'])}   (answered: {d['model_answered']}, "
            f"discarded by checks: {d['model_discarded_by_checks']}, null: {d['model_returned_null']}, failed: {d['model_calls_failed']})",
            f"  rescues (OCR wrong/empty, model right) {d['rescues']}",
            f"  harms if it could override OCR         {d['harms_if_it_could_override']}   (it cannot: OCR keeps the last word)",
            f"  shipped policy accuracy            {pct(d['shipped_policy_accuracy'])}   (OCR's value, else the model's)",
            f"  seconds per call                   {d['seconds_per_call']}",
        ])


def evaluate(dataset: Path, assistant: ai_assist.Assistant, limit: int | None = None, cache_dir: Path | None = None,
             progress=None) -> AiReport:
    engines = get_engines(None)
    if not engines:
        raise RuntimeError("no OCR engine is installed")
    report = AiReport()
    today = date.today()
    for image_bytes, parse in iter_cord(Path(dataset), limit):
        report.receipts += 1
        truth = _gt_value(parse, "total")
        if truth is None:
            continue
        report.labelled += 1
        results = run_engines(image_bytes, engines, "raw", cache_dir)
        _, decisions = analyse(results)
        ocr = _dec(getattr(decisions.get("total"), "value", None))
        ocr_right = ocr is not None and ocr == truth
        report.ocr_correct += ocr_right
        report.ocr_empty += ocr is None

        scan = {"engines": {n: r.to_dict() for n, r in results.items()}}
        started = time.monotonic()
        try:
            out = assistant.read_receipt(ai_assist.receipt_text(scan), [], today)
        except Exception as exc:  # noqa: BLE001 - one failed call is a data point, not a crash
            report.model_failed += 1
            report.failures.append(f"{type(exc).__name__}: {exc}"[:160])
            report.shipped_correct += ocr_right
            continue
        report.seconds += time.monotonic() - started

        model = _dec(out["fields"].get("total"))
        if model is None:
            if any(d.startswith("total") for d in out["dropped"]):
                report.model_discarded += 1
            else:
                report.model_no_answer += 1
        else:
            report.model_answered += 1
            report.model_correct += model == truth
            report.rescues += (model == truth) and not ocr_right
            report.harms += ocr_right and model != truth
        report.shipped_correct += (ocr == truth) if ocr is not None else (model is not None and model == truth)
        if progress:
            progress(report)
    return report
