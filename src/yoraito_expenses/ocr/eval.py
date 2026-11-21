"""Benchmark OCR engines and the ensemble on a labelled receipt set (CORD-v2 Parquet).

Reports, per amount field and per engine and for the ensemble:

* **accuracy**: exact match against the ground truth;
* for the ensemble also **coverage@high** (how many readings it marked high confidence) and
  **precision@high** (how many of those were right). The second number is the one that decides whether the
  review step can ever be shortened: it must be near 100%, or "high" is just a colour.

Ground truth is parsed with the same separator rules as the extractor (CORD writes ``365.000``, ``365,000``
and ``365,000.00`` for the same rupiah amount) and compared as exact decimals.
Nothing is downloaded or sent anywhere by this module; the dataset is a local file.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

import pyarrow.parquet as pq

from .amounts import parse_number
from .engines import get_engines
from .pipeline import analyse, run_engines

FIELDS = ("total", "subtotal", "tax")
_GT_PATHS = {"total": ("total", "total_price"), "subtotal": ("sub_total", "subtotal_price"),
             "tax": ("sub_total", "tax_price")}


def _gt_value(parse: dict, name: str) -> Decimal | None:
    group, key = _GT_PATHS[name]
    node = parse.get(group)
    if not isinstance(node, dict):  # a list means several totals: not a clean label, skip it
        return None
    raw = node.get(key)
    token = re.sub(r"[^\d.,]", "", str(raw)) if raw is not None else ""
    return parse_number(token) if token else None


def _as_int(value) -> Decimal | None:
    """Kept for callers that compare values: a Decimal, or ``None`` if it is not a number."""
    try:
        return Decimal(str(value))
    except Exception:  # noqa: BLE001
        return None


def iter_cord(path: Path, limit: int | None = None):
    """Yield ``(image_bytes, ground_truth_dict)`` from a CORD-v2 parquet file."""
    seen = 0
    for batch in pq.ParquetFile(path).iter_batches(batch_size=8, columns=["image", "ground_truth"]):
        for row in batch.to_pylist():
            yield row["image"]["bytes"], json.loads(row["ground_truth"]).get("gt_parse", {})
            seen += 1
            if limit and seen >= limit:
                return


@dataclass
class Tally:
    n: int = 0
    correct: int = 0
    high_n: int = 0
    high_correct: int = 0
    seconds: float = 0.0
    errors: int = 0

    def add(self, ok: bool, high: bool | None = None) -> None:
        self.n += 1
        self.correct += ok
        if high:
            self.high_n += 1
            self.high_correct += ok


@dataclass
class Report:
    receipts: int = 0
    engines: dict[str, dict[str, Tally]] = field(default_factory=dict)
    ensemble: dict[str, Tally] = field(default_factory=dict)
    engine_seconds: dict[str, float] = field(default_factory=dict)

    def to_dict(self) -> dict:
        def t(x: Tally) -> dict:
            return {"n": x.n, "accuracy": round(x.correct / x.n, 4) if x.n else None,
                    "high_coverage": round(x.high_n / x.n, 4) if x.n and x.high_n is not None else None,
                    "high_precision": round(x.high_correct / x.high_n, 4) if x.high_n else None}
        return {"receipts": self.receipts,
                "engines": {e: {f: t(v) for f, v in fs.items()} for e, fs in self.engines.items()},
                "ensemble": {f: t(v) for f, v in self.ensemble.items()},
                "avg_seconds_per_receipt": {e: round(s / max(1, self.receipts), 2)
                                            for e, s in self.engine_seconds.items()}}

    def render(self) -> str:
        d = self.to_dict()
        pct = lambda v: "  n/a" if v is None else f"{v * 100:5.1f}%"  # noqa: E731
        rows = [f"{d['receipts']} receipts", f"{'':<24}" + "".join(f"{f:>10}" for f in FIELDS)]
        for e, fs in d["engines"].items():
            rows.append(f"{e:<24}" + "".join(f"{pct(fs[f]['accuracy']):>10}" for f in FIELDS))
        rows.append(f"{'ensemble':<24}" + "".join(f"{pct(d['ensemble'][f]['accuracy']):>10}" for f in FIELDS))
        rows.append(f"{'  coverage @ high':<24}" + "".join(f"{pct(d['ensemble'][f]['high_coverage']):>10}" for f in FIELDS))
        rows.append(f"{'  precision @ high':<24}" + "".join(f"{pct(d['ensemble'][f]['high_precision']):>10}" for f in FIELDS))
        rows.append("seconds/receipt: " + ", ".join(f"{e} {s}" for e, s in d["avg_seconds_per_receipt"].items()))
        return "\n".join(rows)


def evaluate(dataset: Path, engine_names: list[str] | None = None, limit: int | None = None, variant: str = "raw",
             cache_dir: Path | None = None, progress=None, engines: list | None = None) -> Report:
    engines = engines or get_engines(engine_names)
    if not engines:
        raise RuntimeError("no OCR engine is installed")
    report = Report(engines={e.name: {f: Tally() for f in FIELDS} for e in engines},
                    ensemble={f: Tally() for f in FIELDS}, engine_seconds={e.name: 0.0 for e in engines})
    for image_bytes, parse in iter_cord(Path(dataset), limit):
        report.receipts += 1
        results = run_engines(image_bytes, engines, variant, cache_dir)
        extractions, decisions = analyse(results)
        for name, res in results.items():
            report.engine_seconds[name] += res.seconds
        for f in FIELDS:
            truth = _gt_value(parse, f)
            if truth is None:
                continue
            for name, ex in extractions.items():
                top = ex.top(f)
                report.engines[name][f].add(top is not None and _as_int(top.value) == truth)
            decision = decisions.get(f)
            got = _as_int(decision.value) if decision and decision.value is not None else None
            report.ensemble[f].add(got == truth, decision is not None and decision.confidence == "high")
        if progress:
            progress(report.receipts)
    return report
