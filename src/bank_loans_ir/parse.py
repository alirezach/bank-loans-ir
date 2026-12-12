"""Turn one bank workbook into canonical rows plus a list of what looked wrong."""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from . import schema
from .jalali import MONTHS_FA
from .numbers import to_float, to_rial
from .readers import NotExcel, iter_sheets
from .textnorm import clean_text, tight_key, to_ascii_digits

_TITLE_PERIOD = re.compile(r"پایان\s+(\S+?)\s*(?:ماه)?\s+(1[34]\d{2})")
_TOTAL_KEYS = {"جمع", "جمعکل", "مجموع"}
# Headers only a related-parties workbook has. Such a file listed as another dataset is set
# aside as the wrong dataset, not counted as a broken file.
_RELATED_PARTY_HEADERS = {tight_key(h) for h in ("نام شخص مرتبط", "نوع ارتباط")}
# Amounts the totals are built from. Text in any other numeric cell is a warning, not an error.
_CORE_MONEY = {"net", "principal", "gross", "bal_current", "bal_npl", "net_fac", "net_com", "total"}
HEADER_SEARCH_ROWS = 12
MAX_EXAMPLES = 5


@dataclass
class Issue:
    rule: str
    severity: str  # error | warn | info
    sheet: str = ""
    count: int = 1
    detail: str = ""


@dataclass
class SheetInfo:
    name: str
    kind: str | None
    header_row: int | None
    n_rows: int
    version: str = ""
    fields: list[str] = field(default_factory=list)
    title: str = ""


@dataclass
class Parsed:
    detail: list[tuple] = field(default_factory=list)
    entities: list[tuple] = field(default_factory=list)
    summary: list[tuple] = field(default_factory=list)
    sheets: list[SheetInfo] = field(default_factory=list)
    issues: list[Issue] = field(default_factory=list)
    title_period: str | None = None
    ok: bool = True
    wrong_dataset: bool = False


class _Notes:
    """Collects per-cell notes as counts so one bad column does not flood the log."""

    def __init__(self, sheet: str):
        self.sheet = sheet
        self.counts: Counter = Counter()
        self.examples: dict = defaultdict(list)

    def add(self, rule: str, field_name: str, row_no: int, value=None):
        key = (rule, field_name)
        self.counts[key] += 1
        if len(self.examples[key]) < MAX_EXAMPLES:
            self.examples[key].append(f"r{row_no}={value!r}" if value is not None else f"r{row_no}")

    def issues(self, severity_of) -> list[Issue]:
        return [Issue(rule, severity_of(rule), self.sheet, n,
                      f"{fld}: " + ", ".join(self.examples[(rule, fld)]))
                for (rule, fld), n in sorted(self.counts.items())]


_SEVERITY = {
    "fraction": "info", "beyond_exact_range": "warn", "not_a_number": "error",
    "not_a_number_minor": "warn", "dotted_thousands": "info", "null_text": "info",
    "total_or_orphan_row": "warn", "samat_was_numeric": "warn", "negative_amount": "warn",
}


