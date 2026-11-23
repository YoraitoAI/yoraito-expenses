"""OCR engine adapters. Each turns one image into lines of text; nothing else.

Engines are optional and probed at runtime, so the app works with whichever are installed. All run locally;
no engine here ever makes a network call.
"""

from __future__ import annotations

import csv
import io
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Protocol

from PIL import Image

from .types import EngineResult, Line, merge_rows


class Engine(Protocol):
    name: str

    def available(self) -> bool: ...

    def run(self, image: Image.Image) -> EngineResult: ...


def _tesseract_cmd() -> str | None:
    override = os.environ.get("TESSERACT_CMD")
    if override and Path(override).exists():
        return override
    found = shutil.which("tesseract") or shutil.which("tesseract.exe")
    if found:
        return found
    default = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Tesseract-OCR" / "tesseract.exe"
    return str(default) if default.exists() else None


class TesseractEngine:
    name = "tesseract"

    def __init__(self, psm: int = 6, lang: str | None = None) -> None:
        self.psm = psm
        self.lang = lang or os.environ.get("TESSERACT_LANG", "eng")
        self.cache_id = f"tesseract-psm{psm}-{self.lang}"  # part of the cache key: settings change the output

    def available(self) -> bool:
        return _tesseract_cmd() is not None

    def run(self, image: Image.Image) -> EngineResult:
        cmd, started = _tesseract_cmd(), time.perf_counter()
        if not cmd:
            return EngineResult(self.name, error="tesseract is not installed")
        with tempfile.TemporaryDirectory(prefix="ocr_") as tmp:
            path = Path(tmp) / "in.png"
            image.save(path)
            proc = subprocess.run([cmd, str(path), "stdout", "-l", self.lang, "--psm", str(self.psm), "tsv"],
                                  capture_output=True, text=True, encoding="utf-8", timeout=120)
        if proc.returncode != 0:
            return EngineResult(self.name, error=(proc.stderr or "tesseract failed")[:300],
                                seconds=time.perf_counter() - started)
        words: dict[tuple, list[dict]] = {}
        for row in csv.DictReader(io.StringIO(proc.stdout), delimiter="\t", quoting=csv.QUOTE_NONE):
            text = (row.get("text") or "").strip()
            if row.get("level") == "5" and text and float(row["conf"]) >= 0:
                words.setdefault((row["block_num"], row["par_num"], row["line_num"]), []).append(row)
        lines = []
        for group in words.values():
            xs0 = [int(w["left"]) for w in group]
            ys0 = [int(w["top"]) for w in group]
            lines.append(Line(" ".join(w["text"].strip() for w in group),
                              sum(float(w["conf"]) for w in group) / len(group),
                              (min(xs0), min(ys0), max(int(w["left"]) + int(w["width"]) for w in group),
                               max(int(w["top"]) + int(w["height"]) for w in group))))
        lines.sort(key=lambda l: (l.box[1], l.box[0]))
        return EngineResult(self.name, lines, time.perf_counter() - started)


# name -> (det version/type, rec version/type). Only "rapidocr" ships inside the wheel; the others download their
# public model weights once (no user data is sent) to rapidocr's own models folder (60-110 MB each).
#
# Opt-in and NOT benchmarked for accuracy: on the development laptop they were too slow to evaluate (v6 medium
# took ~130 s for one small image, the v5 server set did not finish a receipt in 9 minutes), so they are not in
# DEFAULT_ENGINES. With the benchmark harness (next PR) try them via
# `ocr-eval --engines rapidocr,rapidocr-v6m --limit 10` on faster hardware.
RAPIDOCR_MODELS = {
    "rapidocr": None,  # the bundled PP-OCRv6 small models
    "rapidocr-v6m": ("PPOCRV6", "MEDIUM"),
    "rapidocr-v5s": ("PPOCRV5", "SERVER"),
    "rapidocr-v4s": ("PPOCRV4", "SERVER"),
}


class RapidOcrEngine:
    """PaddleOCR models on ONNX runtime: CPU only, no torch."""

    def __init__(self, name: str = "rapidocr") -> None:
        if name not in RAPIDOCR_MODELS:
            raise ValueError(f"unknown rapidocr model set {name!r}")
        self.name = name
        self.det_side = int(os.environ.get("YORAITO_OCR_DET_SIDE", "960"))
        self.cache_id = f"{name}-det{self.det_side}"  # part of the cache key: settings change the output
        self._engine = None

    def available(self) -> bool:
        try:
            import rapidocr  # noqa: F401  (availability probe)
            return True
        except ImportError:
            return False

    def run(self, image: Image.Image) -> EngineResult:
        started = time.perf_counter()
        try:
            import numpy as np

            if self._engine is None:
                from rapidocr import ModelType, OCRVersion, RapidOCR

                spec = RAPIDOCR_MODELS[self.name]
                # ONNX Runtime's default (every logical core) is slower than a few threads on hybrid laptop CPUs
                # (measured here: ~12s at 8 threads vs ~6s at 2-4 for the same image), so cap it.
                threads = int(os.environ.get("YORAITO_OCR_THREADS", min(4, os.cpu_count() or 1)))
                params = {"EngineConfig.onnxruntime.intra_op_num_threads": threads,
                          "EngineConfig.onnxruntime.inter_op_num_threads": 1,
                          "EngineConfig.onnxruntime.enable_cpu_mem_arena": True,
                          # Detection at full photo resolution dominates the time; 960 px on the long side halved it
                          # in testing. Set YORAITO_OCR_DET_SIDE=0 for the engine's own default (slower).
                          **({"Det.limit_side_len": self.det_side, "Det.limit_type": "max"} if self.det_side else {})}
                if spec:
                    version, kind = getattr(OCRVersion, spec[0]), getattr(ModelType, spec[1])
                    params.update({"Det.ocr_version": version, "Det.model_type": kind,
                                   "Rec.ocr_version": version, "Rec.model_type": kind})
                self._engine = RapidOCR(params=params)
            out = self._engine(np.array(image.convert("RGB"))[:, :, ::-1])  # RapidOCR expects BGR
        except Exception as exc:  # noqa: BLE001 - an engine failing must not sink the others
            return EngineResult(self.name, error=f"{type(exc).__name__}: {exc}"[:300],
                                seconds=time.perf_counter() - started)
        items = []
        for box, text, score in zip(out.boxes if out.boxes is not None else [], out.txts or (), out.scores or ()):
            xs, ys = [int(p[0]) for p in box], [int(p[1]) for p in box]
            items.append(Line(text, float(score) * 100, (min(xs), min(ys), max(xs), max(ys))))
        return EngineResult(self.name, merge_rows(items), time.perf_counter() - started)


# Only the offline-safe engines run by default; extra model sets are opt-in by name.
DEFAULT_ENGINES = ["tesseract", "rapidocr"]


def _make(name: str):
    if name == "tesseract":
        return TesseractEngine()
    if name in RAPIDOCR_MODELS:
        return RapidOcrEngine(name)
    raise ValueError(f"unknown OCR engine {name!r}; known: tesseract, {', '.join(RAPIDOCR_MODELS)}")


def get_engines(names: list[str] | None = None) -> list[Engine]:
    """The requested engines that are installed. With no names, the offline defaults."""
    engines = []
    for name in names or DEFAULT_ENGINES:
        engine = _make(name)
        if engine.available():
            engines.append(engine)
    return engines
