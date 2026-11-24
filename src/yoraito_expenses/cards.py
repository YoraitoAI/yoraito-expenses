"""Corporate-card statements: import a statement, match each charge to an expense, and see what is still missing a receipt.

A statement (CSV or OFX/QFX) is untrusted input and is parsed strictly. Every line becomes a *card line* belonging to one
cardholder. Matching is a suggestion the person confirms (the same rule as everywhere else in this product): the engine
only proposes an expense whose amount is exactly the charge and whose date is close, ranked by how alike the vendor names
are (``yoraito_core.matching.similarity``); a person, not the engine, decides.

Lines are events, like everything else, so the audit trail shows who imported what and who matched or dismissed each charge:

* ``card.imported``  one statement; its *new* lines are in the payload (a line already imported is skipped, so uploading the
  same file twice, or two overlapping statements, never duplicates a charge).
* ``card.matched`` / ``card.unmatched`` / ``card.dismissed`` / ``card.restored``  decisions about one line.
"""

from __future__ import annotations

import csv
import hashlib
import io
import re
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

from yoraito_core.matching import normalise, similarity

MAX_BYTES = 5 * 1024 * 1024
MAX_LINES = 5000
DATE_BEFORE = 3   # a charge may post up to this many days before the expense's date...
DATE_AFTER = 10   # ...or this many days after (card posting lags)
STRONG = 0.5      # vendor similarity at or above this, with the exact amount, is a strong suggestion

_DATE_COLS = ("transaction date", "trans date", "date", "posted date", "post date", "posting date", "booking date")
_DESC_COLS = ("description", "merchant", "merchant name", "payee", "name", "details", "memo", "narrative")
_AMOUNT_COLS = ("amount", "transaction amount", "amount (usd)")
_DEBIT_COLS = ("debit", "debits", "withdrawal", "charge")
_CREDIT_COLS = ("credit", "credits", "deposit", "payment")
_CURRENCY_COLS = ("currency", "curr", "ccy")
_REF_COLS = ("reference", "reference number", "transaction id", "id", "fitid", "ref")
_NOISE = re.compile(r"\b(sq|tst|pp|paypal|pos|purchase|debit|card|inc|llc|ltd|co|corp|the|store|www|com)\b|\d{3,}")


class StatementError(ValueError):
    """The statement could not be read; the message says what to fix and is safe to show."""


# ── reading a statement ──

def _amount(text: object) -> Decimal:
    raw = str(text or "").strip().replace("\u2212", "-")
    negative = raw.startswith("-") or raw.endswith("-") or (raw.startswith("(") and raw.endswith(")"))
    t = re.sub(r"[^\d.,]", "", raw)
    if "," in t and "." in t:  # whichever comes last is the decimal mark
        t = t.replace(",", "") if t.rfind(".") > t.rfind(",") else t.replace(".", "").replace(",", ".")
    elif "," in t:
        head, _, tail = t.rpartition(",")
        t = head.replace(",", "") + "." + tail if len(tail) in (1, 2) else t.replace(",", "")
    try:
        value = Decimal(t)
    except InvalidOperation:
        raise StatementError(f"not an amount: {raw[:30]!r}") from None
    if not value.is_finite():
        raise StatementError(f"not an amount: {raw[:30]!r}")
    return -value if negative else value


def _date(text: str, dayfirst: bool | None) -> date:
    t = text.strip()[:10]
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y%m%d"):
        try:
            return datetime.strptime(t, fmt).date()
        except ValueError:
            pass
    m = re.fullmatch(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{2}|\d{4})", t)
    if not m:
        raise StatementError(f"not a date: {text[:20]!r}")
    a, b, y = int(m[1]), int(m[2]), int(m[3])
    y += 2000 if y < 100 else 0
    if dayfirst is None:
        dayfirst = True if a > 12 else False if b > 12 else None
    if dayfirst is None:
        raise StatementError("the dates could be day/month or month/day; say which order the file uses")
    day, month = (a, b) if dayfirst else (b, a)
    try:
        return date(y, month, day)
    except ValueError:
        raise StatementError(f"not a date: {text[:20]!r}") from None


def _guess_dayfirst(raw_dates: list[str]) -> bool | None:
    """Decide day/month order from the file itself when some date makes it obvious, else None (ask)."""
    for t in raw_dates:
        m = re.fullmatch(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{2}|\d{4})", t.strip()[:10])
        if m:
            if int(m[1]) > 12:
                return True
            if int(m[2]) > 12:
                return False
    return None


def _pick(header: list[str], names: tuple[str, ...]) -> int | None:
    low = [h.strip().lower() for h in header]
    for n in names:
        if n in low:
            return low.index(n)
    return None


