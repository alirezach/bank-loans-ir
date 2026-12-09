"""National codes of natural persons never leave the pipeline.

Banks publish them, and the pipeline needs them for one thing only: to tell
that two rows are about the same person. A keyed hash does that job. The key
is created on the first run in config/manual/.salt and must not be committed,
so the pseudonyms ('P:...') cannot be turned back into codes by anyone else.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets

_TEN_DIGITS = re.compile(r"(?<!\d)\d{10}(?!\d)")
# Pseudonyms carry letters only, so a run of ten digits in an ID column can only be a leak.
LETTERS_ONLY = str.maketrans("0123456789", "ghijklmnop")


def is_code(value) -> bool:
    return isinstance(value, str) and len(value) == 10 and value.isdigit()


class Masker:
    def __init__(self, salt_path: str):
        if not os.path.exists(salt_path):
            os.makedirs(os.path.dirname(salt_path) or ".", exist_ok=True)
            with open(salt_path, "w", encoding="ascii") as fh:
                fh.write(secrets.token_hex(32))
        with open(salt_path, encoding="ascii") as fh:
            self._key = fh.read().strip().encode("ascii")
        self._cache: dict[str, str] = {}

    def pid(self, code: str) -> str:
        if code not in self._cache:
            digest = hmac.new(self._key, code.encode("ascii"), hashlib.sha256).hexdigest()
            self._cache[code] = "P:" + digest[:16].translate(LETTERS_ONLY)
        return self._cache[code]

    def text(self, value):
        """Replace any 10-digit number inside free text."""
        if not isinstance(value, str) or not value:
            return value
        return _TEN_DIGITS.sub(lambda m: self.pid(m.group()), value)
