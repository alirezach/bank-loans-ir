"""US-dollar equivalents from the daily series in alirezach/usd2Rials-tracker.

The series is keyed by its Jalali date column (date_pr). Its Gregorian column is
ignored: for part of 1405 it runs one day behind the Jalali date.
"""
from __future__ import annotations

import csv
import io
import os
import urllib.request
from bisect import bisect_right

from .jalali import parse_jdate
from .numbers import to_rial

SOURCE_URL = "https://raw.githubusercontent.com/alirezach/usd2Rials-tracker/main/USD2Rials.csv"
MAX_GAP_DAYS = 10


def _download(url: str, timeout: int) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "bank-loans-ir"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


class UsdSeries:
    def __init__(self, rows: list[tuple[str, int, str]]):
        rows = sorted(set(rows))
        self.dates = [r[0] for r in rows]
        self.rates = [r[1] for r in rows]
        self.sources = [r[2] for r in rows]

    @classmethod
    def from_csv(cls, text_or_path: str) -> "UsdSeries":
        if "\n" in text_or_path:
            fh = io.StringIO(text_or_path)
        else:
            fh = open(text_or_path, encoding="utf-8-sig")
        with fh:
            rows = []
            for row in csv.DictReader(fh):
                jdate, _ = parse_jdate(row.get("date_pr"))
                rate, _ = to_rial(row.get("price_avg"))
                if jdate and rate and rate > 0:
                    rows.append((jdate, rate, (row.get("source") or "").strip()))
        if not rows:
            raise ValueError("no usable rows in the USD series")
        return cls(rows)

    @classmethod
    def fetch(cls, url: str = SOURCE_URL, timeout: int = 30) -> "UsdSeries":
        return cls.from_csv(_download(url, timeout).decode("utf-8-sig"))

    def rate_on(self, jdate: str) -> tuple[int | None, str | None]:
        """(rials per dollar, date actually used): that day, else the last day before it."""
        i = bisect_right(self.dates, jdate) - 1
        if i < 0:
            return None, None
        used = self.dates[i]
        if used != jdate and _days_between(used, jdate) > MAX_GAP_DAYS:
            return None, None
        return self.rates[i], used

    @property
    def last_date(self) -> str:
        return self.dates[-1]


def _days_between(a: str, b: str) -> int:
    from .jalali import split, to_gregorian
    return abs((to_gregorian(*split(b)) - to_gregorian(*split(a))).days)


def update(path: str, url: str = SOURCE_URL, timeout: int = 30) -> UsdSeries:
    """Download the latest series, keep a copy at `path`, and return it.

    The download is read before it is stored, so an error page never replaces a good copy.
    """
    data = _download(url, timeout)
    series = UsdSeries.from_csv(data.decode("utf-8-sig"))
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data)
    return series