def _from_csv(text: str, dayfirst: bool | None) -> list[dict]:
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    rows = [r for r in csv.reader(io.StringIO(text), dialect) if any(c.strip() for c in r)]
    if len(rows) < 2:
        raise StatementError("the file has no lines")
    header = rows[0]
    di, ni = _pick(header, _DATE_COLS), _pick(header, _DESC_COLS)
    ai, debit, credit = _pick(header, _AMOUNT_COLS), _pick(header, _DEBIT_COLS), _pick(header, _CREDIT_COLS)
    if di is None or ni is None or (ai is None and debit is None):
        raise StatementError("could not find the columns: the first row needs a date, a description and an amount "
                             "(or debit and credit) heading")
    ci, ri = _pick(header, _CURRENCY_COLS), _pick(header, _REF_COLS)
    body = rows[1:]
    if len(body) > MAX_LINES:
        raise StatementError(f"more than {MAX_LINES} lines in one file; split it by month")
    if dayfirst is None:
        dayfirst = _guess_dayfirst([r[di] for r in body if len(r) > di])
    out = []
    for n, r in enumerate(body, start=2):
        if len(r) <= max(di, ni):
            raise StatementError(f"line {n} is shorter than the heading")
        try:
            if ai is not None:
                value = _amount(r[ai])
            else:
                dv = _amount(r[debit]) if r[debit].strip() else Decimal(0)
                cv = _amount(r[credit]) if credit is not None and len(r) > credit and r[credit].strip() else Decimal(0)
                value = dv - cv
            out.append({"date": _date(r[di], dayfirst).isoformat(), "description": r[ni].strip()[:200], "amount": value,
                        "currency": (r[ci].strip().upper()[:3] if ci is not None and len(r) > ci else ""),
                        "reference": (r[ri].strip()[:60] if ri is not None and len(r) > ri else "")})
        except StatementError as exc:
            raise StatementError(f"line {n}: {exc}") from None
    return out


def _from_ofx(text: str, dayfirst: bool | None) -> list[dict]:
    cur = (re.search(r"<CURDEF>\s*([A-Za-z]{3})", text) or [None, ""])[1].upper()
    out = []
    for block in re.findall(r"<STMTTRN>(.*?)(?=</STMTTRN>|<STMTTRN>|</BANKTRANLIST>|</CCSTMTTRNRS>|\Z)", text, re.S | re.I):
        def tag(name: str) -> str:
            m = re.search(rf"<{name}>\s*([^<\r\n]*)", block, re.I)
            return m.group(1).strip() if m else ""
        posted = tag("DTPOSTED")[:8]
        if not posted or not tag("TRNAMT"):
            raise StatementError("a transaction in the file has no date or amount")
        try:
            when = datetime.strptime(posted, "%Y%m%d").date()
        except ValueError:
            raise StatementError(f"not a date: {posted!r}") from None
        out.append({"date": when.isoformat(), "description": (tag("NAME") or tag("MEMO"))[:200],
                    "amount": _amount(tag("TRNAMT")), "currency": (tag("CURRENCY") or cur)[:3].upper(),
                    "reference": tag("FITID")[:60]})
        if len(out) > MAX_LINES:
            raise StatementError(f"more than {MAX_LINES} lines in one file; split it by month")
    if not out:
        raise StatementError("no transactions found in the file")
    return out


def parse(data: bytes, *, dayfirst: bool | None = None, charges_negative: bool | None = None) -> list[dict]:
    """The lines of a statement: ``date``, ``description``, ``amount`` (a charge is positive, a refund negative),
    ``currency`` and ``reference``. ``charges_negative`` says how the file signs charges; if None it is worked out from the
    file (most lines negative means charges are negative)."""
    if not data:
        raise StatementError("the file is empty")
    if len(data) > MAX_BYTES:
        raise StatementError(f"the file is larger than {MAX_BYTES // (1024 * 1024)} MB")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    lines = _from_ofx(text, dayfirst) if re.search(r"<STMTTRN>", text, re.I) else _from_csv(text, dayfirst)
    if charges_negative is None:
        nonzero = [ln["amount"] for ln in lines if ln["amount"] != 0]
        charges_negative = sum(1 for a in nonzero if a < 0) > len(nonzero) / 2
    for ln in lines:
        if charges_negative:
            ln["amount"] = -ln["amount"]
        q = ln["amount"].quantize(Decimal("0.01"))
        ln["amount"] = str(q) if q == ln["amount"] else format(ln["amount"].normalize(), "f")
    return lines


