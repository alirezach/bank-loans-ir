"""A cached parse must not outlive the code that made it."""
import os
import pickle
import tempfile

from bank_loans_ir import ingest
from bank_loans_ir.parse import Parsed

FIX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "sina_1405-06_excerpt.xlsx")


def test_stamp_follows_the_parser_sources(monkeypatch=None):
    before = ingest.parser_stamp()
    assert before == ingest.parser_stamp()
    old = ingest.PARSER_VERSION
    try:
        ingest.PARSER_VERSION = old + "x"
        assert ingest.parser_stamp() != before
    finally:
        ingest.PARSER_VERSION = old
    assert "schema.py" in ingest._PARSER_SOURCES and "parse.py" in ingest._PARSER_SOURCES


def test_a_parse_from_other_code_is_not_reused():
    cache = tempfile.mkdtemp()
    stale = Parsed(ok=False)
    with open(os.path.join(cache, "abc.someotherstamp.pkl"), "wb") as fh:
        pickle.dump(stale, fh)
    with open(os.path.join(cache, "abc.v3.pkl"), "wb") as fh:  # the old naming
        pickle.dump(stale, fh)
    got = ingest._parse_cached(FIX, "abc", cache)
    assert got.ok and got.detail
    again = ingest._parse_cached(FIX, "abc", cache)
    assert again.detail == got.detail
    assert ingest._drop_stale_parses(cache, ingest.parser_stamp()) == 2
    assert os.listdir(cache) == [f"abc.{ingest.parser_stamp()}.pkl"]
