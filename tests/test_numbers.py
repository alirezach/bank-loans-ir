from bank_loans_ir import numbers as n


def test_large_amounts_stay_exact():
    assert n.to_rial("132403953318971730") == (132403953318971730, None)
    assert n.to_rial("1,234,567") == (1234567, None)
    assert n.to_rial("۱۲۳۴") == (1234, None)


def test_fractions_round_half_even_and_are_reported():
    assert n.to_rial(1.5) == (2, "fraction")
    assert n.to_rial("2.5") == (2, "fraction")
    assert n.to_rial(3.5) == (4, "fraction")
    assert n.to_rial("12.00") == (12, None)


def test_floats_beyond_excel_precision_are_flagged():
    assert n.to_rial(5.48e17) == (548000000000000000, "beyond_exact_range")


def test_empty_and_garbage():
    assert n.to_rial("-") == (None, None) and n.to_rial(None) == (None, None)
    assert n.to_rial("abc") == (None, "not_a_number")
    assert n.to_rial(-5) == (-5, None)
