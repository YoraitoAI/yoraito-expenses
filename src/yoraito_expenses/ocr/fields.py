"""Deterministic field extraction from OCR text.

Pure rules, no model: the same text always gives the same candidates. Each field is a *list* of candidates with a
score, because the ensemble needs the alternatives to reconcile engines, not just a single guess.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from .amounts import amounts_in, last_amount
from .types import Line


@dataclass
class Candidate:
    value: object  # Decimal for amounts, ISO date text, vendor or currency text
    score: float
    line_no: int
    raw: str = ""
    ambiguous: bool = False


@dataclass
class Extraction:
    total: list[Candidate] = field(default_factory=list)
    subtotal: list[Candidate] = field(default_factory=list)
    tax: list[Candidate] = field(default_factory=list)
    service: list[Candidate] = field(default_factory=list)
    discount: list[Candidate] = field(default_factory=list)
    date: list[Candidate] = field(default_factory=list)
    vendor: list[Candidate] = field(default_factory=list)
    currency: list[Candidate] = field(default_factory=list)

    def top(self, name: str) -> Candidate | None:
        cands = getattr(self, name)
        return cands[0] if cands else None


_SUBTOTAL = re.compile(r"sub\s*[-.]?\s*total|subtotal", re.I)
_NOT_TOTAL = re.compile(r"change|kembali|cash|tunai|tendered|\bqty\b|items?\b|\bpcs\b|disc|diskon|tax|pajak|"
                        r"service|servis|card|debit|credit|\bpoint|quantity|\bpay\b|guest|\bpax\b|voucher|kupon|coupon",
                        re.I)
_TOTAL = [(re.compile(r"grand\s*total|total\s*(?:due|amount|payable|bayar|pembayaran)|amount\s*due|balance\s*due", re.I), 3.0),
          (re.compile(r"\btotal\b|jumlah|\bttl\b", re.I), 2.0)]
_TAX = re.compile(r"\b(?:tax|vat|gst|ppn|pb1|pajak|ppnbm)\b", re.I)
_SERVICE = re.compile(r"service\s*(?:charge)?|servis|\bsvc\b", re.I)
_DISCOUNT = re.compile(r"discount|disc\b|diskon|potongan", re.I)


def _amount_after(lines: list[str], i: int) -> tuple[Decimal | None, str]:
    """The amount on line ``i`` (rightmost), else the first one on the next line (OCR split the columns)."""
    value = last_amount(lines[i])
    if value is not None and not re.fullmatch(r"\W*\d{1,2}\s*%\W*", lines[i].split()[-1] if lines[i].split() else ""):
        return value, lines[i]
    if i + 1 < len(lines):
        nxt = amounts_in(lines[i + 1])
        if nxt and not re.search(r"[A-Za-z]{3,}", lines[i + 1]):
            return nxt[0], lines[i + 1]
    return None, lines[i]


def _amount_fields(texts: list[str], ex: Extraction) -> None:
    for i, text in enumerate(texts):
        if _SUBTOTAL.search(text):
            value, raw = _amount_after(texts, i)
            if value is not None:
                ex.subtotal.append(Candidate(value, 2.0, i, raw))
            continue
        if _TAX.search(text):
            value, raw = _amount_after(texts, i)
            if value is not None:
                ex.tax.append(Candidate(value, 2.0, i, raw))
            continue
        if _SERVICE.search(text):
            value, raw = _amount_after(texts, i)
            if value is not None:
                ex.service.append(Candidate(value, 2.0, i, raw))
            continue
        if _DISCOUNT.search(text):
            value, raw = _amount_after(texts, i)
            if value is not None:
                ex.discount.append(Candidate(abs(value), 2.0, i, raw))
            continue
        if _NOT_TOTAL.search(text):
            continue
        for pattern, score in _TOTAL:
            if pattern.search(text):
                value, raw = _amount_after(texts, i)
                if value is not None and value > 0:
                    ex.total.append(Candidate(value, score, i, raw))
                break
    # Later lines win ties (the total is at the bottom); keyword strength comes first.
    for name in ("total", "subtotal", "tax", "service", "discount"):
        getattr(ex, name).sort(key=lambda c: (-c.score, -c.line_no))
    if not ex.total:  # weak fallback: the largest amount on a line that is not cash, change, tax, a count...
        biggest = [(max(amounts_in(x), default=Decimal(0)), i, x) for i, x in enumerate(texts)
                   if not (_NOT_TOTAL.search(x) or _SUBTOTAL.search(x) or _TAX.search(x))]
        value, i, raw = max(biggest, key=lambda b: b[0], default=(Decimal(0), 0, ""))
        if value > 0:
            ex.total.append(Candidate(value, 0.5, i, raw))


_MONTHS = {m: n for n, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
_YMD = re.compile(r"(?<!\d)((?:19|20)\d{2})[-/.](\d{1,2})[-/.](\d{1,2})(?!\d)")
_DMY = re.compile(r"(?<!\d)(\d{1,2})[-/.](\d{1,2})[-/.](\d{4}|\d{2})(?!\d)")
_DMONY = re.compile(r"(?<!\d)(\d{1,2})[\s-]*([A-Za-z]{3})[a-z]*\.?,?[\s-]*(\d{4}|\d{2})(?!\d)")
_MONDY = re.compile(r"\b([A-Za-z]{3})[a-z]*\.?\s+(\d{1,2}),?\s+(\d{4})(?!\d)")


def _valid(y: int, m: int, d: int, today: date) -> str | None:
    if y < 100:
        y += 2000
    try:
        day = date(y, m, d)
    except ValueError:
        return None
    return day.isoformat() if date(2000, 1, 1) <= day <= today else None


def _date_fields(texts: list[str], ex: Extraction, today: date) -> None:
    for i, text in enumerate(texts):
        for m in _YMD.finditer(text):
            iso = _valid(int(m[1]), int(m[2]), int(m[3]), today)
            if iso:
                ex.date.append(Candidate(iso, 3.0, i, m.group()))
        for m in _DMY.finditer(text):
            a, b, y = int(m[1]), int(m[2]), int(m[3])
            dmy, mdy = _valid(y, b, a, today), _valid(y, a, b, today)
            if dmy and mdy and dmy != mdy:  # genuinely ambiguous: day-first is the default, flagged for the user
                ex.date.append(Candidate(dmy, 2.0, i, m.group(), ambiguous=True))
            elif dmy or mdy:
                ex.date.append(Candidate(dmy or mdy, 2.5, i, m.group()))
        for m in _DMONY.finditer(text):
            mon = _MONTHS.get(m[2].lower())
            iso = mon and _valid(int(m[3]), mon, int(m[1]), today)
            if iso:
                ex.date.append(Candidate(iso, 3.0, i, m.group()))
        for m in _MONDY.finditer(text):
            mon = _MONTHS.get(m[1].lower())
            iso = mon and _valid(int(m[3]), mon, int(m[2]), today)
            if iso:
                ex.date.append(Candidate(iso, 3.0, i, m.group()))
    ex.date.sort(key=lambda c: (-c.score, c.line_no))


_CODES = re.compile(r"\b(USD|EUR|GBP|INR|IDR|MYR|SGD|AUD|CAD|JPY|CNY|CHF|AED|NZD|HKD|THB|PHP)\b")
_SYMBOLS = [(re.compile(r"\bRp\.?\s?\d", re.I), "IDR"), (re.compile(r"\bRM\s?\d"), "MYR"), ("€", "EUR"), ("£", "GBP"),
            ("₹", "INR"), ("¥", "JPY"), ("$", "USD")]


def _currency_fields(texts: list[str], ex: Extraction) -> None:
    blob = "\n".join(texts)
    for m in _CODES.finditer(blob):
        ex.currency.append(Candidate(m.group(1), 3.0, 0, m.group()))
    for pattern, code in _SYMBOLS:
        hit = pattern.search(blob) if hasattr(pattern, "search") else (pattern in blob)
        if hit:
            ex.currency.append(Candidate(code, 1.5 if code == "USD" else 2.0, 0, str(pattern)))
    ex.currency.sort(key=lambda c: -c.score)


_NOT_VENDOR = re.compile(r"receipt|invoice|tax|tel|phone|www\.|http|@|table|order|cashier|kasir|bill|no\.?\s*\d", re.I)


def _vendor_fields(texts: list[str], ex: Extraction) -> None:
    for i, text in enumerate(texts[:6]):
        clean = re.sub(r"\s+", " ", text).strip(" -*_=.,:")
        letters = sum(c.isalpha() for c in clean)
        if letters >= 3 and letters >= 0.6 * len(clean.replace(" ", "")) and not _NOT_VENDOR.search(clean):
            ex.vendor.append(Candidate(clean, 3.0 - 0.3 * i, i, text))


def extract(lines: list[Line], today: date | None = None) -> Extraction:
    texts = [l.text for l in lines if l.text.strip()]
    ex = Extraction()
    _amount_fields(texts, ex)
    _date_fields(texts, ex, today or date.today())
    _currency_fields(texts, ex)
    _vendor_fields(texts, ex)
    return ex
