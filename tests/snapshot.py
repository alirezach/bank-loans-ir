"""What the parser makes of one workbook, boiled down to numbers a test can pin."""
from collections import Counter

from bank_loans_ir import schema
from bank_loans_ir.parse import parse_workbook


def _col(rows, columns, name):
    if name not in columns:
        return []
    i = columns.index(name)
    return [r[name] if isinstance(r, dict) else r[i] for r in rows]


def snapshot(path: str) -> dict:
    p = parse_workbook(path)
    kinds = _col(p.detail, schema.DETAIL_COLUMNS, "kind")
    nets = _col(p.detail, schema.DETAIL_COLUMNS, "net")
    by_kind = {}
    for k, v in zip(kinds, nets):
        by_kind[k] = by_kind.get(k, 0) + (v or 0)
    return dict(
        ok=bool(p.ok), title_period=p.title_period,
        detail_rows=len(p.detail), entity_rows=len(p.entities), summary_rows=len(p.summary),
        rows_by_kind=dict(sorted(Counter(kinds).items())), net_by_kind=dict(sorted(by_kind.items())),
        net_total=sum(v or 0 for v in nets),
        issues=dict(sorted(Counter(getattr(i, "rule", None) or i["rule"] for i in p.issues).items())),
    )
