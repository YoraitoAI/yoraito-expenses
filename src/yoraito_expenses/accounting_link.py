"""A read-only link to the company's accounting system, through the connectors in ``yoraito-core``.

What it is for, and what it is deliberately *not*:

* **The chart of accounts.** Finance picks the GL account of a category from the accounts the books really have, instead of typing a
  code and finding out at import time that it does not exist.
* **"Did it get booked?"** After a journal is imported into the accounting system, the ledger is read back and each expense in it is
  matched to its lines there: booked, booked differently, or not found.
* **It never writes.** The connectors in core only read (the ledger, the chart, the contacts). Nothing here posts a journal, changes
  an account or touches a payment; the journal still travels as a file that an accountant imports. Pushing entries through the
  provider's API needs write methods in ``yoraito-core`` that do not exist yet.

The link needs a connector (for example core's ``XeroConnector``) and a snapshot store; both come from the caller, so the logic here
is tested with core's real connector over a fake HTTP server, and the live provider is a matter of configuration only.
"""

from __future__ import annotations

import json
import time
from collections import Counter
from collections.abc import Callable
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

EXPENSE_TYPES = {"EXPENSE", "OVERHEADS", "DIRECTCOSTS", "DEPRECIATN"}  # Xero account types a cost belongs in


class LinkError(Exception):
    """The accounting system could not be read. The message is safe to show: it never contains a token."""


def _money(value: object) -> Decimal:
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return Decimal(0)


class AccountingLink:
    def __init__(self, connector, store, *, clock: Callable[[], float] = time.time) -> None:
        self.connector, self.store, self._clock = connector, store, clock
        self.synced_at: float | None = None

    @property
    def provider(self) -> str:
        return self.connector.provider

    def _wrap(self, action):
        try:
            return action()
        except LinkError:
            raise
        except Exception as exc:  # the provider's own errors, a network failure, a refused login: all one kind of message here
            raise LinkError(f"{self.provider} could not be read: {type(exc).__name__}: {str(exc)[:160]}") from None

    def sync_chart(self) -> int:
        """Read the chart of accounts (and the organisation's name) from the accounting system. Returns how many accounts."""
        self._wrap(lambda: self.connector.pull_master_data(self.store))
        self.synced_at = self._clock()
        return len(self.chart(sync=False))

    def chart(self, sync: bool = True) -> list[dict]:
        """Active accounts that have a code: ``{code, name, type, is_expense}``, by code."""
        if sync and self.synced_at is None:
            self.sync_chart()
        try:
            _, table = self.store.read(self.connector.tenant_id, "master_data", partition="Account")
        except KeyError:
            return []
        out = []
        for row in table.to_pylist():
            record = json.loads(row["record_json"])
            if record.get("Status", "ACTIVE") != "ACTIVE" or not record.get("Code"):
                continue
            kind = str(record.get("Type") or "")
            out.append({"code": str(record["Code"]), "name": record.get("Name") or "", "type": kind,
                        "is_expense": kind.upper() in EXPENSE_TYPES})
        return sorted(out, key=lambda a: a["code"])

    def organisation(self) -> str:
        try:
            return self._wrap(lambda: self.connector.company_settings().name)
        except LinkError:
            return ""

    def status(self) -> dict:
        accounts = self.chart(sync=False)
        return {"connected": True, "provider": self.provider, "organisation": self.organisation(),
                "synced_at": self.synced_at, "accounts": len(accounts)}

    def check(self, journal: dict) -> dict:
        """Read the ledger back and say, for each expense in ``journal``, whether its lines are there.

        An expense is matched by its narration (what the journal file carries as the line description) and then compared line by
        line: the same account and the same debit or credit. ``booked``: all there. ``different``: found, but not as exported
        (edited or posted to another account). ``missing``: not in the ledger (not imported yet, or imported elsewhere).
        """
        entries = journal.get("entries") or []
        if not entries:
            return {"provider": self.provider, "checked_at": self._clock(), "booked": 0, "different": 0, "missing": 0, "entries": []}
        days = [date.fromisoformat(str(e["date"])[:10]) for e in entries]
        start, end = min(days).replace(day=1), max(max(days) + timedelta(days=31), date.fromtimestamp(self._clock()))
        noted = len(getattr(self.connector, "notes", []))
        self._wrap(lambda: self.connector.pull_general_ledger(self.store, start, end))
        refused = list(getattr(self.connector, "notes", []))[noted:]
        if refused:  # e.g. Xero below the Advanced tier does not serve journals: that is "could not look", never "not booked"
            raise LinkError(f"{self.provider} did not let the ledger be read: {refused[-1]}")
        rows = self._rows([e["narration"] for e in entries])
        results = []
        for e in entries:
            expected = Counter((str(l["account"]), _money(l["debit"]), _money(l["credit"])) for l in e["lines"])
            found = rows.get(e["narration"], [])
            have = Counter((str(r["account_code"]), _money(r["debit"]), _money(r["credit"])) for r in found)
            status = "missing" if not found else "booked" if have == expected else "different"
            results.append({"expense_id": e["expense_id"], "narration": e["narration"], "status": status,
                            "lines_expected": sum(expected.values()), "lines_found": sum(have.values())})
        count = Counter(r["status"] for r in results)
        return {"provider": self.provider, "checked_at": self._clock(), "booked": count["booked"], "different": count["different"],
                "missing": count["missing"], "entries": results}

    def _rows(self, narrations: list[str]) -> dict[str, list[dict]]:
        wanted = sorted(set(narrations))
        if not wanted or not self.store.current(self.connector.tenant_id, "general_ledger"):
            return {}
        marks = ",".join("?" for _ in wanted)
        table = self.store.sql(self.connector.tenant_id,
                               f"SELECT memo, account_code, debit, credit FROM general_ledger WHERE memo IN ({marks}) "
                               "AND coalesce(is_deleted, false) = false", wanted)
        found: dict[str, list[dict]] = {}
        for row in table.to_pylist():
            found.setdefault(row["memo"], []).append(row)
        return found


