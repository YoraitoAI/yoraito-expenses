from datetime import date
from decimal import Decimal as D

import pytest

from yoraito_expenses.ocr.amounts import amounts_in, parse_number
from yoraito_expenses.ocr.fields import extract
from yoraito_expenses.ocr.reconcile import HIGH, LOW, MEDIUM, reconcile
from yoraito_expenses.ocr.types import Line, merge_rows

TODAY = date(2026, 11, 21)


def lines(*texts):
    return [Line(t) for t in texts]


@pytest.mark.parametrize("token,expected", [
    ("45.000", D("45000")), ("45,000", D("45000")), ("1.591.600", D("1591600")), ("1,234,567", D("1234567")),
    ("1,234.56", D("1234.56")), ("1.234,56", D("1234.56")), ("12.50", D("12.50")), ("0.500", D("0.500")),
    ("8", D("8")), ("100", D("100")),
])
def test_parse_number(token, expected):
    assert parse_number(token) == expected


def test_parse_number_rejects_absurd_length():
    assert parse_number("1" * 20) is None


def test_amounts_in_line():
    assert amounts_in("Latte x2  4.50  9.00") == [D("2"), D("4.50"), D("9.00")]


def test_total_not_confused_with_subtotal_or_cash_or_change():
    ex = extract(lines("CAFE", "Subtotal 8.25", "Tax 0.66", "TOTAL 8.91", "Cash 20.00", "Change 11.09"), TODAY)
    assert ex.top("total").value == D("8.91")
    assert ex.top("subtotal").value == D("8.25")
    assert ex.top("tax").value == D("0.66")


def test_total_on_next_line_when_columns_split():
    ex = extract(lines("GRAND TOTAL", "45,000"), TODAY)
    assert ex.top("total").value == D("45000")


def test_dates():
    iso = lambda s: extract(lines(s), TODAY).top("date")  # noqa: E731
    assert iso("2026-11-14").value == "2026-11-14"
    assert iso("14 Nov 2026").value == "2026-11-14"
    assert iso("Nov 14, 2026").value == "2026-11-14"
    assert iso("25/12/2025").value == "2025-12-25" and not iso("25/12/2025").ambiguous
    assert iso("03/04/2026").ambiguous  # day/month order cannot be known
    assert iso("2099-01-01") is None  # future dates are rejected


def test_currency_code_beats_symbol():
    assert extract(lines("Total $10 USD"), TODAY).top("currency").value == "USD"
    assert extract(lines("Total Rp45.000"), TODAY).top("currency").value == "IDR"


def test_vendor_skips_phone_and_receipt_words():
    ex = extract(lines("RECEIPT", "Tel 555-0100", "BLUE BOTTLE CAFE", "12 Main St"), TODAY)
    assert ex.top("vendor").value == "BLUE BOTTLE CAFE"


def test_merge_rows_joins_label_and_price():
    items = [Line("TOTAL", 90, (10, 100, 80, 120)), Line("8.91", 95, (300, 102, 360, 122)),
             Line("Thanks", 90, (10, 200, 90, 220))]
    assert [l.text for l in merge_rows(items)] == ["TOTAL 8.91", "Thanks"]


def _ex(*texts):
    return extract(lines(*texts), TODAY)


def test_arithmetic_beats_a_misread_total():
    good = _ex("Subtotal 8.25", "Tax 0.66", "TOTAL 8.91")
    bad = _ex("Subtotal 8.25", "Tax 0.66", "TOTAL 8.97")  # one engine misread the last digit
    out = reconcile({"a": good, "b": bad})
    assert out["total"].value == D("8.91") and out["total"].confidence == HIGH
    assert "subtotal + tax" in out["total"].checks[0]


def test_misread_component_is_resolved_by_the_balance():
    # Tesseract read 0.66 as "@.66"; the other engine read it right.
    out = reconcile({"a": _ex("Subtotal 8.25", "Tax @.66", "TOTAL 8.91"), "b": _ex("Subtotal 8.25", "Tax 0.66", "TOTAL 8.91")})
    assert out["tax"].value == D("0.66") and "66" in [str(x) for x in out["tax"].alternatives]


def test_disagreement_without_a_check_is_not_high():
    out = reconcile({"a": _ex("TOTAL 10.00"), "b": _ex("TOTAL 18.00")})
    assert out["total"].confidence != HIGH


def test_single_engine_is_never_high_without_arithmetic():
    out = reconcile({"a": _ex("TOTAL 10.00")})
    assert out["total"].confidence in (MEDIUM, LOW) and out["total"].confidence != HIGH


def test_ambiguous_date_is_capped_at_medium():
    out = reconcile({"a": _ex("03/04/2026"), "b": _ex("03/04/2026")})
    assert out["date"].confidence == MEDIUM and "ambiguous" in out["date"].note


def test_nothing_found_is_low_and_explicit():
    out = reconcile({"a": _ex("hello world")})
    assert out["currency"].value is None and out["currency"].confidence == LOW


def test_trivial_balance_is_not_strong_evidence():
    # Both engines misread the same line as the total; "total == subtotal" must not make it high confidence
    # unless every engine agrees on it, and a lone engine stays at medium.
    out = reconcile({"a": _ex("Subtotal 50.00", "TOTAL 50.00")})
    assert out["total"].confidence == MEDIUM
    assert "weak evidence" in out["total"].checks[0]


def test_tie_goes_to_the_stronger_engine():
    out = reconcile({"tesseract": _ex("TOTAL 18.00"), "rapidocr": _ex("TOTAL 10.00")})
    assert out["total"].value == D("10.00")
    assert out["total"].confidence != HIGH


def test_total_below_subtotal_without_discount_is_not_trusted():
    out = reconcile({"rapidocr": _ex("Subtotal 100.00", "TOTAL 10.00")})
    assert out["total"].confidence == LOW
    assert any("below the subtotal" in c for c in out["total"].checks)


def test_a_discount_makes_a_lower_total_plausible():
    out = reconcile({"rapidocr": _ex("Subtotal 100.00", "Discount 10.00", "TOTAL 90.00")})
    assert out["total"].value == D("90.00") and out["total"].confidence == HIGH


def test_quantity_and_cash_lines_are_not_totals():
    ex = _ex("Nasi Goreng 5.000", "Total quantity 3", "CASH 50,000", "Change 3,000")
    assert ex.top("total").value == D("5000")  # only the item amount is left for the weak fallback
    assert ex.top("total").score < 1
