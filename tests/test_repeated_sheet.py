"""A second detail sheet of the same kind is never added to the first."""
import os
import tempfile

import openpyxl

from bank_loans_ir import schema
from bank_loans_ir.parse import parse_workbook

FIX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "sina_1405-06_excerpt.xlsx")


def _fac_sheet(wb):
    for ws in wb.worksheets:
        for row in ws.iter_rows(min_row=1, max_row=6, values_only=True):
            if schema.classify(row) == schema.FAC:
                return ws
    raise AssertionError("no facilities sheet in the fixture")


def _with_second_sheet(change):
    wb = openpyxl.load_workbook(FIX)
    copy = wb.copy_worksheet(_fac_sheet(wb))
    copy.title = "تسهیلات غیرجاری"
    change(copy)
    tmp = tempfile.mkdtemp()
    path = os.path.join(tmp, "two_sheets.xlsx")
    wb.save(path)
    return parse_workbook(path)


def _rules(parsed):
    return {i.rule: i for i in parsed.issues}


def _fac_rows(parsed):
    return [r for r in parsed.detail if r[0] == schema.FAC]


def test_fixture_alone_has_no_such_issue():
    base = parse_workbook(FIX)
    assert base.ok
    assert not {"repeated_sheet_dropped", "second_detail_sheet_differs", "duplicate_sheet_kind"} & set(_rules(base))


def test_a_full_copy_is_counted_once():
    base = parse_workbook(FIX)
    got = _with_second_sheet(lambda ws: None)
    assert got.ok
    assert got.detail == base.detail
    issue = _rules(got)["repeated_sheet_dropped"]
    assert issue.severity == "info" and issue.count == len(_fac_rows(base))
    assert "duplicate_sheet_kind" not in _rules(got)


def test_a_sheet_that_repeats_some_rows_is_counted_once():
    base = parse_workbook(FIX)
    got = _with_second_sheet(lambda ws: ws.delete_rows(ws.max_row - 1, 2))
    assert got.ok
    assert got.detail == base.detail
    assert 0 < _rules(got)["repeated_sheet_dropped"].count < len(_fac_rows(base))


def test_a_sheet_with_rows_of_its_own_stops_the_file():
    def change(ws):
        header = next(i for i, row in enumerate(ws.iter_rows(min_row=1, max_row=6, values_only=True), start=1)
                      if schema.classify(row) == schema.FAC)
        ws.cell(row=header + 1, column=1).value = "شرکتی که در برگهٔ اول نیست"
    got = _with_second_sheet(change)
    assert not got.ok
    issue = _rules(got)["second_detail_sheet_differs"]
    assert issue.severity == "error" and issue.count == 1
    assert "repeated_sheet_dropped" not in _rules(got)


def _header_row(ws):
    return next(i for i, row in enumerate(ws.iter_rows(min_row=1, max_row=6, values_only=True), start=1)
                if schema.classify(row) == schema.FAC)


def test_a_repeat_with_other_collateral_is_dropped_and_flagged():
    base = parse_workbook(FIX)

    def change(ws):
        first = _header_row(ws) + 1
        ws.cell(row=first, column=29).value = 570000  # cheque collateral, written in another unit
        ws.cell(row=first, column=33).value = 570000  # total collateral
    got = _with_second_sheet(change)
    assert got.ok
    assert got.detail == base.detail  # the first sheet is kept exactly as written
    assert _rules(got)["repeated_sheet_dropped"].count == len(_fac_rows(base))
    issue = _rules(got)["repeated_sheet_collateral_differs"]
    assert issue.severity == "warn" and issue.count == 1


def test_blank_and_zero_collateral_are_the_same_figure():
    def change(ws):
        ws.cell(row=_header_row(ws) + 1, column=19).value = None  # goods collateral: 0 in the first sheet
    got = _with_second_sheet(change)
    assert got.ok
    assert "repeated_sheet_collateral_differs" not in _rules(got)


def test_another_balance_is_not_a_repeat():
    def change(ws):
        ws.cell(row=_header_row(ws) + 1, column=9).value = 1  # current balance
    got = _with_second_sheet(change)
    assert not got.ok
    assert _rules(got)["second_detail_sheet_differs"].count == 1
