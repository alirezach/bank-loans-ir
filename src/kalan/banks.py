"""Bank registry: one stable id per institution, however a list page spells it."""
from __future__ import annotations

import csv
import re

from .textnorm import clean_text, tight_key

_PREFIXES = ("بانک مشترک", "بانک", "موسسه اعتباری", "مؤسسه اعتباری", "موسسه", "مؤسسه")
_FNAME_PERIOD = re.compile(r"^(1[34]\d{2})(0[1-9]|1[0-2])-(\d{2,3})\b")
_FNAME_CODE = re.compile(r"^(\d{2})j?\.xlsx?$", re.I)


class Banks:
    def __init__(self, path: str):
        self.rows: dict[str, dict] = {}
        self._index: dict[str, str] = {}
        with open(path, encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                self.rows[row["bank_id"]] = row
                for label in [row["name_fa"], *filter(None, row["aliases"].split("|"))]:
                    for key in self._keys(label):
                        self._index.setdefault(key, row["bank_id"])

    @staticmethod
    def _keys(label: str) -> list[str]:
        text = clean_text(label)
        keys = [tight_key(text)]
        for prefix in _PREFIXES:
            if text.startswith(clean_text(prefix) + " "):
                keys.append(tight_key(text[len(clean_text(prefix)):]))
        return [k for k in keys if k]

    def match(self, label: str) -> str | None:
        for key in self._keys(label):
            if key in self._index:
                return self._index[key]
        return None

    def name(self, bank_id: str) -> str:
        return self.rows[bank_id]["name_fa"] if bank_id in self.rows else f"کد {bank_id}"


def hints_from_filename(name: str) -> tuple[str | None, str | None]:
    """('1405-06', '59') from '140506-59.xlsx'; (None, '19') from '19j.xls'."""
    name = clean_text(name)
    m = _FNAME_PERIOD.match(name)
    if m:
        return f"{m.group(1)}-{m.group(2)}", str(int(m.group(3)))
    m = _FNAME_CODE.match(name)
    if m:
        return None, str(int(m.group(1)))
    return None, None