# ── configuration ───────────────────────────────────────────────────────────────────────────────────────────────

def default_auth(env: dict[str, str], http):
    """Xero's own login handling in core: the refresh token lives in the operating system's keychain, never in a file here."""
    from yoraito_core.connectors.xero.auth import XeroAuth
    from yoraito_core.secretstore import KeyringSecretStore

    client_id = (env.get("YORAITO_XERO_CLIENT_ID") or "").strip()
    if not client_id:
        raise SystemExit("YORAITO_ACCOUNTING=xero needs YORAITO_XERO_CLIENT_ID (the id of your Xero app)")
    return XeroAuth(client_id, KeyringSecretStore(), http)


def from_env(env: dict[str, str], root, *, auth_factory=None, http=None) -> AccountingLink | None:
    """``None`` unless ``YORAITO_ACCOUNTING`` is set. Xero is the connector wired in so far; the others in core read the same way.

    ``YORAITO_XERO_TENANT_ID`` is the organisation and ``YORAITO_XERO_AUTH_ID`` the login that was authorised for it in core.
    Anything missing stops startup with a clear message instead of leaving a link that fails later.
    """
    from pathlib import Path

    provider = (env.get("YORAITO_ACCOUNTING") or "").strip().lower()
    if not provider:
        return None
    if provider != "xero":
        raise SystemExit(f"YORAITO_ACCOUNTING must be xero (the connector wired in so far), not {provider!r}")
    tenant, login = (env.get("YORAITO_XERO_TENANT_ID") or "").strip(), (env.get("YORAITO_XERO_AUTH_ID") or "").strip()
    if not tenant or not login:
        raise SystemExit("YORAITO_ACCOUNTING=xero needs YORAITO_XERO_TENANT_ID and YORAITO_XERO_AUTH_ID")
    import httpx
    from yoraito_core.connectors.xero.client import XeroClient
    from yoraito_core.connectors.xero.connector import XeroConnector
    from yoraito_core.storage import SnapshotStore

    http = http or httpx.Client()
    auth = (auth_factory or default_auth)(env, http)
    return AccountingLink(XeroConnector(XeroClient(tenant, login, auth, http)), SnapshotStore(Path(root) / "accounting"))
