"""Run the OCR ensemble on one receipt and return everything as plain data.

The result is what gets stored in an expense's ``ocr_result``: every engine's raw lines, what each extracted,
and the reconciled suggestion with its confidence and checks, so the evidence pack can show how a number was read.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date
from pathlib import Path

from .engines import Engine, get_engines
from .fields import Extraction, extract, is_american
from .preprocess import UnreadablePdf, is_pdf, load, prepare, render_pdf
from .reconcile import Decision, reconcile
from .types import EngineResult


def _cand(c) -> dict:
    return {"value": str(c.value), "score": c.score, "line": c.line_no, "raw": c.raw, "ambiguous": c.ambiguous}


def run_engines(source: bytes | str | Path, engines: list[Engine], variant: str = "raw",
                cache_dir: Path | None = None) -> dict[str, EngineResult]:
    """Run each engine on the same prepared image. With ``cache_dir``, results are cached by image hash,
    engine and variant, so reruns (and evaluation sweeps) do not redo slow OCR."""
    raw = source if isinstance(source, bytes) else Path(source).read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    image = None
    results: dict[str, EngineResult] = {}
    for engine in engines:
        cache = cache_dir / f"{digest[:24]}_{getattr(engine, 'cache_id', engine.name)}_{variant}.json" if cache_dir else None
        if cache and cache.exists():
            results[engine.name] = EngineResult.from_dict(json.loads(cache.read_text(encoding="utf-8")))
            continue
        if image is None:
            image = prepare(load(raw), variant)
        result = engine.run(image)
        if cache and not result.error:
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps(result.to_dict()), encoding="utf-8")
        results[engine.name] = result
    return results


def prepared_info(source: bytes | str | Path, variant: str = "raw") -> tuple[int, int, int]:
    """``(width, height, pages)``: the size of the image the engines read (after orientation and resizing), and how many
    pages the document has (1 for an image). Reads a PDF once, so the size and the page count come from one render."""
    raw = source if isinstance(source, bytes) else Path(source).read_bytes()
    image, pages = render_pdf(raw) if is_pdf(raw) else (load(raw), 1)
    width, height = prepare(image, variant).size
    return width, height, pages


def analyse(results: dict[str, EngineResult], today: date | None = None) -> tuple[dict[str, Extraction], dict[str, Decision]]:
    """Extract fields from each engine's text and reconcile them. Engines that failed are left out."""
    usable = {name: r for name, r in results.items() if not r.error and r.lines}
    american = any(is_american([l.text for l in r.lines]) for r in usable.values())
    extractions = {name: extract(r.lines, today, american) for name, r in usable.items()}
    return extractions, reconcile(extractions) if extractions else {}


def scan(source: bytes | str | Path, engine_names: list[str] | None = None, variant: str = "raw",
         cache_dir: Path | None = None, today: date | None = None) -> dict:
    """The full pipeline for one receipt, as JSON-ready data."""
    engines = get_engines(engine_names)
    if not engines:
        return {"engines": {}, "extractions": {}, "suggestion": {}, "error": "no OCR engine is installed"}
    try:
        width, height, pages = prepared_info(source, variant)
    except UnreadablePdf as exc:  # a damaged or password-protected PDF is a normal failure, with a reason
        return {"engines": {}, "extractions": {}, "suggestion": {}, "error": str(exc)}
    results = run_engines(source, engines, variant, cache_dir)
    extractions, decisions = analyse(results, today)
    return {
        "variant": variant,
        # Only page 1 of a PDF is read. The count is kept so the page can say so instead of silently ignoring the rest.
        "pages": pages,
        # Every line's box is in pixels of the *prepared* image (resized for the engines), so the size is kept: a
        # viewer can then draw the boxes over the receipt at any scale.
        "image": {"width": width, "height": height},
        "engines": {n: r.to_dict() for n, r in results.items()},
        "extractions": {n: {f: [_cand(c) for c in getattr(e, f)[:3]] for f in
                            ("total", "subtotal", "tax", "service", "discount", "date", "vendor", "currency")}
                        for n, e in extractions.items()},
        "suggestion": {f: d.to_dict() for f, d in decisions.items()},
        "needs_review": [f for f, d in decisions.items() if d.confidence != "high"],
        "error": None,
    }
