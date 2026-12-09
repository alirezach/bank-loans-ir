"""Jalali calendar helpers and tolerant parsing of the date cells banks send."""
from __future__ import annotations

import re
from datetime import date

from .textnorm import to_ascii_digits

MONTHS_FA = ["فروردین", "اردیبهشت", "خرداد", "تیر", "مرداد", "شهریور",
             "مهر", "آبان", "آذر", "دی", "بهمن", "اسفند"]
_LEAP_REMAINDERS = {1, 5, 9, 13, 17, 22, 26, 30}


def is_leap(jy: int) -> bool:
    return jy % 33 in _LEAP_REMAINDERS


def month_length(jy: int, jm: int) -> int:
    if jm <= 6:
        return 31
    if jm <= 11:
        return 30
    return 30 if is_leap(jy) else 29


def to_gregorian(jy: int, jm: int, jd: int) -> date:
    jy += 1595
    days = -355668 + 365 * jy + (jy // 33) * 8 + ((jy % 33) + 3) // 4 + jd
    days += (jm - 1) * 31 if jm < 7 else (jm - 7) * 30 + 186
    gy = 400 * (days // 146097)
    days %= 146097
    if days > 36524:
        days -= 1
        gy += 100 * (days // 36524)
        days %= 36524
        if days >= 365:
            days += 1
    gy += 4 * (days // 1461)
    days %= 1461
    if days > 365:
        gy += (days - 1) // 365
        days = (days - 1) % 365
    gd = days + 1
    feb = 29 if (gy % 4 == 0 and gy % 100 != 0) or gy % 400 == 0 else 28
    lengths = [31, feb, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
    gm = 0
    while gd > lengths[gm]:
        gd -= lengths[gm]
        gm += 1
    return date(gy, gm + 1, gd)


def is_valid(jy: int, jm: int, jd: int) -> bool:
    return 1 <= jm <= 12 and 1 <= jd <= month_length(jy, jm)


def fmt(jy: int, jm: int, jd: int) -> str:
    return f"{jy:04d}/{jm:02d}/{jd:02d}"


_SEP = re.compile(r"[^0-9]+")


def parse_jdate(raw) -> tuple[str | None, str | None]:
    """Return (jalali 'YYYY/MM/DD', note). Unreadable input gives (None, reason)."""
    if raw is None:
        return None, None
    if isinstance(raw, float) and raw.is_integer():
        raw = int(raw)
    s = to_ascii_digits(str(raw)).strip()
    if not any(ch in "123456789" for ch in s):  # '', '0', '-', '//', 'NULL', '0000/00/00'
        return None, None
    parts = [p for p in _SEP.split(s) if p]
    note = None
    if len(parts) == 1 and len(parts[0]) == 8:
        p = parts[0]
        parts = [p[:4], p[4:6], p[6:]]
    elif len(parts) == 1 and len(parts[0]) == 6:
        p = parts[0]
        parts = [p[:2], p[2:4], p[4:]]
    if len(parts) != 3:
        return None, "unreadable"
    try:
        y, m, d = (int(p) for p in parts)
    except ValueError:
        return None, "unreadable"
    if y < 100 and d > 31:  # day/month/year order
        y, d = d, y
    if y < 100:
        y += 1300
        note = "two_digit_year"
    if not (1200 <= y <= 1500):
        return None, "year_out_of_range"
    if not is_valid(y, m, d):
        return None, "invalid_day"
    return fmt(y, m, d), note


def split(jdate: str) -> tuple[int, int, int]:
    y, m, d = jdate.split("/")
    return int(y), int(m), int(d)


def jdate_to_iso(jdate: str) -> str:
    return to_gregorian(*split(jdate)).isoformat()


def period_end(period: str) -> str:
    """'1405-06' -> '1405/06/31' (last day of that Jalali month)."""
    jy, jm = (int(x) for x in period.split("-"))
    return fmt(jy, jm, month_length(jy, jm))


def period_label(period: str) -> str:
    jy, jm = (int(x) for x in period.split("-"))
    return f"{MONTHS_FA[jm - 1]} {jy}"
