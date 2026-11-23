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


def _cells(exp: dict, category_names: dict[str, str]) -> dict:
    """The raw value of every column for one expense (money still a Decimal), before any text safety."""
    return {
        "id": exp["id"], "date": exp["date"], "owner": exp["owner"], "vendor": exp.get("vendor"),
        "description": exp.get("description"), "category": category_names.get(exp.get("category_id") or "", exp.get("category_id")),
        "gl_account": exp.get("gl_account"), "department": exp.get("department"), "project": exp.get("project_id"), "status": exp["status"],
        "amount": exp["amount"], "currency": exp["currency"], "fx_rate": exp.get("fx_rate"),
        "base_amount": exp["base_amount"], "base_currency": exp["base_currency"],
        "receipt_sha256": exp.get("receipt_sha256"), "approved_by": "; ".join(a["approver"] for a in exp["approvals"]),
        "batch_id": exp.get("batch_id"), "paid_date": exp.get("paid_date"), "payment_reference": exp.get("payment_reference"),
        "flags": "; ".join(exp["flags"]),
    }


def _row(exp: dict, category_names: dict[str, str]) -> list[str]:
    cells = _cells(exp, category_names)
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


def expenses_xlsx(expenses: list[dict], category_names: dict[str, str] | None = None, *,
                  statuses: tuple[str, ...] | None = None, start: date | None = None, end: date | None = None) -> bytes:
    """The same expenses as an Excel workbook: an ``Expenses`` sheet and a ``Totals`` sheet by category and GL account.

    Amounts are real numeric cells (so finance can sum and pivot them), written from the exact Decimal, never a float.
    Excel itself keeps numbers as 64-bit floats, which is exact for any amount a company will claim (to the cent, up to
    about 10^13). Text cells get the same formula guard as the CSV: openpyxl would otherwise store a string beginning with
    ``=`` as a live formula. Needs openpyxl (the ``excel`` extra); raises ImportError with an install hint without it.
    """
    from decimal import Decimal
    from io import BytesIO

    from yoraito_core.excel import WorkbookBuilder

    names = category_names or {}
    rows = select(expenses, statuses=statuses, start=start, end=end)
    sheet_rows = []
    totals: dict[tuple[str, str], list] = {}
    for e in rows:
        cells = _cells(e, names)
        # numbers stay numbers (None stays an empty cell); everything else is text and gets the formula guard
        sheet_rows.append({c: cells[c] if c in NUMBERS else safe_text(cells[c]) for c in COLUMNS})
        key = (str(cells["category"] or ""), str(cells["gl_account"] or ""))
        bucket = totals.setdefault((*key, str(e["base_currency"])), [0, Decimal(0)])
        bucket[0] += 1
        bucket[1] += Decimal(str(e["base_amount"]))
    totals_rows = [{"category": safe_text(cat or "(none)"), "gl_account": safe_text(gl or "(none)"), "currency": cur,
                    "expenses": n, "total": total}
                   for (cat, gl, cur), (n, total) in sorted(totals.items(), key=lambda kv: (-kv[1][1], kv[0]))]
    builder = WorkbookBuilder("Expenses")
    builder.add_sheet("Expenses", sheet_rows, headers=list(COLUMNS))
    builder.add_sheet("Totals", totals_rows, headers=["category", "gl_account", "currency", "expenses", "total"])
    for sheet_name, money in (("Expenses", [c for c in COLUMNS if c in NUMBERS]), ("Totals", ["total"])):
        sheet = builder.workbook[sheet_name]
        headers = [cell.value for cell in sheet[1]]
        for name in money:
            column = headers.index(name) + 1
            for row in sheet.iter_rows(min_row=2, min_col=column, max_col=column):
                row[0].number_format = "0.0000" if name == "fx_rate" else "#,##0.00"
    out = BytesIO()
    builder.workbook.save(out)
    return out.getvalue()
