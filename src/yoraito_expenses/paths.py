"""Where yoraito-expenses keeps its files.

Everything lives under the shared Yoraito home (``YORAITO_HOME``, default ``~/.yoraito``), in a private
``expenses`` folder; datasets go to the shared snapshot storage so other Yoraito tools can read them.
"""

from __future__ import annotations

import os
from pathlib import Path

from yoraito_core.paths import app_dir, storage_root


def data_root() -> Path:
    """Private folder for this tool. ``YORAITO_EXPENSES_HOME`` wins (tests, Docker, portable runs)."""
    env = os.environ.get("YORAITO_EXPENSES_HOME")
    if env:
        path = Path(env)
        path.mkdir(parents=True, exist_ok=True)
        return path
    return app_dir("expenses")


def events_path() -> Path:
    """The hash-chained event log: the source of truth for every expense."""
    return data_root() / "events.jsonl"


def snapshot_root() -> Path:
    """Parquet snapshot storage. Shared with other Yoraito tools unless ``YORAITO_EXPENSES_HOME`` is set."""
    env = os.environ.get("YORAITO_EXPENSES_HOME")
    if env:
        path = Path(env) / "storage"
        path.mkdir(parents=True, exist_ok=True)
        return path
    return storage_root()


def receipts_dir() -> Path:
    """Original receipt files, stored by content hash and never edited."""
    path = data_root() / "receipts"
    path.mkdir(parents=True, exist_ok=True)
    return path


def previews_dir() -> Path:
    """Page 1 of PDF receipts rendered as PNG, one per receipt hash, so a PDF can be shown (and boxed) like an image."""
    path = data_root() / "previews"
    path.mkdir(parents=True, exist_ok=True)
    return path


def scans_dir() -> Path:
    """OCR results, one JSON file per receipt hash, so a scan survives a restart and is never redone."""
    path = data_root() / "scans"
    path.mkdir(parents=True, exist_ok=True)
    return path