def _text(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    s = clean_text(value)
    return s or None


def _code(value, notes, row_no, field_name) -> str | None:
    """Identifier-like cell kept as text. A numeric cell cannot hold leading zeros."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        if isinstance(value, float) and not value.is_integer():
            return clean_text(value) or None
        notes.add("samat_was_numeric", field_name, row_no, value)
        return str(int(value))
    return to_ascii_digits(clean_text(value)) or None


def _find_header(rows: list[list]) -> tuple[int | None, str | None]:
    for idx, row in enumerate(rows):
        kind = schema.classify(row)
        if kind:
            return idx, kind
    return None, None


def _title_period(title: str) -> str | None:
    m = _TITLE_PERIOD.search(to_ascii_digits(clean_text(title)))
    if not m:
        return None
    month = tight_key(m.group(1))
    for i, name in enumerate(MONTHS_FA, start=1):
        if tight_key(name) == month:
            return f"{m.group(2)}-{i:02d}"
    return None


def parse_workbook(path: str, strict: bool = True, column_fixes=()) -> Parsed:
    """column_fixes: (kind, field, shift) decided by a person for this one file: from the column of
    `field` onwards, values sit `shift` columns away from their header (see config/manual/column_fixes.csv).
    """
    out = Parsed()
    spans: list[tuple] = []  # (sheet, kind, first row, one past the last row) in out.detail
    try:
        sheets = iter_sheets(path)
        for sheet_name, row_iter in sheets:
            name = clean_text(sheet_name)
            start = len(out.detail)
            _parse_sheet(out, name, row_iter, strict, column_fixes)
            if len(out.detail) > start:
                spans.append((name, out.detail[start][0], start, len(out.detail)))
    except NotExcel as exc:
        out.ok = False
        out.issues.append(Issue("not_excel", "error", detail=str(exc)))
    except Exception as exc:  # a corrupt workbook must not stop the batch
        out.ok = False
        out.issues.append(Issue("unreadable_workbook", "error", detail=f"{type(exc).__name__}: {exc}"))
    settled = _settle_repeated_detail_sheets(out, spans)
    kinds = Counter(s.kind for s in out.sheets if s.kind)
    for kind, n in kinds.items():
        if n > 1 and kind not in settled:
            out.issues.append(Issue("duplicate_sheet_kind", "warn", detail=f"{kind} x{n}"))
    if out.ok and not (kinds.get(schema.FAC) or kinds.get(schema.COM)):
        out.ok = False
        out.issues.append(Issue("no_detail_sheet", "error", detail="no facilities or commitments sheet"))
    return out


def _settle_repeated_detail_sheets(out: Parsed, spans: list[tuple]) -> set[str]:
    """Two detail sheets of one kind are never added up.

    Some early workbooks carry a second facilities sheet that only repeats the non-current
    rows of the first. When every row of a later sheet is already in the sheets before it,
    that sheet is dropped and the drop is recorded. When it holds rows of its own, nobody can
    say whether the sheets belong together, so the file is refused instead of summed.

    Rows are the same loan when everything but the collateral columns agrees. A repeat whose
    collateral differs is still dropped, the first sheet's collateral is kept as written, and
    the number of such rows is recorded as a warning.
    """
    settled: set[str] = set()
    drop: list[tuple[int, int]] = []
    for kind in (schema.FAC, schema.COM):
        mine = [sp for sp in spans if sp[1] == kind]
        if len(mine) < 2:
            continue
        settled.add(kind)
        first_name = mine[0][0]
        seen = Counter(_row_key(r) for r in out.detail[mine[0][2]:mine[0][3]])
        seen_full = Counter(_row_key(r, collateral=True) for r in out.detail[mine[0][2]:mine[0][3]])
        for name, _, start, end in mine[1:]:
            rows = Counter(_row_key(r) for r in out.detail[start:end])
            extra = sum((rows - seen).values())
            if extra == 0:
                drop.append((start, end))
                out.issues.append(Issue("repeated_sheet_dropped", "info", name, end - start,
                                        f"every row is also in sheet '{first_name}'; counted once"))
                full = Counter(_row_key(r, collateral=True) for r in out.detail[start:end])
                differ = sum((full - seen_full).values())
                if differ:
                    out.issues.append(Issue(
                        "repeated_sheet_collateral_differs", "warn", name, differ,
                        f"same loans as sheet '{first_name}' but {differ} of {end - start} rows "
                        f"show other collateral figures; '{first_name}' was kept as written"))
            else:
                out.ok = False
                out.issues.append(Issue("second_detail_sheet_differs", "error", name, extra,
                                        f"{kind}: {extra} of {end - start} rows are not in sheet "
                                        f"'{first_name}'; the two sheets were not added up"))
                seen += rows
                seen_full += Counter(_row_key(r, collateral=True) for r in out.detail[start:end])
    for start, end in sorted(drop, reverse=True):
        del out.detail[start:end]
    return settled


_ROW_NO = schema.DETAIL_COLUMNS.index("row_no")
_COLLATERAL = {i for i, c in enumerate(schema.DETAIL_COLUMNS) if c.startswith("col_")}


def _row_key(row: tuple, collateral: bool = False) -> tuple:
    """A row without its row number; without its collateral columns unless asked.

    With collateral, a blank and a zero count as the same figure.
    """
    if collateral:
        return tuple((v or 0) if i in _COLLATERAL else v for i, v in enumerate(row) if i != _ROW_NO)
    return tuple(v for i, v in enumerate(row) if i != _ROW_NO and i not in _COLLATERAL)


def _parse_sheet(out: Parsed, sheet_name: str, row_iter, strict: bool, column_fixes=()) -> None:
    head, n_rows = [], 0
    for row in row_iter:
        head.append(row)
        n_rows += 1
        if len(head) >= HEADER_SEARCH_ROWS:
            break
    header_idx, kind = _find_header(head)
    title = next((clean_text(c) for row in head[:1] for c in row if c not in (None, "")), "")
    info = SheetInfo(sheet_name, kind, header_idx, n_rows, title=title)
    out.sheets.append(info)
    if kind is None:
        rest = sum(1 for _ in row_iter)
        info.n_rows += rest
        if info.n_rows > 1:
            out.issues.append(Issue("unknown_sheet", "warn", sheet_name, detail=f"{info.n_rows} rows, no known header"))
        return
    period = _title_period(title)
    if period and kind in (schema.FAC, schema.COM):
        out.title_period = out.title_period or period

    mapping, unknown = schema.map_headers(kind, head[header_idx])
    for fix_kind, fix_field, shift in column_fixes:
        if fix_kind != kind:
            continue
        start = next((i for i, f in mapping.items() if f == fix_field), None)
        if start is None:
            out.issues.append(Issue("column_fix_not_applied", "error", sheet_name, detail=f"no column {fix_field}"))
            continue
        mapping = {(i + shift if i >= start else i): f for i, f in mapping.items()}
        out.issues.append(Issue("column_fix_applied", "info", sheet_name,
                                detail=f"from {fix_field} on, values read {shift:+d} column(s) from their header"))
    info.fields = sorted(mapping.values())
    info.version = schema.schema_version(kind, set(mapping.values()))
    if unknown and {tight_key(h) for h in unknown} & _RELATED_PARTY_HEADERS:
        out.ok = False
        out.wrong_dataset = True
        out.issues.append(Issue("wrong_dataset", "warn", sheet_name, len(unknown),
                                "a related-parties sheet: " + " | ".join(unknown)))
        info.n_rows += sum(1 for _ in row_iter)
        return
    if unknown:
        out.issues.append(Issue("unknown_header", "error" if strict else "warn", sheet_name,
                                len(unknown), " | ".join(unknown)))
        if strict:
            out.ok = False
            info.n_rows += sum(1 for _ in row_iter)
            return

    notes = _Notes(sheet_name)
    handler = {schema.FAC: _detail_row, schema.COM: _detail_row,
               schema.ENT: _entity_row, schema.SUM: _summary_row}[kind]
    items = sorted(mapping.items())
    row_no = header_idx + 1  # 1-based number of the header row in the sheet

    def consume(rows):
        nonlocal row_no
        for row in rows:
            row_no += 1
            cells = {fld: row[idx] for idx, fld in items if idx < len(row) and row[idx] not in (None, "")}
            if cells:
                handler(out, kind, row_no, cells, notes)

    consume(head[header_idx + 1:])
    consume(row_iter)
    info.n_rows = row_no
    out.issues.extend(notes.issues(lambda rule: _SEVERITY.get(rule, "warn")))


def _money(cells, fld, notes, row_no):
    if fld not in cells:
        return None
    value, note = to_rial(cells[fld])
    if note == "not_a_number" and fld not in _CORE_MONEY:
        note = "not_a_number_minor"
    if note:
        notes.add(note, fld, row_no, cells[fld])
    if value is not None and value < 0:
        notes.add("negative_amount", fld, row_no, value)
    return value


def _float(cells, fld, notes, row_no):
    if fld not in cells:
        return None
    value, note = to_float(cells[fld])
    if note == "not_a_number":
        note = "not_a_number_minor"
    if note:
        notes.add(note, fld, row_no, cells[fld])
    return value


def _detail_row(out, kind, row_no, cells, notes):
    name = _text(cells.get("customer_name"))
    group = _text(cells.get("group_name"))
    cust_id = _code(cells.get("customer_nid_raw"), notes, row_no, "customer_nid_raw")
    if tight_key(name or "") in _TOTAL_KEYS or not (name or cust_id or group):
        notes.add("total_or_orphan_row", "customer_name", row_no, name)
        return
    rec = {
        "kind": kind, "row_no": row_no, "customer_name": name, "customer_nid_raw": cust_id,
        "group_nid_raw": _code(cells.get("group_nid_raw"), notes, row_no, "group_nid_raw"),
        "group_name": group,
        "samat_code": _code(cells.get("samat_code"), notes, row_no, "samat_code"),
        "type_raw": _text(cells.get("type_raw")),
        "contract_date_raw": _text(cells.get("contract_date_raw")),
        "relation_code": _text(cells.get("relation_code")),
        "contract_type_text": _text(cells.get("contract_type_text")),
        "currency": _text(cells.get("currency")),
    }
    for fld in schema.MONEY_FIELDS:
        if fld in ("net_fac", "net_com", "total"):
            continue
        rec[fld] = _money(cells, fld, notes, row_no)
    for fld in schema.FLOAT_FIELDS:
        rec[fld] = _float(cells, fld, notes, row_no)
    out.detail.append(tuple(rec.get(c) for c in schema.DETAIL_COLUMNS))


def _entity_row(out, kind, row_no, cells, notes):
    rec = {
        "row_no": row_no,
        "nid_raw": _code(cells.get("nid_raw"), notes, row_no, "nid_raw"),
        "name": _text(cells.get("name")),
        "reg_no": _text(cells.get("reg_no")),
        "reg_date_raw": _text(cells.get("reg_date_raw")),
        "reg_place": _text(cells.get("reg_place")),
        "note": _text(cells.get("note")),
    }
    if rec["nid_raw"] or rec["name"]:
        out.entities.append(tuple(rec[c] for c in schema.ENT_COLUMNS))


def _summary_row(out, kind, row_no, cells, notes):
    name = _text(cells.get("group_name"))
    if tight_key(name or "") in _TOTAL_KEYS or (not name and "group_nid_raw" not in cells):
        notes.add("total_or_orphan_row", "group_name", row_no, name)
        return
    rec = {
        "row_no": row_no, "row_label": _text(cells.get("row_label")),
        "group_nid_raw": _code(cells.get("group_nid_raw"), notes, row_no, "group_nid_raw"),
        "group_name": name,
        "net_fac": _money(cells, "net_fac", notes, row_no),
        "net_com": _money(cells, "net_com", notes, row_no),
        "total": _money(cells, "total", notes, row_no),
    }
    out.summary.append(tuple(rec[c] for c in schema.SUM_COLUMNS))
