"""What OCR read from real receipts (freely licensed photos and scans from Wikimedia Commons), and what we make of it.

The fixture holds the text each engine produced, not the images, so these tests are quick and exact. Receipts: L'Oro Di Napoli
(a restaurant, CC0), Love's (fuel, public domain), 99 Cents Only (a till roll, CC BY-SA), Arco and Shell (fuel, public domain),
Columbia (an old multi-part form, CC BY-SA) and Harpoon Harry's (a skewed photo, CC BY).
"""

import json
from datetime import date
from decimal import Decimal as D
from pathlib import Path

import pytest

from yoraito_expenses.ocr.fields import extract, is_american
from yoraito_expenses.ocr.pipeline import analyse
from yoraito_expenses.ocr.reconcile import HIGH, MEDIUM, reconcile
from yoraito_expenses.ocr.types import EngineResult, Line

TODAY = date(2026, 11, 25)
LINES = json.loads((Path(__file__).parent / "data" / "real_receipt_lines.json").read_text(encoding="utf-8"))


def read(name):
    results = {e: EngineResult(e, [Line(t) for t in texts]) for e, texts in LINES[name].items()}
    return analyse(results, TODAY)[1]


def lines(*texts):
    return [Line(t) for t in texts]


# ── the real receipts ───────────────────────────────────────────────────────────────────────────────────────────

def test_a_restaurant_receipt_is_read_in_full_and_the_american_date_is_the_fourth_of_january():
    d = read("lorodinapoli")
    assert (d["total"].value, d["subtotal"].value, d["tax"].value) == (D("52.45"), D("48.00"), D("4.45"))
    assert d["total"].confidence == HIGH and d["currency"].value == "USD"
    assert d["date"].value == "2025-01-04" and d["date"].confidence == MEDIUM  # still flagged: the person confirms the date
    assert "other reading is 2025-04-01" in d["date"].note
    assert d["vendor"].value == "L'Oro Di Napoli"  # the better engine's spelling, not the other engine's noise


def test_a_fuel_receipt_with_no_total_label_finds_the_amount_not_the_ticket_number():
    d = read("loves")
    assert d["total"].value == D("47.26")  # not the ticket number 55687, and not 13.132 gallons read as thirteen thousand
    assert d["total"].confidence != HIGH and any("no 'total' label" in c for c in d["total"].checks)
    assert d["date"].value == "2011-12-31" and d["currency"].value == "USD" and d["vendor"].value == "Loves"


def test_a_till_roll_is_read_in_full():
    d = read("ninetynine")
    assert (d["total"].value, d["subtotal"].value, d["tax"].value) == (D("23.17"), D("22.50"), D("0.67"))
    assert d["date"].value == "2021-08-18" and d["currency"].value == "USD"


def test_two_more_fuel_receipts():
    arco, shell = read("arco"), read("shell")
    assert (arco["total"].value, arco["date"].value, arco["currency"].value) == (D("26.54"), "2003-09-16", "USD")
    assert (shell["total"].value, shell["date"].value) == (D("20.87"), "2007-02-18")
    assert shell["currency"].value == "USD"  # a stray yen sign in the noise is not a currency


def test_an_old_multi_part_form_still_gives_its_total_but_not_with_confidence():
    d = read("columbia")
    assert d["total"].value == D("77.95") and d["total"].confidence != HIGH


def test_a_skewed_photo_is_never_confidently_wrong():
    d = read("harpoon")
    assert d["total"].confidence != HIGH  # the real total is 13.92; the engines cannot agree, and say so


# ── the rules behind them ───────────────────────────────────────────────────────────────────────────────────────

def test_an_american_address_makes_month_first_the_likelier_reading_and_says_what_the_other_is():
    us = extract(lines("Santa Rosa, CA 95404", "Ordered: 1/4/25 12:12 PM"), TODAY).top("date")
    assert (us.value, us.alt, us.ambiguous) == ("2025-01-04", "2025-04-01", True)
    elsewhere = extract(lines("Jakarta", "Ordered: 1/4/25 12:12 PM"), TODAY).top("date")
    assert (elsewhere.value, elsewhere.alt) == ("2025-04-01", "2025-01-04")  # day-first stays the default


