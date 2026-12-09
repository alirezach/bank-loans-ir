from datetime import date

from bank_loans_ir import jalali as j


def test_to_gregorian():
    assert j.to_gregorian(1405, 6, 31) == date(2026, 9, 22)
    assert j.to_gregorian(1403, 12, 30) == date(2025, 3, 20)  # 1403 is a leap year


def test_period_end():
    assert j.period_end("1405-06") == "1405/06/31"
    assert j.period_end("1404-12") == "1404/12/29"
    assert j.period_end("1403-12") == "1403/12/30"


def test_date_shapes_seen_in_bank_files():
    assert j.parse_jdate("1402/12/29") == ("1402/12/29", None)
    assert j.parse_jdate("13900115") == ("1390/01/15", None)
    assert j.parse_jdate(14030115) == ("1403/01/15", None)
    assert j.parse_jdate("۱۴۰۳/۰۱/۱۵") == ("1403/01/15", None)
    assert j.parse_jdate("92/07/07/") == ("1392/07/07", "two_digit_year")


def test_placeholders_are_empty_not_errors():
    for raw in ("0", "-", "//", "NULL", "0000/00/00", None):
        assert j.parse_jdate(raw) == (None, None)


def test_impossible_date_is_flagged():
    value, note = j.parse_jdate("1405/13/01")
    assert value is None and note
