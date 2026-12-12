"""Exact handling of money cells.

Amounts are stored as integer rials. A float is only ever the container Excel
used; it is converted through its shortest decimal form, never through binary
arithmetic. Any cell that needed rounding is reported, never silently changed.
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_EVEN

from .textnorm import to_ascii_digits

_NUM = re.compile(r"^-?\d+(\.\d+)?([eE][-+]?\d+)?$")
# 2.377.000: dots as thousands separators. Two or more groups, so 1.860 (a decimal) never matches.
_DOTTED = re.compile(r"^-?\d{1,3}(\.\d{3}){2,}$")
# A database export that wrote its empty cells out as words.
_NULL_WORDS = {"null", "none", "nan", "#n/a", "n/a"}
EXACT_FLOAT_LIMIT = 2 ** 53  # integers above this are not exact in an Excel cell


def to_decimal(raw) -> tuple[Decimal | None, str | None]:
    if raw is None or isinstance(raw, bool):
        return None, None
    if isinstance(raw, int):
        return Decimal(raw), None
    if isinstance(raw, float):
        if raw != raw or raw in (float("inf"), float("-inf")):
            return None, "not_a_number"
        return Decimal(repr(raw)), None
    s = to_ascii_digits(str(raw)).strip()
    if not s or s in {"-", "--", "ـ"}:
        return None, None
    if s.lower() in _NULL_WORDS:
        return None, "null_text"
    s = s.replace(",", "").replace("٬", "").replace("،", "").replace(" ", "")
    if s.startswith("(") and s.endswith(")"):
        s = "-" + s[1:-1]
    if _DOTTED.match(s):
        return Decimal(s.replace(".", "")), "dotted_thousands"
    if not _NUM.match(s):
        return None, "not_a_number"
    try:
        return Decimal(s), None
    except InvalidOperation:
        return None, "not_a_number"


def to_rial(raw) -> tuple[int | None, str | None]:
    """Integer rials plus a note: 'fraction', 'beyond_exact_range', 'not_a_number',
    'dotted_thousands' (read as an integer) or 'null_text' (read as empty)."""
    d, note = to_decimal(raw)
    if d is None:
        return None, note
    i = int(d.to_integral_value(rounding=ROUND_HALF_EVEN))
    if d != i:
        note = "fraction"
    elif isinstance(raw, float) and abs(i) > EXACT_FLOAT_LIMIT:
        note = "beyond_exact_range"
    return i, note


def to_float(raw) -> tuple[float | None, str | None]:
    d, note = to_decimal(raw)
    return (float(d) if d is not None else None), note
