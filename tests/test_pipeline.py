"""The parser on excerpts of two real bank files, then the whole pipeline on them."""
import csv
import json
import os
import re
import shutil
import sqlite3
import tempfile

import openpyxl

from bank_loans_ir import board, entities
from bank_loans_ir.pipeline import build
from bank_loans_ir.textnorm import clean_text
from snapshot import snapshot

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
FIX = os.path.join(HERE, "fixtures")
NEW, OLD = "sina_1405-06_excerpt.xlsx", "sina_1401-03_excerpt.xlsx"
TEN = "[0-9]" * 10
with open(os.path.join(FIX, "expected.json"), encoding="utf-8") as _fh:
    EXPECTED = json.load(_fh)


def test_parser_reads_the_2026_layout_as_pinned():
    assert snapshot(os.path.join(FIX, NEW)) == EXPECTED[NEW]


def test_parser_reads_the_2022_layout_as_pinned():
    assert snapshot(os.path.join(FIX, OLD)) == EXPECTED[OLD]


def _root(tmp):
    os.makedirs(os.path.join(tmp, "config", "manual"))
    os.makedirs(os.path.join(tmp, "data", "manifest"))
    os.makedirs(os.path.join(tmp, "data", "fx"))
    for name in ("banks.csv", "datasets.toml"):
        shutil.copy(os.path.join(REPO, "config", name), os.path.join(tmp, "config", name))
    with open(os.path.join(tmp, "data", "manifest", "large_current.csv"), "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["dataset", "period", "page_id", "label", "published", "size_label", "orig_name", "file_url",
                    "local_path", "state", "note"])
        w.writerow(["large_current", "1405-06", "36428", "بانک سینا", "1405/07/28", "", "140506-59.xlsx",
                    "https://cbi.ir/page/36428.aspx", os.path.join(FIX, NEW), "fetched", ""])
        w.writerow(["large_current", "1401-03", "25152", "بانک سینا", "", "", "", "https://cbi.ir/page/25152.aspx",
                    os.path.join(FIX, OLD), "fetched", ""])
    with open(os.path.join(tmp, "data", "fx", "USD2Rials.csv"), "w", encoding="utf-8") as fh:
        fh.write("date_pr,date_gr,source,price_avg\n1401/03/31,2022-06-21,test,319450\n1405/06/31,2026-09-22,test,2340400\n")


def test_whole_pipeline_on_the_excerpts():
    with tempfile.TemporaryDirectory() as tmp:
        _root(tmp)
        res = build(tmp, db=True, log=lambda *_: None)
        out = os.path.join(tmp, "data", "out")
        db = os.path.join(out, "bank-loans-ir.sqlite")
        assert res["summary"]["rows"] == EXPECTED[NEW]["detail_rows"] + EXPECTED[OLD]["detail_rows"]
        con = sqlite3.connect(db)
        try:
            q = lambda sql, *a: con.execute(sql, a).fetchall()  # noqa: E731
            # amounts are integers, and they add up to exactly what the parser read
            assert {r[0] for r in q("SELECT DISTINCT typeof(net) FROM exposures")} <= {"integer", "null"}
            assert q("SELECT SUM(net) FROM exposures WHERE period = '1405-06'")[0][0] == EXPECTED[NEW]["net_total"]
            # no national code of a natural person anywhere it could leak
            assert q(f"SELECT COUNT(*) FROM exposures WHERE customer_id GLOB '{TEN}' OR group_id GLOB '{TEN}'")[0][0] == 0
            assert q(f"SELECT COUNT(*) FROM entities WHERE nid GLOB '{TEN}'")[0][0] == 0
            ids_seen = [i for (i,) in q("SELECT customer_id FROM exposures UNION SELECT group_id FROM exposures") if i]
            assert ids_seen and not [i for i in ids_seen if re.search(r"(?<!\d)\d{10}(?!\d)", i)]
            # dollars come from the series, at the quarter's last day
            assert dict(q("SELECT period, usd_rial FROM fx_period_end")) == {"1401-03": 319450, "1405-06": 2340400}
            # every extracted ID is an 11-digit legal ID
            with open(os.path.join(out, "legal_ids.csv"), encoding="utf-8-sig") as fh:
                ids = [r["nid"] for r in csv.DictReader(fh)]
            assert ids and all(len(i) == 11 and i.isdigit() for i in ids)

            # board members: a person on the board of a borrower inherits that borrower's debt
            company, owed = q("SELECT customer_id, SUM(net_eff) FROM exposures WHERE period = '1405-06' AND kind = 'fac' "
                              "AND length(customer_id) = 11 AND customer_id GLOB '[0-9]*' GROUP BY 1 ORDER BY 2 DESC LIMIT 1")[0]
        finally:
            con.close()
        board_dir = os.path.join(tmp, "data", "board")
        src = os.path.join(tmp, "in.csv")
        with open(src, "w", encoding="utf-8") as fh:
            fh.write("person_id,kind,name,nid,source,source_id\nP:test:1,natural,عضو آزمایشی,,test,1\n")
        assert board.import_csv("persons", src, board_dir) == (1, 0)
        with open(src, "w", encoding="utf-8") as fh:
            fh.write("company_nid,person_id,role_title,is_board,source\n" f"{company},P:test:1,عضو هیئت مدیره,1,test\n")
        assert board.import_csv("roles", src, board_dir) == (1, 0)
        assert board.load_into_db(db, board_dir) == {"persons": 1, "roles": 1, "ownership": 0}
        con = sqlite3.connect(db)
        try:
            got = con.execute("SELECT SUM(net_fac) FROM v_person_exposure WHERE person_id = 'P:test:1' AND period = '1405-06'").fetchone()[0]
        finally:
            con.close()
        assert got == owed and owed > 0

        # a natural person's national code is refused at the door
        with open(src, "w", encoding="utf-8") as fh:
            fh.write("person_id,kind,name,nid,source,source_id\nP:test:2,natural,کسی,1234567891,test,2\n")
        try:
            board.import_csv("persons", src, board_dir)
        except board.BoardError:
            pass
        else:
            raise AssertionError("a national code of a natural person must be rejected")

        # the review form: type an ID next to an unmatched name, apply, rebuild, and the match is 'manual'
        form = os.path.join(out, "review_form.xlsx")
        wb = openpyxl.load_workbook(form)
        ws = wb[entities.REVIEW_SHEETS["unmatched"]]
        header = [clean_text(c.value) for c in ws[1]]
        assert ws.max_row >= 2, "the excerpts should leave some names unmatched"
        ws.cell(row=2, column=header.index(clean_text(entities.DECISION_COL)) + 1, value="10101862318")
        name = ws.cell(row=2, column=header.index("نام در فایل بانک") + 1).value
        wb.save(form)
        overrides = os.path.join(tmp, "config", "manual", "overrides.csv")
        assert entities.apply_review(form, overrides) == 1
        build(tmp, db=True, log=lambda *_: None)
        con = sqlite3.connect(db)
        try:
            rows = con.execute("SELECT DISTINCT customer_name, customer_method FROM exposures WHERE customer_id = '10101862318'").fetchall()
        finally:
            con.close()
        assert rows and all(m == "manual" for _, m in rows), (name, rows)
