"""Cut small excerpts out of two real bank files and pin what the parser reads from them.

Needs the raw files under data/raw. Rows that carry a natural person's national code are left out.
Run: python tests/make_fixtures.py
"""
import glob
import json
import os
import re
import sys

import openpyxl

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "..", "src")]
from bank_loans_ir.parse import HEADER_SEARCH_ROWS, _find_header  # noqa: E402
from bank_loans_ir.readers import iter_sheets  # noqa: E402
from bank_loans_ir.textnorm import clean_text, to_ascii_digits  # noqa: E402
from snapshot import snapshot  # noqa: E402

SOURCES = {"sina_1405-06_excerpt.xlsx": "data/raw/large_current/1405-06/lc__1405-06__36428*",
           "sina_1401-03_excerpt.xlsx": "data/raw/large_current/1401-03/lc__1401-03__25152*"}
FIRST, CAP = 8, 40
_CODE = re.compile(r"\d{10}")


def cell_text(v):
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return clean_text(to_ascii_digits(str(v)))


def has_person_code(row):
    return any(_CODE.fullmatch(cell_text(v)) for v in row)


def excerpt(src, dst):
    sheets = [(name, [list(r) for r in rows]) for name, rows in iter_sheets(src)]
    seeds = set()
    cut = {}
    for name, rows in sheets:
        idx, _ = _find_header(rows[:HEADER_SEARCH_ROWS])
        cut[name] = idx
        if idx is None:
            continue
        for r in [r for r in rows[idx + 1:] if not has_person_code(r)][:FIRST]:
            seeds.update(t for t in map(cell_text, r) if len(t) > 5 and not t.replace(".", "").isdigit())
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for name, rows in sheets:
        ws = wb.create_sheet(name[:31])
        idx = cut[name]
        if idx is None:
            for r in rows[:3]:
                ws.append(r)
            continue
        for r in rows[:idx + 1]:
            ws.append(r)
        kept = 0
        for n, r in enumerate(r for r in rows[idx + 1:] if not has_person_code(r)):
            if kept >= CAP:
                break
            if n < FIRST or any(cell_text(v) in seeds for v in r):
                ws.append(r)
                kept += 1
    wb.save(dst)


if __name__ == "__main__":
    root = os.path.join(HERE, "..")
    golden = {}
    for name, pattern in SOURCES.items():
        src = glob.glob(os.path.join(root, pattern))[0]
        dst = os.path.join(HERE, "fixtures", name)
        excerpt(src, dst)
        golden[name] = snapshot(dst)
        print(name, os.path.getsize(dst), "bytes", json.dumps(golden[name], ensure_ascii=False))
    with open(os.path.join(HERE, "fixtures", "expected.json"), "w", encoding="utf-8") as fh:
        json.dump(golden, fh, ensure_ascii=False, indent=1)
