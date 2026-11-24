"""Accounting journals: turn approved expenses into balanced journal entries an accountant can import, once.

Each expense becomes one entry: a **debit** to the GL account of its category (one debit per split line, so a split expense
books to each of its categories) and a **credit** to the company's payable account (``YORAITO_GL_PAYABLE``: employee
reimbursements payable, or whatever it uses). Amounts are in the base currency, so the entry is balanced to the cent: split
lines are allocated from the base amount, never converted line by line.

The two things that make an export safe to post to real books:

* **Posted once.** Creating a journal records which expenses it contains (a ``journal.exported`` event, with a snapshot of
  every line). The next journal starts with what has not been exported, so nothing is booked twice. Downloading an old journal
  rebuilds exactly the same file from its snapshot, even if a category has been recoded since.
* **Nothing guessed.** An expense whose category has no GL account is left out and reported, and stays waiting; it is never
  posted to a made-up account. Account codes are restricted to a safe alphabet, so they cannot carry a delimiter, a tab or a
  newline into the file, and free text (narration) is stripped of control characters and spreadsheet formula starts.

Three formats: ``csv`` (neutral, one line per posting), ``xero`` (Manual Journal import) and ``quickbooks`` (IIF general
journal). The Xero and QuickBooks layouts follow those products' published import templates; they have not been checked against
a live company file, so import a small journal first.
"""

from __future__ import annotations

import csv
import io
import re
from datetime import date
from decimal import Decimal

from .money import allocate

FORMATS = ("csv", "xero", "quickbooks")
DATE_FORMATS = {"iso": "%Y-%m-%d", "dmy": "%d/%m/%Y", "mdy": "%m/%d/%Y"}
DEFAULT_DATE = {"csv": "iso", "xero": "dmy", "quickbooks": "mdy"}
EXPORTABLE = ("approved", "scheduled", "paid")  # an expense is a liability once approved
_CONTROL = re.compile(r"[\x00-\x1f\x7f]+")
_FORMULA = ("=", "+", "-", "@")


def clean(text: object, n: int = 120) -> str:
    """Free text made safe for a delimited file: control characters out, and a leading formula character neutralised."""
    t = _CONTROL.sub(" ", "" if text is None else str(text)).strip()[:n]
    return "'" + t if t.startswith(_FORMULA) else t


def _day(exp: dict) -> date:
    d = exp["date"]
    return d if isinstance(d, date) else date.fromisoformat(str(d)[:10])


def entry_for(exp: dict, payable: str, gl_for_category) -> dict | None:
    """The journal entry for one expense, or ``None`` if a part of it has no GL account (so it must not be posted)."""
    base = Decimal(str(exp["base_amount"]))
    splits = exp.get("splits") or []
    if splits:
        parts = allocate(base, [Decimal(str(s["amount"])) for s in splits], exp["base_currency"])
        targets = [(gl_for_category(s.get("category_id")), amt) for s, amt in zip(splits, parts)]
    else:
        targets = [(exp.get("gl_account"), base)]
    if any(not code for code, _ in targets) or base <= 0:
        return None
    lines = [{"account": code, "debit": str(amt), "credit": "0"} for code, amt in targets]
    lines.append({"account": payable, "debit": "0", "credit": str(base)})
    return {"expense_id": exp["id"], "date": _day(exp).isoformat(), "currency": exp["base_currency"],
            "narration": clean(f"Expense {exp['id'][:8]} {exp['owner']} {exp.get('vendor') or ''}"), "lines": lines}


def replay(events: list[dict]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for ev in events:
        if ev["type"] == "journal.exported":
            p = ev["payload"]
            out[ev["expense_id"]] = {"journal_id": ev["expense_id"], "created_by": ev["actor"], "created_at": ev["ts"],
                                     "format": p["format"], "count": len(p["entries"]), "total": p["total"],
                                     "currency": p["currency"], "payable": p["payable"], "entries": p["entries"]}
    return out


def exported_ids(journals: dict[str, dict]) -> set[str]:
    return {e["expense_id"] for j in journals.values() for e in j["entries"]}


def render(journal: dict, fmt: str, date_format: str | None = None) -> str:
    """The journal as a file in ``fmt``. Built only from the journal's own snapshot."""
    if fmt not in FORMATS:
        raise ValueError(f"format must be one of: {', '.join(FORMATS)}")
    style = DATE_FORMATS.get(date_format or DEFAULT_DATE[fmt])
    if style is None:
        raise ValueError(f"date_format must be one of: {', '.join(DATE_FORMATS)}")
    shown = lambda e: date.fromisoformat(e["date"]).strftime(style)  # noqa: E731
    out = io.StringIO(newline="")
    if fmt == "csv":
        w = csv.writer(out, lineterminator="\r\n")
        w.writerow(["journal_id", "date", "account", "debit", "credit", "narration", "reference", "currency"])
        for e in journal["entries"]:
            for ln in e["lines"]:
                w.writerow([journal["journal_id"], shown(e), ln["account"], ln["debit"], ln["credit"], e["narration"], e["expense_id"], e["currency"]])
    elif fmt == "xero":
        # Manual Journal import: lines with the same narration and date are one journal; amounts are signed (debit +, credit -).
        w = csv.writer(out, lineterminator="\r\n")
        w.writerow(["*Narration", "*Date", "Description", "*AccountCode", "*TaxRate", "*Amount"])
        for e in journal["entries"]:
            for ln in e["lines"]:
                signed = Decimal(ln["debit"]) - Decimal(ln["credit"])
                w.writerow([e["narration"], shown(e), e["narration"], ln["account"], "Tax Exempt", str(signed)])
    else:
        # IIF general journal: a TRNS line then SPL lines that sum to zero, closed by ENDTRNS (tab separated).
        rows = [["!TRNS", "TRNSID", "TRNSTYPE", "DATE", "ACCNT", "NAME", "CLASS", "AMOUNT", "DOCNUM", "MEMO"],
                ["!SPL", "SPLID", "TRNSTYPE", "DATE", "ACCNT", "NAME", "CLASS", "AMOUNT", "DOCNUM", "MEMO"], ["!ENDTRNS"]]
        for e in journal["entries"]:
            for i, ln in enumerate(e["lines"]):
                amount = str(Decimal(ln["debit"]) - Decimal(ln["credit"]))
                kind = "TRNS" if i == 0 else "SPL"
                rows.append([kind, "", "GENERAL JOURNAL", shown(e), ln["account"], "", "", amount, e["expense_id"][:8], e["narration"]])
            rows.append(["ENDTRNS"])
        for r in rows:
            out.write("\t".join(r) + "\r\n")
    return out.getvalue()
