"""Append-only, hash-chained event log: the source of truth for every expense.

Each line holds one event plus the SHA-256 of the previous line, the same
scheme as yoraito_core's tool-call audit. Editing, deleting or reordering a
line breaks the chain, and :meth:`EventLog.verify` says where.

Unlike a best-effort log, a failed write raises: an action whose evidence
could not be recorded must not count as done.
"""

from __future__ import annotations

import hashlib
import json
import threading
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

GENESIS = "0" * 64


def _default(value):
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (datetime,)):
        return value.isoformat()
    if hasattr(value, "isoformat"):
        return value.isoformat()
    raise TypeError(f"not JSON serializable: {type(value).__name__}")


class EventLog:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()

    def _last(self) -> tuple[str, int]:
        """``(hash of last line, last seq)``."""
        if not self.path.exists():
            return GENESIS, 0
        last = b""
        with self.path.open("rb") as fh:
            for line in fh:
                if line.strip():
                    last = line.rstrip(b"\r\n")
        if not last:
            return GENESIS, 0
        return hashlib.sha256(last).hexdigest(), json.loads(last)["seq"]

    def append(self, event_type: str, expense_id: str, actor: str, payload: dict | None = None,
               now: datetime | None = None) -> dict:
        with self._lock:
            prev, seq = self._last()
            event = {
                "id": str(uuid.uuid4()),
                "seq": seq + 1,
                "ts": (now or datetime.now(timezone.utc)).isoformat(),
                "type": event_type,
                "expense_id": expense_id,
                "actor": actor,
                "payload": payload or {},
                "prev_sha256": prev,
            }
            line = json.dumps(event, sort_keys=True, default=_default)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8", newline="\n") as fh:
                fh.write(line + "\n")
                fh.flush()
            return json.loads(line)

    def read(self, expense_id: str | None = None) -> list[dict]:
        if not self.path.exists():
            return []
        events = []
        with self.path.open("r", encoding="utf-8") as fh:
            for line in fh:
                if line.strip():
                    event = json.loads(line)
                    if expense_id is None or event["expense_id"] == expense_id:
                        events.append(event)
        return events

    def verify(self) -> tuple[bool, int | None]:
        """``(True, None)`` if intact, else ``(False, line_number)`` of the first break."""
        if not self.path.exists():
            return True, None
        previous, expected_seq = GENESIS, 1
        with self.path.open("rb") as fh:
            for number, raw in enumerate((ln for ln in fh if ln.strip()), 1):
                line = raw.rstrip(b"\r\n")
                try:
                    event = json.loads(line)
                except ValueError:
                    return False, number
                if event.get("prev_sha256") != previous or event.get("seq") != expected_seq:
                    return False, number
                previous = hashlib.sha256(line).hexdigest()
                expected_seq += 1
        return True, None
