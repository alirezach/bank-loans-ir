"""Column-shift warnings: flagged, never repaired. The cases are the ones met in real bank files."""
import pandas as pd

from bank_loans_ir import schema
from bank_loans_ir.validate import SHIFT_PREFIX, column_shift_checks


def _sheet(n, kind=schema.FAC, **cols):
    base = {"file_id": "F1", "kind": kind, "currency": ["ریال"] * n, "type_raw": ["12 - مرابحه"] * n,
            "contract_date_raw": ["1404/05/01"] * n, "rate_pct": [23.0] * n,
            "col_total": [100] * n, "col_other": [0] * n}
    base.update(cols)
    return pd.DataFrame(base)


def _found(df):
    return {i["rule"].removeprefix(SHIFT_PREFIX): i for i in column_shift_checks(df)}


def test_a_clean_sheet_raises_nothing():
    assert _found(_sheet(100)) == {}


def test_numbers_under_the_currency_header():
    hit = _found(_sheet(100, currency=["1.00"] * 21 + ["ریال"] * 79))["numeric_currency"]
    assert (hit["count"], hit["severity"], hit["sheet"]) == (21, "warn", schema.FAC)
    assert hit["detail"] == "21 of 100 rows: 1.00 x21"
    assert "numeric_currency" not in _found(_sheet(100, currency=["1.00"] * 20 + ["ریال"] * 80))  # needs more than 20%


def test_shares_are_taken_over_all_rows_of_the_sheet():
    # every filled cell is a number, but they are 10 rows of 100
    assert "numeric_currency" not in _found(_sheet(100, currency=["0"] * 10 + [None] * 90))


def test_amounts_and_dates_under_the_type_header():
    names = ["12 - مرابحه"] * 94
    assert "type_code_over_99" in _found(_sheet(100, type_raw=["43791010789"] * 6 + names))
    assert "type_code_over_99" in _found(_sheet(100, type_raw=["1404/12/01"] * 6 + names))
    assert "type_code_over_99" not in _found(_sheet(100, type_raw=["43791010789"] * 5 + names + ["7"]))  # needs more than 5%
    assert "type_code_over_99" not in _found(_sheet(100, type_raw=["مرابحه"] * 50 + [None] * 50))


def test_empty_markers_in_the_date_column_are_not_a_shift():
    for marker in ("0", "-", "0000/00/00", "//", "NULL"):
        assert _found(_sheet(100, contract_date_raw=[marker] * 100)) == {}
    assert _found(_sheet(100, contract_date_raw=[None] * 100)) == {}


def test_amounts_under_the_date_header():
    hit = _found(_sheet(100, contract_date_raw=["500000000000"] * 6 + ["0"] * 94))["unreadable_contract_date"]
    assert hit["count"] == 6
    assert "unreadable_contract_date" not in _found(_sheet(100, contract_date_raw=["500000000000"] * 5 + ["1404/05/01"] * 95))


def test_rate_zero_almost_everywhere():
    assert "rate_zero" in _found(_sheet(20, rate_pct=[0.0] * 19 + [23.0]))
    assert "rate_zero" not in _found(_sheet(20, rate_pct=[0.0] * 18 + [23.0] * 2))   # needs more than 90%
    assert "rate_zero" not in _found(_sheet(20, kind=schema.COM, rate_pct=[0.0] * 20))  # commitments carry no rate


def test_dates_under_the_rate_header():
    hit = _found(_sheet(100, rate_pct=[14050420.0] * 3 + [23.0] * 97))["rate_over_100"]
    assert hit["detail"] == "3 of 100 rows: 99999999.9 x3"
    assert "rate_over_100" not in _found(_sheet(100, rate_pct=[14050420.0] * 2 + [23.0] * 98))


def test_total_collateral_twice_the_last_part():
    assert "total_twice_other" in _found(_sheet(100, col_total=[200] * 6 + [100] * 94, col_other=[100] * 6 + [0] * 94))
    assert "total_twice_other" not in _found(_sheet(100, col_total=[200] * 5 + [100] * 95, col_other=[100] * 5 + [0] * 95))
    assert "total_twice_other" not in _found(_sheet(100, col_total=[0] * 100, col_other=[0] * 100))


def test_one_or_two_rows_are_never_a_shift():
    assert _found(_sheet(10, col_total=[200] * 2 + [100] * 8, col_other=[100] * 2 + [0] * 8)) == {}
    assert _found(_sheet(10, rate_pct=[14050420.0] * 2 + [23.0] * 8)) == {}
    assert _found(_sheet(3, type_raw=["43791010789", "12", "12"])) == {}


def test_details_show_the_shape_of_a_value_not_the_value():
    hit = _found(_sheet(100, type_raw=["0012345678"] * 4 + ["43791010789"] * 2 + ["12"] * 94))["type_code_over_99"]
    assert hit["detail"] == "6 of 100 rows: 9999999999 x4, 99999999999 x2"
    assert "0012345678" not in hit["detail"]


def test_missing_values_and_nullable_columns_are_handled():
    df = _sheet(100, col_total=pd.array([200] * 6 + [None] * 94, dtype="Int64"),
                col_other=pd.array([100] * 6 + [None] * 94, dtype="Int64"),
                rate_pct=[None] * 100, currency=[None] * 100, type_raw=[None] * 100)
    assert set(_found(df)) == {"total_twice_other"}


def test_checks_never_change_the_frame():
    df = _sheet(100, currency=["123456"] * 100, contract_date_raw=["500000000000"] * 100)
    before = df.copy()
    assert column_shift_checks(df)
    pd.testing.assert_frame_equal(df, before)
