from decimal import Decimal as D

import pytest

from yoraito_expenses.money import allocate, convert, round_money


def test_bankers_rounding():
    assert round_money(D("2.675"), "USD") == D("2.68")  # half to even
    assert round_money(D("2.665"), "USD") == D("2.66")


def test_zero_decimal_currency():
    assert round_money(D("1234.5"), "JPY") == D("1234")


def test_allocate_always_sums_to_total():
    parts = allocate(D("100.00"), [D(1), D(1), D(1)], "USD")
    assert sum(parts) == D("100.00")
    assert sorted(parts) == [D("33.33"), D("33.33"), D("33.34")]


@pytest.mark.parametrize("total,weights", [("0.01", [1, 1]), ("999.99", [3, 5, 7]), ("10", [1, 2, 4, 8])])
def test_allocate_exact(total, weights):
    assert sum(allocate(D(total), [D(w) for w in weights], "USD")) == D(total)


def test_allocate_rejects_bad_weights():
    with pytest.raises(ValueError):
        allocate(D("10"), [D(0), D(0)], "USD")


def test_convert_requires_positive_rate():
    with pytest.raises(ValueError):
        convert(D("10"), D("0"), "USD")
    assert convert(D("100"), D("1.0825"), "USD") == D("108.25")
