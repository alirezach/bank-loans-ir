"""Column-shift warnings: flagged, never repaired."""
import pandas as pd

from bank_loans_ir import schema
from bank_loans_ir.validate import column_shift_checks


def _fac(n, **cols):
    base = {"file_id": "F1", "kind": schema.FAC, "currency": ["ریال"] * n, "type_raw": [1] * n,
            "contract_date_raw": ["1405/01/01"] * n, "contract_jdate": [pd.Timestamp("2026-04-01")] * n,
            "rate_pct": [12.0] * n, "col_total": [0] * n, "col_other": [0] * n}
    base.update(cols)
    return pd.DataFrame(base)


def _rules(df):
    return {i["rule"] for i in column_shift_checks(df)}


def test_clean_sheet_has_no_shift_warning():
    assert _rules(_fac(10)) == set()


def test_numeric_currency_over_threshold_is_flagged():
    df = _fac(10, currency=["123456"] * 3 + ["ریال"] * 7)
    assert "column_shift_suspect_numeric_currency" in _rules(df)


def test_numeric_currency_under_threshold_is_not_flagged():
    df = _fac(10, currency=["123456"] * 1 + ["ریال"] * 9)
    assert "column_shift_suspect_numeric_currency" not in _rules(df)


def test_type_code_over_99_flagged():
    df = _fac(10, type_raw=[150] * 1 + [1] * 9)
    assert "column_shift_suspect_type_code_over_99" in _rules(df)


def test_unreadable_contract_date_flagged():
    df = _fac(10, contract_jdate=[pd.NaT] * 2 + [pd.Timestamp("2026-04-01")] * 8)
    assert "column_shift_suspect_unreadable_contract_date" in _rules(df)


def test_rate_zero_majority_flagged():
    df = _fac(20, rate_pct=[0.0] * 19 + [12.0])
    assert "column_shift_suspect_rate_zero" in _rules(df)


def test_rate_over_100_flagged():
    df = _fac(100, rate_pct=[150.0] * 3 + [12.0] * 97)
    assert "column_shift_suspect_rate_over_100" in _rules(df)


def test_total_twice_other_flagged():
    df = _fac(10, col_total=[200] * 5 + [0] * 5, col_other=[100] * 5 + [0] * 5)
    assert "column_shift_suspect_total_twice_other" in _rules(df)


def test_checks_never_change_the_frame():
    df = _fac(10, currency=["123456"] * 10)
    before = df.copy()
    column_shift_checks(df)
    pd.testing.assert_frame_equal(df, before)
