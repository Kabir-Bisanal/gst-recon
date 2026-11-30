from decimal import Decimal

import pytest

from gstrecon.money import format_inr, percent_of, to_paise, to_rupees_str


@pytest.mark.parametrize("text, paise", [
    ("118000.50", 11800050),
    ("1,18,000.50", 11800050),
    ("₹ 99.995", 10000),      # half-up at the paisa
    ("0.004", 0),
    ("-12.30", -1230),
    ("7", 700),
])
def test_to_paise_from_strings(text, paise):
    assert to_paise(text) == paise


def test_to_paise_rejects_float():
    with pytest.raises(TypeError):
        to_paise(0.1)


def test_to_paise_int_is_rupees_and_decimal_is_exact():
    assert to_paise(5) == 500
    assert to_paise(Decimal("0.1") + Decimal("0.2")) == 30


def test_to_paise_rejects_garbage():
    with pytest.raises(ValueError):
        to_paise("12abc")
    with pytest.raises(ValueError):
        to_paise("   ")


def test_round_trip_strings():
    for p in (0, 1, 99, 100, 11800050, -1230):
        assert to_paise(to_rupees_str(p)) == p


def test_format_inr_uses_indian_grouping():
    assert format_inr(11800050) == "₹1,18,000.50"
    assert format_inr(123456789012) == "₹1,23,45,67,890.12"
    assert format_inr(99900) == "₹999.00"


def test_percent_of_rounds_half_up():
    assert percent_of(10000, 18) == 1800
    assert percent_of(10001, 9) == 900        # 900.09 -> 900
    assert percent_of(50, 9) == 5             # 4.5 -> 5
    assert percent_of(10000, Decimal("2.5")) == 250
