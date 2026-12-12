"""trend.json: every quarter per bank, for the trend view of the dashboard."""
import json
import os
import tempfile

from bank_loans_ir.pipeline import build
from test_pipeline import EXPECTED, NEW, OLD, _root


def test_trend_agrees_with_the_rest_of_the_build():
    with tempfile.TemporaryDirectory() as tmp:
        _root(tmp)
        res = build(tmp, db=False, log=lambda *_: None)
        out = os.path.join(tmp, "data", "out")
        with open(os.path.join(out, "trend.json"), encoding="utf-8") as fh:
            trend = json.load(fh)
        with open(os.path.join(out, "dashboard.json"), encoding="utf-8") as fh:
            dash = json.load(fh)
        with open(os.path.join(out, "dashboard_years.json"), encoding="utf-8") as fh:
            years = json.load(fh)["years"]
        by_year = {}
        for y in years:
            with open(os.path.join(out, f"dashboard_{y['year']}.json"), encoding="utf-8") as fh:
                by_year[y["year"]] = json.load(fh)

    assert [p["key"] for p in trend["periods"]] == ["1401-03", "1405-06"]
    assert {p["key"]: p["usd"] for p in trend["periods"]} == {"1401-03": 319450, "1405-06": 2340400}
    assert len(trend["banks"]) == 1 and trend["banks"][0][1]
    bank = trend["banks"][0][0]
    assert trend["cov"] == {"1401-03": {bank: "present"}, "1405-06": {bank: "present"}}

    # amounts are whole rials written as strings, and they are the same rials the dashboard shows
    totals = {p["key"]: p["totals"] for p in dash["periods"]}
    for period, want in totals.items():
        fac, com, npl, bal = trend["cells"][period][bank][:4]
        assert all(isinstance(v, str) and v.lstrip("-").isdigit() for v in (fac, com, npl, bal))
        assert dict(fac=fac, com=com, npl=npl, bal=bal) == want

    # and they add up to what the build holds for every quarter, old ones included
    exp = res["exposures"]
    for period, cells in trend["cells"].items():
        part = exp[exp["period"] == period]
        assert sum(int(c[0]) + int(c[1]) for c in cells.values()) == int(part["net_eff"].sum())
        assert sum(c[4] for c in cells.values()) == int((part["kind"] == "fac").sum())

    # the 2022 layout has no net column: its amounts come from balances and the cell says so
    old, new = trend["cells"]["1401-03"][bank], trend["cells"]["1405-06"][bank]
    assert old[6] == old[4] == EXPECTED[OLD]["rows_by_kind"]["fac"]
    assert new[6] == 0 and new[4] == EXPECTED[NEW]["rows_by_kind"]["fac"]
    assert res["summary"]["trend"]["periods"] == 2


def test_archive_has_one_payload_per_year():
    with tempfile.TemporaryDirectory() as tmp:
        _root(tmp)
        res = build(tmp, db=False, log=lambda *_: None)
        out = os.path.join(tmp, "data", "out")
        with open(os.path.join(out, "dashboard_years.json"), encoding="utf-8") as fh:
            years = json.load(fh)["years"]
        assert [(y["year"], y["periods"]) for y in years] == [("1401", ["1401-03"]), ("1405", ["1405-06"])]
        with open(os.path.join(out, "dashboard.json"), encoding="utf-8") as fh:
            dash = json.load(fh)
        for y in years:
            with open(os.path.join(out, f"dashboard_{y['year']}.json"), encoding="utf-8") as fh:
                part = json.load(fh)
            assert [p["key"] for p in part["periods"]] == y["periods"] and len(part["rows"]) == y["rows"]
            assert set(part) == set(dash)
        # the latest year carries the same quarter totals as the built-in payload
        with open(os.path.join(out, "dashboard_1405.json"), encoding="utf-8") as fh:
            latest = json.load(fh)
        assert {p["key"]: p["totals"] for p in latest["periods"]}["1405-06"] == {p["key"]: p["totals"] for p in dash["periods"]}["1405-06"]
        assert set(res["summary"]["archive"]) == {"1401", "1405"}