def test_a_bare_dollar_sign_does_not_make_a_receipt_american():
    assert not is_american(["Total $10.00", "1/4/25"]) and not is_american(["Sydney NSW 2000"])
    assert is_american(["Santa Rosa, CA 95404"]) and is_american(["Total 10.00 USD"]) and is_american(["Reno NV 89501-1234"])


def test_one_engine_seeing_the_zip_code_decides_for_both():
    seen = EngineResult("rapidocr", lines("Santa Rosa, CA 95404", "1/4/25"))
    missed = EngineResult("tesseract", lines("S nta R sa", "1/4/25"))
    decision = analyse({"rapidocr": seen, "tesseract": missed}, TODAY)[1]["date"]
    assert decision.value == "2025-01-04" and decision.confidence == MEDIUM


def test_the_fallback_total_skips_identifiers_and_quantities_when_money_is_written_with_cents():
    ex = extract(lines("Welcome To Loves#207", "Pump Gallons Price", "09 13.132 $ 3.599", "Unleaded $ 47.26", "Ticket: 55687"), TODAY)
    assert ex.top("total").value == D("47.26") and ex.top("total").score < 1


def test_receipts_without_cents_still_use_thousands_separators():
    ex = extract(lines("WARUNG MAKAN", "Nasi goreng 45.000", "Es teh 15.000", "60.000"), TODAY)
    assert ex.top("total").value == D("60000")


def test_a_number_on_an_identifier_line_is_not_a_total():
    ex = extract(lines("Shop", "Invoice # 938870", "Auth # 123456", "Sequence# 396", "Latte 4.50"), TODAY)
    assert ex.top("total").value == D("4.50")


def test_a_currency_symbol_counts_only_next_to_a_digit():
    assert extract(lines("¥ ", "TOTAL 10.00"), TODAY).top("currency") is None
    assert extract(lines("TOTAL ¥1200"), TODAY).top("currency").value == "JPY"
    assert extract(lines("Reno, NV 89501", "¥", "Total 20.87"), TODAY).top("currency").value == "USD"


def test_vendor_names_lose_greetings_store_numbers_and_stray_marks():
    top = lambda t: extract(lines(t, "Total 5.00"), TODAY).top("vendor").value  # noqa: E731
    assert top("WelcomeToLoves#207") == "Loves" and top("Welcome To Shell #12") == "Shell"
    assert top("Thank you for shopping at Acme Mart") == "Acme Mart"
    assert top("L\ufffdOro Di Napoli") == "L'Oro Di Napoli" and top("; PSI #3076") == "PSI"


def test_a_total_nobody_labelled_is_never_called_high_even_when_both_engines_agree():
    one = {e: extract(lines("Shop", "Unleaded $ 47.26"), TODAY) for e in ("rapidocr", "tesseract")}
    d = reconcile(one)["total"]
    assert d.value == D("47.26") and d.confidence == MEDIUM and any("no 'total' label" in c for c in d.checks)


def test_a_labelled_total_that_balances_is_still_high():
    both = {e: extract(lines("Cafe", "Subtotal 8.25", "Tax 0.66", "TOTAL 8.91"), TODAY) for e in ("rapidocr", "tesseract")}
    assert reconcile(both)["total"].confidence == HIGH


def test_when_engines_disagree_on_a_name_the_better_engine_is_shown():
    good, noisy = extract(lines("L'Oro Di Napoli", "Total 5.00"), TODAY), extract(lines("L'Oro Di Napoli P", "Total 5.00"), TODAY)
    for order in ({"tesseract": noisy, "rapidocr": good}, {"rapidocr": good, "tesseract": noisy}):
        assert reconcile(order)["vendor"].value == "L'Oro Di Napoli"


def test_an_invoice_number_is_not_the_total_even_when_the_receipt_has_no_cents():
    ex = extract(lines("Warung Makan", "Invoice # 938870", "Nasi goreng 45.000"), TODAY)
    assert ex.top("total").value == D("45000")
