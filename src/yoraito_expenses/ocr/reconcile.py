"""Reconcile several engines' readings of one receipt.

Engines vote, but votes are not the whole story: a candidate total that equals ``subtotal + tax + service -
discount`` (with the parts read by *any* engine) is far more likely right than one that merely got more votes,
because the chance of garbage balancing to the cent is tiny. That arithmetic check is the tiebreaker.

The output is a *suggestion* with a confidence and its evidence. Nothing here is auto-accepted: the person
submitting the expense confirms every field.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from difflib import SequenceMatcher

from .fields import Candidate, Extraction

HIGH, MEDIUM, LOW = "high", "medium", "low"


@dataclass
class Decision:
    value: object | None
    confidence: str
    agreed_by: list[str] = field(default_factory=list)
    alternatives: list[object] = field(default_factory=list)
    checks: list[str] = field(default_factory=list)
    note: str = ""

    def to_dict(self) -> dict:
        def j(v):
            return str(v) if isinstance(v, Decimal) else v
        return {"value": j(self.value), "confidence": self.confidence, "agreed_by": self.agreed_by,
                "alternatives": [j(a) for a in self.alternatives], "checks": self.checks, "note": self.note}


def _pool(extractions: dict[str, Extraction], name: str) -> set[Decimal]:
    return {c.value for ex in extractions.values() for c in getattr(ex, name)[:2]}


# How far to trust each engine when two disagree and no arithmetic settles it. Measured, not guessed: on the
# CORD-v2 test split (100 receipts, 2026-11-21) RapidOCR read the right total 76% of the time and Tesseract 30%.
# Re-measure with `yoraito-expenses ocr-eval` (added in a later PR of this series, with the full results in
# docs/ocr-benchmark.md) whenever engines or their settings change.
ENGINE_WEIGHT = {"rapidocr": 1.3, "tesseract": 0.7}


def balance_parts(total: Decimal, extractions: dict[str, Extraction]) -> dict | None:
    """The parts (read by any engine) that make ``total`` balance, or ``None``.

    Returns the subtotal, tax, service and discount used and a readable formula. A match that needs a tax,
    service or discount line is preferred; ``total == subtotal`` alone is returned only if nothing else fits,
    and marked ``trivial``, because two engines misreading the same line would "balance" it.
    """
    subs, taxes = _pool(extractions, "subtotal"), _pool(extractions, "tax") | {Decimal(0)}
    services, discounts = _pool(extractions, "service") | {Decimal(0)}, _pool(extractions, "discount") | {Decimal(0)}
    trivial = None
    for s in sorted(subs, reverse=True):
        for t in sorted(taxes):
            for v in sorted(services):
                for d in sorted(discounts):
                    if s + t + v - d != total:
                        continue
                    formula = "subtotal" + (" + tax" if t else "") + (" + service" if v else "") + (
                        " - discount" if d else "")
                    found = {"subtotal": s, "tax": t, "service": v, "discount": d, "formula": formula,
                             "trivial": not (t or v or d)}
                    if not found["trivial"]:
                        return found
                    trivial = trivial or found
    return trivial


def balances(total: Decimal, extractions: dict[str, Extraction]) -> str | None:
    parts = balance_parts(total, extractions)
    return parts["formula"] if parts else None


def _amount_decision(name: str, extractions: dict[str, Extraction], anchor: dict | None = None,
                     weights: dict[str, float] | None = None) -> Decision:
    weights = ENGINE_WEIGHT if weights is None else weights
    tops = {eng: ex.top(name) for eng, ex in extractions.items() if ex.top(name)}
    if not tops:
        return Decision(None, LOW, note=f"no {name} found by any engine")
    votes: dict[Decimal, list[str]] = {}
    for eng, cand in tops.items():
        votes.setdefault(cand.value, []).append(eng)
    for ex in extractions.values():  # runners-up count as alternatives, not votes
        for c in getattr(ex, name)[1:3]:
            votes.setdefault(c.value, [])
    keyword: dict[Decimal, float] = {}  # strongest keyword score any engine gave each value
    for ex in extractions.values():
        for c in getattr(ex, name):
            keyword[c.value] = max(keyword.get(c.value, 0.0), c.score)
    subtotals, discounts = _pool(extractions, "subtotal"), _pool(extractions, "discount")
    scored = []
    for value, engines in votes.items():
        strong = trivial = False
        formula = ""
        if name == "total":
            parts = balance_parts(value, extractions)
            if parts:
                strong, trivial, formula = not parts["trivial"], parts["trivial"], parts["formula"]
        elif anchor and not anchor["trivial"] and value == anchor.get(name) and value != 0:
            strong, formula = True, f"part of the balance for the chosen total ({anchor['formula']})"
        # A total below the subtotal is only believable if some discount was read.
        implausible = name == "total" and bool(subtotals) and not discounts and value < max(subtotals)
        score = (2 * sum(weights.get(e, 1.0) for e in engines) + keyword[value] / 3
                 + (3 if strong else 1 if trivial else 0) - (2 if implausible else 0))
        scored.append((score, value, engines, strong, trivial, formula, implausible))
    scored.sort(key=lambda s: -s[0])
    _, value, engines, strong, trivial, formula, implausible = scored[0]
    n = len(extractions)
    if strong or (n >= 2 and len(engines) == n and not implausible):
        confidence = HIGH
    elif (len(engines) >= 2 or trivial or (n == 1 and keyword[value] >= 3)) and not implausible:
        confidence = MEDIUM
    else:
        confidence = LOW
    guessed = name == "total" and not strong and keyword[value] < 1.0
    if guessed and confidence == HIGH:  # no label pointed at it: never "high", however many engines agree on the same number
        confidence = MEDIUM
    if strong or trivial:
        checks = [f"balances: {formula}" if name == "total" else formula]
        if trivial:
            checks[0] += " (only the subtotal: weak evidence)"
    else:
        checks = ["no arithmetic check available"] if name == "total" else []
    if implausible:
        checks.append("total is below the subtotal and no discount was read")
    if guessed:
        checks.append("no 'total' label was found: this is the largest amount that looks like money")
    return Decision(value, confidence, engines, [s[1] for s in scored[1:]], checks)


def _norm(text: str) -> str:
    return "".join(c for c in str(text).casefold() if c.isalnum())


def _text_decision(name: str, extractions: dict[str, Extraction], fuzzy: float = 0.9) -> Decision:
    tops = {eng: ex.top(name) for eng, ex in extractions.items() if ex.top(name)}
    if not tops:
        return Decision(None, LOW, note=f"no {name} found by any engine")
    groups: list[tuple[str, list[str], Candidate]] = []
    for eng, cand in tops.items():
        for key, engines, _ in groups:
            if SequenceMatcher(None, key, _norm(cand.value)).ratio() >= fuzzy:
                engines.append(eng)
                break
        else:
            groups.append((_norm(cand.value), [eng], cand))
    # Within a group the reading of the engine we trust most is the one shown.
    for g in groups:
        g_best = max(((e, tops[e]) for e in g[1]), key=lambda pair: ENGINE_WEIGHT.get(pair[0], 1.0))[1]
        groups[groups.index(g)] = (g[0], g[1], g_best)
    groups.sort(key=lambda g: (-len(g[1]), -sum(ENGINE_WEIGHT.get(e, 1.0) for e in g[1]), -g[2].score))
    _, engines, best = groups[0]
    n = len(extractions)
    confidence = HIGH if n >= 2 and len(engines) == n else MEDIUM if len(engines) >= 2 else LOW
    note = ""
    if getattr(best, "ambiguous", False):
        other = getattr(best, "alt", None)
        note = "day/month order is ambiguous on the receipt" + (f": read as {best.value}, the other reading is {other}" if other else "")
    if note and confidence == HIGH:
        confidence = MEDIUM
    return Decision(best.value, confidence, engines, [g[2].value for g in groups[1:]], note=note)


def reconcile(extractions: dict[str, Extraction]) -> dict[str, Decision]:
    """One :class:`Decision` per field. ``extractions`` maps engine name to what it read."""
    out = {"total": _amount_decision("total", extractions)}
    total = out["total"].value
    anchor = balance_parts(total, extractions) if isinstance(total, Decimal) else None
    for name in ("subtotal", "tax"):
        out[name] = _amount_decision(name, extractions, anchor)
    out["date"] = _text_decision("date", extractions)
    out["vendor"] = _text_decision("vendor", extractions)
    out["currency"] = _text_decision("currency", extractions, fuzzy=1.0)
    return out
