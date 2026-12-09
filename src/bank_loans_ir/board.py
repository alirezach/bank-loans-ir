"""Board members, shareholders and ownership links.

The CSV files under data/board/ are the source of truth: the SQLite file is
rebuilt on every run, so anything typed straight into it would be lost.
A natural person is keyed by the source's own person id ('P:rasmio:123'),
never by a national code.
"""
from __future__ import annotations

import csv
import os
import sqlite3

from .ids import LEGAL, parse_nid

FIELDS = {
    "persons": ["person_id", "kind", "name", "nid", "source", "source_id"],
    "roles": ["company_nid", "person_id", "role_title", "is_board", "is_ceo", "is_chairman", "is_inspector",
              "representing_nid", "representing_name", "start_date", "end_date", "source", "source_url",
              "grade", "fetched_at"],
    "ownership": ["parent_nid", "child_nid", "share_pct", "relation", "period", "source", "source_url",
                  "grade", "fetched_at"],
}
KEYS = {
    "persons": ["person_id"],
    "roles": ["company_nid", "person_id", "role_title", "start_date"],
    "ownership": ["parent_nid", "child_nid", "period", "source"],
}


class BoardError(ValueError):
    pass


def _legal(value, what: str, line: int) -> str:
    nid = parse_nid(value)
    if nid.kind != LEGAL:
        raise BoardError(f"line {line}: {what} must be an 11-digit legal ID, got {value!r}")
    return nid.value


def _clean(kind: str, row: dict, line: int) -> dict:
    row = {k: (row.get(k) or "").strip() for k in FIELDS[kind]}
    if kind == "persons":
        if row["kind"] not in ("natural", "legal"):
            raise BoardError(f"line {line}: kind must be 'natural' or 'legal'")
        if not row["name"]:
            raise BoardError(f"line {line}: name is empty")
        if row["kind"] == "legal":
            row["nid"] = _legal(row["nid"] or row["person_id"], "nid", line)
            row["person_id"] = row["nid"]
        else:
            if row["nid"]:
                raise BoardError(f"line {line}: national codes of natural persons are not stored; leave nid empty")
            if not row["person_id"].startswith("P:"):
                raise BoardError(f"line {line}: a natural person's id must look like 'P:<source>:<id>'")
    elif kind == "roles":
        row["company_nid"] = _legal(row["company_nid"], "company_nid", line)
        if not row["person_id"]:
            raise BoardError(f"line {line}: person_id is empty")
        if row["representing_nid"]:
            row["representing_nid"] = _legal(row["representing_nid"], "representing_nid", line)
        if not row["source"]:
            raise BoardError(f"line {line}: source is empty")
    else:
        row["parent_nid"] = _legal(row["parent_nid"], "parent_nid", line)
        row["child_nid"] = _legal(row["child_nid"], "child_nid", line)
        if row["share_pct"]:
            share = float(row["share_pct"])
            if not 0 <= share <= 100:
                raise BoardError(f"line {line}: share_pct must be between 0 and 100")
        if not row["source"]:
            raise BoardError(f"line {line}: source is empty")
    return row


def _read(path: str) -> list[dict]:
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8-sig") as fh:
        return list(csv.DictReader(fh))


def write_templates(board_dir: str) -> list[str]:
    os.makedirs(board_dir, exist_ok=True)
    made = []
    for kind, fields in FIELDS.items():
        path = os.path.join(board_dir, f"{kind}.csv")
        if not os.path.exists(path):
            with open(path, "w", newline="", encoding="utf-8") as fh:
                csv.writer(fh).writerow(fields)
            made.append(path)
    return made


def import_csv(kind: str, src: str, board_dir: str) -> tuple[int, int]:
    """Validate `src` and merge it into data/board/<kind>.csv. Returns (added, replaced)."""
    if kind not in FIELDS:
        raise BoardError(f"unknown table {kind!r}; use one of {', '.join(FIELDS)}")
    write_templates(board_dir)
    target = os.path.join(board_dir, f"{kind}.csv")
    merged = {tuple(r.get(k, "") for k in KEYS[kind]): r for r in _read(target)}
    incoming = [_clean(kind, row, line) for line, row in enumerate(_read(src), start=2)]
    if kind == "roles":
        known = {r["person_id"] for r in _read(os.path.join(board_dir, "persons.csv"))}
        missing = sorted({r["person_id"] for r in incoming} - known)
        if missing:
            raise BoardError(f"roles refer to persons that are not in persons.csv: {', '.join(missing[:5])}")
    added = replaced = 0
    for row in incoming:
        key = tuple(row[k] for k in KEYS[kind])
        replaced += key in merged
        added += key not in merged
        merged[key] = row
    with open(target, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS[kind])
        w.writeheader()
        w.writerows({k: r.get(k, "") for k in FIELDS[kind]} for r in merged.values())
    return added, replaced


def load_into_db(db_path: str, board_dir: str) -> dict[str, int]:
    counts = {}
    con = sqlite3.connect(db_path)
    try:
        for kind, fields in FIELDS.items():
            rows = [_clean(kind, row, line) for line, row in enumerate(_read(os.path.join(board_dir, f"{kind}.csv")), 2)]
            marks = ", ".join("?" for _ in fields)
            con.executemany(f"INSERT OR REPLACE INTO {kind} ({', '.join(fields)}) VALUES ({marks})",
                            [tuple(r[f] if r[f] != "" else None for f in fields) for r in rows])
            counts[kind] = len(rows)
        con.commit()
    finally:
        con.close()
    return counts
