"""Persian text normalisation for headers, bank labels and entity names.

Three levels are kept apart on purpose:
  clean_text  -> what we store and show (raw meaning preserved, typography unified)
  tight_key   -> letters and digits only, for exact matching of headers and labels
  name_key    -> tight_key after dropping legal-form words, for matching entity names
"""
from __future__ import annotations

import re
import unicodedata

_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
_CHARS = str.maketrans({
    "ي": "ی", "ى": "ی", "ك": "ک", "ۀ": "ه", "ة": "ه",
    "\u200c": " ", "\u200d": "", "\u200e": "", "\u200f": "", "\u00a0": " ",
    "\ufeff": "", "ـ": "", "\u00ad": "",
})
_FOLD = str.maketrans({"آ": "ا", "أ": "ا", "إ": "ا", "ٱ": "ا", "ؤ": "و", "ئ": "ی", "ء": ""})
_XML_ESC = re.compile(r"_x[0-9a-fA-F]{4}_")
_WS = re.compile(r"\s+")
_NON_ALNUM = re.compile(r"[^0-9A-Za-z\u0600-\u06FF]+")
_PAREN = re.compile(r"[\(\[（][^\)\]）]*[\)\]）]")

# Legal-form words carry no identity: «شرکت X (سهامی عام)» and «X» are the same firm.
_LEGAL_FORMS = [
    r"\(?\s*شرکت\s+سهامی\s+(عام|خاص)\s*\)?",
    r"\(?\s*سهامی\s*(عام|خاص)\s*\)?",
    r"\(?\s*با\s+مس[ئوؤی]+لیت\s+محدود\s*\)?",
    r"\(?\s*مس[ئوؤی]+لیت\s+محدود\s*\)?",
    r"\(\s*س\s*\.?\s*(ع|خ)\s*\.?\s*\)",
    r"\bسهامی\b\s*$",
    r"(?<![\u0600-\u06FF])شرکت(?![\u0600-\u06FF])",
]
_LEGAL_RE = [re.compile(p) for p in _LEGAL_FORMS]


def to_ascii_digits(value: str) -> str:
    return value.translate(_DIGITS)


def clean_text(value) -> str:
    """Typography-only cleanup. Safe to show to a reader."""
    if value is None:
        return ""
    s = str(value)
    s = _XML_ESC.sub(" ", s)
    s = s.translate(_CHARS)
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn")
    return _WS.sub(" ", s).strip()


def tight_key(value) -> str:
    """Letters and digits only. Used for headers, sheet names and bank labels."""
    s = to_ascii_digits(clean_text(value)).translate(_FOLD)
    return _NON_ALNUM.sub("", s)


def strip_legal_forms(value: str) -> str:
    s = clean_text(value)
    for rx in _LEGAL_RE:
        s = rx.sub(" ", s)
    return _WS.sub(" ", s).strip()


def name_key(value) -> str:
    """Matching key for an entity name, parenthetical remarks dropped."""
    s = strip_legal_forms(value)
    base = _PAREN.sub(" ", s)
    key = tight_key(base)
    return key or tight_key(s)


def name_key_full(value) -> str:
    """Matching key that keeps what is inside parentheses."""
    return tight_key(strip_legal_forms(value))


def name_keys(value) -> tuple[str, ...]:
    a, b = name_key(value), name_key_full(value)
    return (a,) if a == b or not b else (a, b)


def trigrams(key: str) -> set[str]:
    if len(key) < 3:
        return {key} if key else set()
    return {key[i:i + 3] for i in range(len(key) - 2)}
