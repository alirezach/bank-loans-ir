"""Iranian identifiers: 11-digit legal-entity IDs and 10-digit national codes."""
from __future__ import annotations

from dataclasses import dataclass

from .textnorm import to_ascii_digits

LEGAL, NATURAL = "legal", "natural"


@dataclass(frozen=True)
class Nid:
    value: str | None
    kind: str | None = None
    checksum_ok: bool | None = None
    note: str | None = None

    def __bool__(self) -> bool:
        return self.value is not None


def legal_checksum_ok(code: str) -> bool:
    if len(code) != 11 or not code.isdigit() or int(code) == 0:
        return False
    d = int(code[9]) + 2
    weights = (29, 27, 23, 19, 17)
    s = sum((d + int(code[i])) * weights[i % 5] for i in range(10)) % 11
    return (0 if s == 10 else s) == int(code[10])


def natural_checksum_ok(code: str) -> bool:
    if len(code) != 10 or not code.isdigit() or len(set(code)) == 1:
        return False
    s = sum(int(code[i]) * (10 - i) for i in range(9)) % 11
    check = int(code[9])
    return check == s if s < 2 else check == 11 - s


def parse_nid(raw) -> Nid:
    """Normalise a cell that should hold an identifier. Never guesses digits."""
    if raw is None:
        return Nid(None)
    if isinstance(raw, float):
        if raw != raw:  # NaN
            return Nid(None)
        raw = int(raw) if raw.is_integer() else raw
    s = to_ascii_digits(str(raw)).strip()
    if s.endswith(".0"):
        s = s[:-2]
    digits = "".join(ch for ch in s if ch.isdigit())
    if not digits or int(digits) == 0:
        return Nid(None, note="empty" if not s or s in {"0", "-"} else "no_digits")
    if len(digits) != len(s.replace(" ", "").replace("-", "")):
        return Nid(None, note="not_numeric")
    if len(digits) == 11:
        return Nid(digits, LEGAL, legal_checksum_ok(digits))
    if len(digits) == 10:
        return Nid(digits, NATURAL, natural_checksum_ok(digits))
    if 8 <= len(digits) <= 9:
        # A national code stored as a number loses its leading zeros.
        padded = digits.zfill(10)
        return Nid(padded, NATURAL, natural_checksum_ok(padded), note="zero_padded")
    return Nid(None, note=f"bad_length_{len(digits)}")
