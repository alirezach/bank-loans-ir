"""Close-spelling candidates must be complete and must not depend on chance."""
import json
import os
import pathlib
import subprocess
import sys
from difflib import SequenceMatcher

from bank_loans_ir.resolve import FUZZY_MIN_DICE, NameIndex
from bank_loans_ir.textnorm import name_key, trigrams

HERE = pathlib.Path(__file__).resolve().parent
QUERY = "صنایع غذایی کوروش"
# Letters that do not occur in QUERY, so the made-up words add no shared trigram.
ALPHABET = "بپتجچحخدزسطفقلمهگ"

SNIPPET = """
import json, sys
sys.path[:0] = [sys.argv[1], sys.argv[2]]
from test_resolve import QUERY, crowded_index
print(json.dumps(crowded_index().fuzzy(QUERY), ensure_ascii=True))
"""


def crowded_index() -> NameIndex:
    """300 food companies that all share the same trigrams with QUERY, so they tie on overlap."""
    index, words, state = NameIndex(), set(), 7
    while len(words) < 300:
        state = (state * 1103515245 + 12345) % 2 ** 31
        word, s = "", state
        for _ in range(3 + state % 5):
            s = (s * 1103515245 + 12345) % 2 ** 31
            word += ALPHABET[(s >> 8) % len(ALPHABET)]
        if word not in words:
            words.add(word)
            index.add("صنایع غذایی " + word, f"140{len(words):08d}")
    return index


def reference(index: NameIndex, name: str, limit: int = 3) -> list:
    """The same score, computed against every indexed name with no shortcut."""
    q = name_key(name)
    qt = trigrams(q)
    scored = []
    for key in index.exact:
        dice = 2 * len(qt & trigrams(key)) / (len(qt) + max(len(key) - 2, 1))
        if dice >= FUZZY_MIN_DICE:
            ratio = SequenceMatcher(None, q, key, autojunk=False).ratio()
            scored.append((min(dice, ratio) * 0.3 + max(dice, ratio) * 0.7, key))
    scored.sort(reverse=True)
    out, seen = [], set()
    for score, key in scored:
        nid = index.exact[key].most_common(1)[0][0]
        if nid not in seen:
            seen.add(nid)
            out.append((nid, round(score, 3), key))
        if len(out) >= limit:
            break
    return out


def test_fuzzy_keeps_every_close_name_when_many_tie():
    index = crowded_index()
    q = name_key(QUERY)
    close = index._shortlist(q)
    assert len(close) > 40, len(close)      # the old top-40 cut would have dropped some of these
    assert index.fuzzy(QUERY) == reference(index, QUERY)


def test_fuzzy_gives_the_same_candidates_under_any_hash_seed():
    expected = [list(c) for c in reference(crowded_index(), QUERY)]
    outputs = set()
    for seed in ("0", "1", "2", "3", "4", "5"):
        env = dict(os.environ, PYTHONHASHSEED=seed, PYTHONIOENCODING="utf-8")
        run = subprocess.run([sys.executable, "-c", SNIPPET, str(HERE), str(HERE.parent / "src")],
                             capture_output=True, text=True, env=env, check=True)
        outputs.add(run.stdout.strip())
    assert len(outputs) == 1, outputs
    assert json.loads(outputs.pop()) == expected