def with_ids(lines: list[dict]) -> list[dict]:
    """Give each line a stable id: the same charge always gets the same id, so a re-import recognises it. Two genuinely
    identical charges on one day (two coffees) are told apart by their order in the file."""
    seen: dict[str, int] = {}
    out = []
    for ln in lines:
        key = "|".join([ln["date"], ln["amount"], ln["currency"], normalise(ln["description"]), ln["reference"]])
        n = seen[key] = seen.get(key, 0) + 1
        out.append({**ln, "line_id": "cardline-" + hashlib.sha256(f"{key}|{n}".encode()).hexdigest()[:16]})
    return out


# ── the state of every line ──

def replay(events: list[dict]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for ev in events:
        t, p = ev["type"], ev["payload"]
        if t == "card.imported":
            for ln in p["lines"]:
                out[ln["line_id"]] = {**ln, "cardholder": p["cardholder"], "card_label": p.get("card_label", ""),
                                      "statement_id": ev["expense_id"], "imported_by": ev["actor"], "imported_at": ev["ts"],
                                      "expense_id": None, "matched_by": None, "dismissed": None}
        elif ev["expense_id"] in out:
            ln = out[ev["expense_id"]]
            if t == "card.matched":
                ln.update(expense_id=p["expense_id"], matched_by=ev["actor"], dismissed=None)
            elif t == "card.unmatched":
                ln.update(expense_id=None, matched_by=None)
            elif t == "card.dismissed":
                ln.update(dismissed={"by": ev["actor"], "note": p.get("note", "")}, expense_id=None, matched_by=None)
            elif t == "card.restored":
                ln["dismissed"] = None
    return out


def is_credit(line: dict) -> bool:
    return Decimal(line["amount"]) < 0


def _vendor_key(text: str) -> str:
    return " ".join(_NOISE.sub(" ", normalise(text)).split())


def suggest(line: dict, expenses: list[dict], taken: set[str], limit: int = 3) -> list[dict]:
    """Expenses this charge might be: same amount (to the cent), dated close enough, not already matched, ranked by how
    alike the vendor names are. ``strong`` marks a close vendor name; either way a person confirms."""
    if is_credit(line):
        return []
    posted, amount = date.fromisoformat(line["date"]), Decimal(line["amount"])
    found = []
    for e in expenses:
        if e["id"] in taken or e["status"] == "void" or e.get("mileage"):
            continue
        cur = line["currency"] or e["currency"]
        if e["currency"] != cur or Decimal(str(e["amount"])) != amount:
            continue
        on = e["date"] if isinstance(e["date"], date) else date.fromisoformat(str(e["date"])[:10])
        if not (on - timedelta(days=DATE_BEFORE) <= posted <= on + timedelta(days=DATE_AFTER)):
            continue
        score = similarity(_vendor_key(line["description"]), _vendor_key(e.get("vendor") or ""))
        a, b = _vendor_key(line["description"]), _vendor_key(e.get("vendor") or "")
        if a and b and (a in b or b in a):
            score = max(score, 0.8)  # "BLUE BOTTLE COFFEE 4417" against "Blue Bottle"
        found.append({"expense_id": e["id"], "vendor": e.get("vendor") or "", "date": str(on), "score": round(score, 2),
                      "strong": score >= STRONG})
    return sorted(found, key=lambda s: (-s["score"], s["date"]))[:limit]


def present(line: dict, by_id: dict[str, dict], candidates: list[dict], taken: set[str]) -> dict:
    """One line as a person sees it: its state, the expense it is matched to, suggestions, and whether a receipt is missing.

    ``candidates`` are the expenses *this viewer may read* that belong to the cardholder, so a suggestion never names an
    expense the viewer could not otherwise see (a private draft, say).
    """
    matched = by_id.get(line["expense_id"]) if line["expense_id"] else None
    out = {k: line[k] for k in ("line_id", "date", "description", "amount", "currency", "reference", "cardholder", "card_label",
                                "statement_id", "expense_id", "matched_by", "dismissed")}
    out["suggestions"] = []
    if line["dismissed"]:
        out["state"], out["missing_receipt"] = "dismissed", False
    elif line["expense_id"]:
        out["state"] = "matched"
        out["match"] = None if matched is None else {
            "id": matched["id"], "vendor": matched.get("vendor") or "", "status": matched["status"],
            "has_receipt": bool(matched.get("receipt_sha256")),
            "amount_differs": Decimal(str(matched["amount"])) != Decimal(line["amount"])
            or bool(line["currency"] and line["currency"] != matched["currency"])}
        out["missing_receipt"] = matched is not None and not matched.get("receipt_sha256")
    elif is_credit(line):
        out["state"], out["missing_receipt"] = "credit", False
    else:
        out["suggestions"] = suggest(line, candidates, taken)
        out["state"] = "suggested" if out["suggestions"] else "unmatched"
        out["missing_receipt"] = True  # a charge with no expense at all has no receipt either
    return out
