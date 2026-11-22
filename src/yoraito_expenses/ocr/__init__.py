"""Local receipt OCR: engine adapters, deterministic field extraction and ensemble reconciliation."""

from .pipeline import analyse, run_engines, scan

__all__ = ["analyse", "run_engines", "scan"]
