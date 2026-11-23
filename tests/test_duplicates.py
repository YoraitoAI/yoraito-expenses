from datetime import date
from decimal import Decimal as D

from conftest import ALICE, BOB

from yoraito_expenses.duplicates import find_duplicates, similar_vendor

D0 = date(2026, 11, 10)


def exp(id="a", vendor="Blue Bottle Cafe", amount="8.91", currency="USD", day=D0, sha=None, status="draft"):
    return {"id": id, "vendor": vendor, "amount": D(amount), "currency": currency, "date": day,
            "receipt_sha256": sha, "status": status}


def test_same_receipt_file_is_the_strongest_match():
    out = find_duplicates(exp("new", sha="ab" * 32, vendor="Other", amount="1"), [exp("old", sha="ab" * 32)])
    assert [(m.expense_id, m.kind) for m in out] == [("old", "same_receipt")]


def test_same_vendor_amount_and_day():
    out = find_duplicates(exp("new"), [exp("old", vendor="BLUE BOTTLE CAFE.")])
    assert out[0].kind == "same_details"


def test_near_dates_are_weaker_and_far_dates_are_not_matches():
    near = find_duplicates(exp("new"), [exp("old", day=date(2026, 11, 12))])
    assert near[0].kind == "near_details" and "2 days" in near[0].reason
    assert find_duplicates(exp("new"), [exp("old", day=date(2026, 11, 20))]) == []


def test_different_amount_currency_or_vendor_is_not_a_duplicate():
    assert find_duplicates(exp("new"), [exp("a", amount="8.92")]) == []
    assert find_duplicates(exp("new"), [exp("b", currency="EUR")]) == []
    assert find_duplicates(exp("new"), [exp("c", vendor="Starbucks")]) == []


def test_void_expenses_and_the_expense_itself_are_ignored():
    assert find_duplicates(exp("new"), [exp("v", status="void"), exp("new")], exclude_id="new") == []


def test_results_are_ordered_strongest_first():
    existing = [exp("near", day=date(2026, 11, 11)), exp("same", sha=None), exp("file", sha="cd" * 32, amount="1")]
    out = find_duplicates(exp("new", sha="cd" * 32), existing)
    assert [m.kind for m in out] == ["same_receipt", "same_details", "near_details"]


def test_vendor_similarity_tolerates_ocr_noise_but_not_other_names():
    assert similar_vendor("BLUE BOTTLE CAFE", "Blue Bottle Cafe")
    assert similar_vendor("BLUE B0TTLE CAFE", "Blue Bottle Cafe")
    assert not similar_vendor("Blue Bottle Cafe", "Peets Coffee")
    assert not similar_vendor("", "Blue Bottle Cafe")


def test_submit_flags_a_possible_duplicate_but_does_not_block(svc):
    first = svc.create(ALICE, "40", "USD", "Cafe Nero", D0, receipt_sha256="ab" * 32)["id"]
    svc.submit(ALICE, first)
    second = svc.create(ALICE, "40", "USD", "Cafe Nero", D0)["id"]
    sub = svc.submit(ALICE, second)
    assert sub["status"] == "submitted"
    assert any("possible duplicate" in f for f in sub["flags"])
    assert sub["duplicates"][0]["expense_id"] == first
    svc.approve(BOB, second)  # still approvable: a person decides
