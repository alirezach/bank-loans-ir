"""Command line: bank-loans-ir crawl | build | status | apply-review | board-template | board-import | fx-update."""
from __future__ import annotations

import argparse
import collections
import csv
import glob
import json
import os
import sys


def _salt_from_env(root: str) -> None:
    """On CI the pseudonym key comes from a secret, so natural persons keep the same pseudonym between runs."""
    path = os.path.join(root, "config", "manual", ".salt")
    if os.environ.get("BANK_LOANS_IR_SALT") and not os.path.exists(path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(os.environ["BANK_LOANS_IR_SALT"].strip())


def cmd_crawl(a) -> int:
    from .crawl import crawl
    from .pipeline import load_config
    rep = crawl(load_config(a.root), a.root, a.dataset, a.year, not a.no_download, a.limit)
    print(f"quarters read {rep['quarters']}, files listed {rep['listed']}, new {rep['new']}, "
          f"downloaded {rep['downloaded']}, without file {rep['no_file']}, failed {rep['failed']}")
    for note in rep["notes"]:
        print("  !", note)
    # A run that reached nothing must not look like a run with nothing new.
    if rep["stopped"] and rep["downloaded"]:
        print(f"the site stopped answering part way; the {rep['downloaded']} files downloaded before that are kept",
              file=sys.stderr)
        return 1
    if rep["stopped"] or rep["quarters"] == 0:
        print("the site could not be read; nothing else was done", file=sys.stderr)
        return 1
    if rep["failed"] and not rep["downloaded"]:
        print("the lists were read, but every download failed", file=sys.stderr)
        return 1
    return 0


def cmd_build(a) -> int:
    from .pipeline import build
    _salt_from_env(a.root)
    build(a.root, db=not a.no_db)
    return 0


def cmd_status(a) -> int:
    from .banks import Banks
    banks_path = os.path.join(a.root, "config", "banks.csv")
    banks = Banks(banks_path) if os.path.exists(banks_path) else None
    for path in sorted(glob.glob(os.path.join(a.root, "data", "manifest", "*.csv"))):
        with open(path, encoding="utf-8-sig") as fh:
            rows = list(csv.DictReader(fh))
        print(os.path.basename(path))
        by = collections.defaultdict(collections.Counter)
        for r in rows:
            c = by[r["period"]]
            c["listed"] += 1
            if (r.get("state") or "") == "no_file":
                c["no_file"] += 1
            elif r.get("local_path") and os.path.exists(os.path.join(a.root, r["local_path"])):
                c["here"] += 1
            else:
                c["to_fetch"] += 1   # pending, or fetched on another machine
        by["all    "] = sum(by.values(), collections.Counter())
        for period in sorted(by):
            c = by[period]
            print(f"  {period}  listed {c['listed']:>3}  on this machine {c['here']:>3}  "
                  f"to fetch {c['to_fetch']:>3}  no_file {c['no_file']:>2}")
        unknown = sorted({r["label"] for r in rows if banks.match(r["label"]) is None}) if banks else []
        if unknown:
            print("  labels that match no bank, add them to config/banks.csv: " + " | ".join(unknown))
    summary = os.path.join(a.root, "data", "out", "summary.json")
    if os.path.exists(summary):
        with open(summary, encoding="utf-8") as fh:
            s = json.load(fh)
        print(f"last build: {s['files_active']} files, {s['rows']:,} rows, {s['legal_ids']:,} legal IDs, "
              f"review form {s['review_form']}")
    return 0


def cmd_apply_review(a) -> int:
    from .entities import apply_review
    n = apply_review(a.form, os.path.join(a.root, "config", "manual", "overrides.csv"))
    print(f"{n} decisions written to config/manual/overrides.csv; run `bank-loans-ir build` to apply them")
    return 0


def cmd_board_template(a) -> int:
    from .board import write_templates
    made = write_templates(os.path.join(a.root, "data", "board"))
    print("created:" if made else "templates already exist", *made)
    return 0


def cmd_board_import(a) -> int:
    from .board import BoardError, import_csv
    try:
        added, replaced = import_csv(a.table, a.file, os.path.join(a.root, "data", "board"))
    except BoardError as exc:
        print("rejected:", exc, file=sys.stderr)
        return 2
    print(f"{a.table}: {added} added, {replaced} replaced; run `bank-loans-ir build` to load them")
    return 0


def cmd_fx_update(a) -> int:
    from .fx import update
    series = update(os.path.join(a.root, "data", "fx", "USD2Rials.csv"))
    print("USD series up to", series.last_date)
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="bank-loans-ir", description="Archive and clean the Central Bank of Iran's large-exposure disclosures.")
    p.add_argument("--root", default=".", help="repository root (default: current directory)")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("crawl", help="read the lists on cbi.ir and download new files")
    s.add_argument("--dataset", default="large_current")
    s.add_argument("--year", type=int, action="append", help="Jalali year; repeat for several")
    s.add_argument("--no-download", action="store_true", help="only refresh the manifest")
    s.add_argument("--limit", type=int, help="stop after this many downloads")
    s.set_defaults(fn=cmd_crawl)
    s = sub.add_parser("build", help="parse, match IDs, validate and write data/out")
    s.add_argument("--no-db", action="store_true", help="skip the SQLite file")
    s.set_defaults(fn=cmd_build)
    sub.add_parser("status", help="what is listed, fetched and built").set_defaults(fn=cmd_status)
    s = sub.add_parser("apply-review", help="turn a filled review form into manual overrides")
    s.add_argument("form")
    s.set_defaults(fn=cmd_apply_review)
    sub.add_parser("board-template", help="create empty CSVs for board members and ownership").set_defaults(fn=cmd_board_template)
    s = sub.add_parser("board-import", help="validate a CSV and merge it into data/board")
    s.add_argument("table", choices=["persons", "roles", "ownership"])
    s.add_argument("file")
    s.set_defaults(fn=cmd_board_import)
    sub.add_parser("fx-update", help="refresh the USD series from alirezach/usd2Rials-tracker").set_defaults(fn=cmd_fx_update)
    a = p.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    raise SystemExit(main())
