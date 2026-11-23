"""CSV export of expenses, for the accountant's spreadsheet or an import into other bookkeeping software.

Two things matter here and both are easy to get wrong:

* Amounts are written exactly as stored (plain decimal text such as ``1234.50``), never through a float, and with no
  thousands separators, so a spreadsheet or importer reads them back to the cent.
* A text cell that begins with ``=``, ``+``, ``-``, ``@``, tab or carriage return is run as a formula by Excel and
  Sheets. A vendor name comes from a receipt, so someone can make it ``=HYPERLINK(...)``. Such cells are prefixed with an
  apostrophe so they stay text (the OWASP "CSV injection" guidance). Amount columns are our own numbers and are left alone.
"""

from __future__ import annotations

import csv
import io
from datetime import date

COLUMNS = ("id", "date", "owner", "vendor", "description", "category", "gl_account", "department", "project", "status", "amount",
           "currency", "fx_rate", "base_amount", "base_currency", "receipt_sha256", "approved_by", "batch_id",
           "paid_date", "payment_reference", "flags")
NUMBERS = {"amount", "fx_rate", "base_amount"}
_FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r")


def safe_text(value) -> str:
    """The value as text that a spreadsheet will not run as a formula."""
    text = "" if value is None else str(value)
    return "'" + text if text.startswith(_FORMULA_STARTS) else text


def _row(exp: dict, category_names: dict[str, str]) -> list[str]:
    cells = {
        "id": exp["id"], "date": exp["date"], "owner": exp["owner"], "vendor": exp.get("vendor"),
        "description": exp.get("description"), "category": category_names.get(exp.get("category_id") or "", exp.get("category_id")),
        "gl_account": exp.get("gl_account"), "department": exp.get("department"), "project": exp.get("project_id"), "status": exp["status"],
        "amount": exp["amount"], "currency": exp["currency"], "fx_rate": exp.get("fx_rate"),
        "base_amount": exp["base_amount"], "base_currency": exp["base_currency"],
        "receipt_sha256": exp.get("receipt_sha256"), "approved_by": "; ".join(a["approver"] for a in exp["approvals"]),
        "batch_id": exp.get("batch_id"), "paid_date": exp.get("paid_date"), "payment_reference": exp.get("payment_reference"),
        "flags": "; ".join(exp["flags"]),
    }
    return [("" if cells[c] is None else str(cells[c])) if c in NUMBERS else safe_text(cells[c]) for c in COLUMNS]


def select(expenses: list[dict], *, statuses: tuple[str, ...] | None = None, start: date | None = None,
           end: date | None = None) -> list[dict]:
    """The expenses with one of ``statuses`` (any, if None) dated from ``start`` to ``end`` inclusive, oldest first."""
    def day(e) -> date:
        d = e["date"]
        return d if isinstance(d, date) else date.fromisoformat(str(d)[:10])

    rows = [e for e in expenses
            if (statuses is None or e["status"] in statuses)
            and (start is None or day(e) >= start) and (end is None or day(e) <= end)]
    return sorted(rows, key=lambda e: (str(e["date"]), e["created_at"], e["id"]))


def expenses_csv(expenses: list[dict], category_names: dict[str, str] | None = None, *,
                 statuses: tuple[str, ...] | None = None, start: date | None = None, end: date | None = None) -> str:
    """The selected expenses, oldest first, with a header."""
    rows = select(expenses, statuses=statuses, start=start, end=end)
    out = io.StringIO(newline="")
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(COLUMNS)
    for e in rows:
        writer.writerow(_row(e, category_names or {}))
    return out.getvalue()
