"""Run 11 review: cells that are not numbers, a file of another dataset, one file's column map."""
import os
import tempfile

import openpyxl

from bank_loans_ir import schema
from bank_loans_ir.numbers import to_rial
from bank_loans_ir.parse import parse_workbook

FIX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "sina_1405-06_excerpt.xlsx")


def test_dotted_thousands_are_read_and_noted():
    assert to_rial("2.377.000") == (2377000, "dotted_thousands")
    assert to_rial("1.860") == (2, "fraction")          # one dot is a decimal point, as before


def test_null_words_are_empty():
    assert to_rial("NULL") == (None, "null_text")
    assert to_rial(" null ") == (None, "null_text")


def _fac(wb):
    for ws in wb.worksheets:
        for i, row in enumerate(ws.iter_rows(min_row=1, max_row=6, values_only=True), start=1):
            if schema.classify(row) == schema.FAC:
                return ws, i
    raise AssertionError("no facilities sheet")


def _save(wb):
    path = os.path.join(tempfile.mkdtemp(), "f.xlsx")
    wb.save(path)
    return path


def _col(ws, header_row, name):
    for c in ws[header_row]:
        if c.value and str(c.value).strip().startswith(name):
            return c.column
    raise AssertionError(name)


def test_text_in_a_collateral_cell_is_a_warning_not_an_error():
    wb = openpyxl.load_workbook(FIX)
    ws, h = _fac(wb)
    ws.cell(row=h + 1, column=_col(ws, h, "سفته")).value = "شعبه"
    got = parse_workbook(_save(wb))
    rules = {i.rule: i.severity for i in got.issues}
    assert got.ok and rules.get("not_a_number_minor") == "warn" and "not_a_number" not in rules


def test_text_in_an_amount_stays_an_error():
    wb = openpyxl.load_workbook(FIX)
    ws, h = _fac(wb)
    ws.cell(row=h + 1, column=_col(ws, h, "اصل مبلغ")).value = "شعبه"
    got = parse_workbook(_save(wb))
    assert {i.rule: i.severity for i in got.issues}.get("not_a_number") == "error"


def test_a_related_parties_sheet_is_the_wrong_dataset():
    wb = openpyxl.load_workbook(FIX)
    ws, h = _fac(wb)
    ws.cell(row=h, column=ws.max_column + 1).value = "نام شخص مرتبط"
    got = parse_workbook(_save(wb))
    assert not got.ok and got.wrong_dataset
    assert any(i.rule == "wrong_dataset" and i.severity == "warn" for i in got.issues)


def test_a_column_fix_moves_only_the_columns_from_its_field_on():
    base = parse_workbook(FIX)
    fixed = parse_workbook(FIX, column_fixes=[(schema.FAC, "rate_pct", 1)])
    cols = schema.DETAIL_COLUMNS
    b = [r for r in base.detail if r[0] == schema.FAC]
    f = [r for r in fixed.detail if r[0] == schema.FAC]
    assert [r[cols.index("net")] for r in b] == [r[cols.index("net")] for r in f]
    assert any(i.rule == "column_fix_applied" for i in fixed.issues)
    missing = parse_workbook(FIX, column_fixes=[(schema.FAC, "no_such_field", 1)])
    assert any(i.rule == "column_fix_not_applied" for i in missing.issues)
