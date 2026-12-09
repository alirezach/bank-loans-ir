"""Read .xls and .xlsx sheets as plain rows, deciding the format by content."""
from __future__ import annotations

import warnings
from typing import Iterator

XLSX_MAGIC = b"PK\x03\x04"
XLS_MAGIC = b"\xd0\xcf\x11\xe0"


class NotExcel(Exception):
    pass


def sniff(path: str) -> str:
    with open(path, "rb") as fh:
        head = fh.read(8)
    if head.startswith(XLSX_MAGIC):
        return "xlsx"
    if head.startswith(XLS_MAGIC):
        return "xls"
    raise NotExcel(f"not an Excel file (starts with {head[:4]!r})")


def iter_sheets(path: str) -> Iterator[tuple[str, Iterator[list]]]:
    kind = sniff(path)
    if kind == "xlsx":
        yield from _iter_xlsx(path)
    else:
        yield from _iter_xls(path)


def _iter_xlsx(path):
    import openpyxl
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        for ws in wb.worksheets:
            yield ws.title, (list(row) for row in ws.iter_rows(values_only=True))
    finally:
        wb.close()


def _iter_xls(path):
    import xlrd
    wb = xlrd.open_workbook(path, on_demand=True)
    try:
        for name in wb.sheet_names():
            sh = wb.sheet_by_name(name)
            yield name, _xls_rows(sh)
            wb.unload_sheet(name)
    finally:
        wb.release_resources()


def _xls_rows(sh):
    # xlrd cell types: 0 empty, 1 text, 2 number, 3 date, 4 bool, 5 error, 6 blank
    for r in range(sh.nrows):
        values, types = sh.row_values(r), sh.row_types(r)
        yield [None if t in (0, 5, 6) or (t == 1 and v == "") else v
               for v, t in zip(values, types)]
