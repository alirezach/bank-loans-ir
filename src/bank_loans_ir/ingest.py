"""Manifest -> parsed tables. Decides which file speaks for each bank and quarter."""
from __future__ import annotations

import csv
import hashlib
import os
import pickle
import re
from collections import defaultdict

import pandas as pd

from . import schema
from .banks import Banks, hints_from_filename
from .ids import parse_nid
from .jalali import jdate_to_iso, parse_jdate
from .parse import Issue, Parsed, parse_workbook
from .readers import NotExcel, sniff

_LEADING_INT = re.compile(r"^\s*(\d{1,3})\b")
PARSER_VERSION = "4"
_PARSER_SOURCES = ("parse.py", "schema.py", "readers.py", "numbers.py", "textnorm.py", "jalali.py")


def parser_stamp() -> str:
    """Names the code a cached parse came from.

    A parse kept from an earlier run is only as good as the reader and the column contract
    that made it. The stamp covers their source, so any change to them makes every cached
    parse stale without anybody having to remember a version number.
    """
    h = hashlib.sha1(PARSER_VERSION.encode())
    here = os.path.dirname(os.path.abspath(__file__))
    for name in _PARSER_SOURCES:
        with open(os.path.join(here, name), "rb") as fh:
            h.update(fh.read())
    return h.hexdigest()[:12]


def sha256_of(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_manifests(paths: list[str]) -> list[dict]:
    rows = []
    for path in paths:
        with open(path, encoding="utf-8") as fh:
            rows.extend(csv.DictReader(fh))
    return rows


def _issue(file_id, rule, severity, detail="", sheet="", count=1):
    return dict(file_id=file_id, sheet=sheet, rule=rule, severity=severity, count=count, detail=detail)


def plan_files(manifest: list[dict], banks: Banks, root: str = ".") -> tuple[list[dict], list[dict]]:
    """Give every manifest row a status. Nothing is parsed here.

    active       the file that speaks for its bank and quarter
    superseded   an older file for the same bank and quarter
    duplicate    the same bytes listed twice in one quarter
    misfiled     the same bytes listed under another quarter as well
    not_fetched  listed on the site, but the file is not on this machine (yet)
    no_file      the list entry does not lead to a file
    failed       downloaded, but not a readable workbook
    wrong_dataset  readable, but a file of another dataset (set after parsing)

    The same bytes for two banks of one quarter are kept for both: it is how two banks with
    nothing to report send the same empty form. Whether such a file holds amounts is checked
    after parsing (shared_file_has_amounts).
    """
    files, issues = [], []
    for row in manifest:
        fid = f"{row['dataset']}:{row['period']}:{row['page_id']}"
        rec = dict(file_id=fid, dataset=row["dataset"], period=row["period"], page_id=str(row["page_id"]),
                   label=row["label"], published=row.get("published", ""), size_label=row.get("size_label", ""),
                   orig_name=row.get("orig_name", ""), file_url=row.get("file_url", ""),
                   local_path=row.get("local_path", ""), bank_id=banks.match(row["label"]),
                   sha256="", size_bytes=0, ext="", status="", note=row.get("note", ""))
        if rec["bank_id"] is None:
            issues.append(_issue(fid, "unknown_bank_label", "error", row["label"]))
        fperiod, fbank = hints_from_filename(rec["orig_name"])
        rec["fname_period"], rec["fname_bank"] = fperiod or "", fbank or ""
        if fbank and rec["bank_id"] and fbank != rec["bank_id"]:
            issues.append(_issue(fid, "bank_differs_from_filename", "warn",
                                 f"list says {rec['bank_id']}, file name says {fbank}"))
        path = os.path.join(root, rec["local_path"]) if rec["local_path"] else ""
        if not path or not os.path.exists(path):
            # 'fetched' with no file here: downloaded on another machine, not on this one yet.
            if (row.get("state") or "").strip() in ("pending", "fetched"):
                rec["status"] = "not_fetched"
            else:
                rec["status"] = "no_file"
                issues.append(_issue(fid, "list_entry_without_file", "warn", rec["note"] or "nothing downloaded"))
        else:
            rec["sha256"], rec["size_bytes"] = sha256_of(path), os.path.getsize(path)
            try:
                rec["ext"] = sniff(path)
            except NotExcel as exc:
                rec["status"] = "failed"
                issues.append(_issue(fid, "not_excel", "error", str(exc)))
        files.append(rec)

    def slot(r):
        return (r["dataset"], r["period"], r["bank_id"])

    live = [r for r in files if not r["status"]]
    by_slot = defaultdict(list)
    for r in live:
        by_slot[slot(r)].append(r)
    by_sha = defaultdict(list)
    for r in live:
        by_sha[r["sha256"]].append(r)

    # The same bytes listed under two quarters: one of the listings is wrong.
    for sha, group in by_sha.items():
        if len(group) < 2:
            continue
        same_slot = defaultdict(list)
        for r in group:
            same_slot[slot(r)].append(r)
        for rows_ in same_slot.values():
            for r in sorted(rows_, key=_age)[1:]:
                r["status"] = "duplicate"
                issues.append(_issue(r["file_id"], "duplicate_listing", "info", "same file listed twice in one quarter"))
        owners = [rows_[0] for rows_ in same_slot.values()]
        if len(owners) < 2:
            continue
        if len({(r["dataset"], r["period"]) for r in owners}) == 1:
            for r in owners:
                others = ", ".join(o["file_id"] for o in owners if o is not r)
                issues.append(_issue(r["file_id"], "same_file_for_two_banks", "info",
                                     f"identical to {others} (another bank, same quarter)"))
            continue

        def score(r):
            others = sum(1 for o in by_slot[slot(r)] if o["sha256"] != sha)
            hinted = bool(r["fname_period"]) and r["fname_period"] == r["period"]
            return (others == 0, hinted)
        ranked = sorted(owners, key=lambda r: (score(r), r["period"]), reverse=True)
        keep, rest = ranked[0], ranked[1:]
        sure = score(keep) > score(rest[0])
        for r in rest:
            r["status"] = "misfiled"
            issues.append(_issue(r["file_id"], "same_file_in_two_quarters", "warn" if sure else "error",
                                 f"identical to {keep['file_id']}; kept under {keep['period']}"
                                 + ("" if sure else " (tie, please check)")))

    # Several different files for one bank and quarter: the newest listing wins.
    for rows_ in by_slot.values():
        cands = sorted([r for r in rows_ if not r["status"]], key=_age)
        for r in cands[:-1]:
            r["status"] = "superseded"
            issues.append(_issue(r["file_id"], "revised_file", "info",
                                 f"replaced by {cands[-1]['file_id']} published {cands[-1]['published']}"))
        if cands:
            cands[-1]["status"] = "active"
    return files, issues


def _age(r):
    return (r.get("published") or "", int(r["page_id"]))


def load_manual(root: str, name: str) -> dict:
    """config/manual/<name>: per-file decisions, keyed by page_id."""
    path = os.path.join(root, "config", "manual", name)
    out: dict = defaultdict(list)
    if os.path.exists(path):
        with open(path, encoding="utf-8-sig") as fh:
            for row in csv.DictReader(fh):
                if (row.get("page_id") or "").strip():
                    out[row["page_id"].strip()].append(row)
    return out


def _parse_cached(path: str, sha: str, cache_dir: str | None, stamp: str | None = None,
                  column_fixes=()) -> Parsed:
    fixes = tuple(column_fixes)
    tag = ("." + hashlib.sha1(repr(fixes).encode()).hexdigest()[:8]) if fixes else ""
    if cache_dir:
        os.makedirs(cache_dir, exist_ok=True)
        cached = os.path.join(cache_dir, f"{sha}{tag}.{stamp or parser_stamp()}.pkl")
        if os.path.exists(cached):
            with open(cached, "rb") as fh:
                return pickle.load(fh)
    parsed = parse_workbook(path, column_fixes=fixes)
    if cache_dir:
        with open(cached, "wb") as fh:
            pickle.dump(parsed, fh)
    return parsed


def _drop_stale_parses(cache_dir: str | None, stamp: str) -> int:
    """Remove parses made by other code, so the cache does not grow with every change."""
    if not cache_dir or not os.path.isdir(cache_dir):
        return 0
    stale = [n for n in os.listdir(cache_dir) if n.endswith(".pkl") and not n.endswith(f".{stamp}.pkl")]
    for name in stale:
        os.remove(os.path.join(cache_dir, name))
    return len(stale)


def ingest(manifest_paths: list[str], banks: Banks, cache_dir: str | None = None, log=print,
           root: str = ".") -> dict:
    files, issues = plan_files(read_manifests(manifest_paths), banks, root)
    detail, ents, sums, sheets = [], [], [], []
    stamp = parser_stamp()
    _drop_stale_parses(cache_dir, stamp)
    column_fixes = load_manual(root, "column_fixes.csv")
    period_decisions = load_manual(root, "period_decisions.csv")
    shared: dict = defaultdict(list)
    for rec in files:
        rec.update(title_period="", n_fac=0, n_com=0, n_ent=0, n_sum=0, versions="")
        if rec["status"] != "active":
            continue
        fixes = [(r["kind"], r["field"], int(r["shift"])) for r in column_fixes.get(rec["page_id"], [])]
        parsed = _parse_cached(os.path.join(root, rec["local_path"]), rec["sha256"], cache_dir, stamp, fixes)
        fid = rec["file_id"]
        for i in parsed.issues:
            issues.append(_issue(fid, i.rule, i.severity, i.detail, i.sheet, i.count))
        for s in parsed.sheets:
            sheets.append(dict(file_id=fid, sheet=s.name, kind=s.kind or "", version=s.version,
                               header_row=s.header_row, n_rows=s.n_rows, fields="|".join(s.fields)))
        rec["versions"] = "|".join(sorted({f"{s.kind}:{s.version}" for s in parsed.sheets if s.kind}))
        rec["title_period"] = parsed.title_period or ""
        if not parsed.ok:
            rec["status"] = "wrong_dataset" if parsed.wrong_dataset else "failed"
            continue
        decided = {r["says"]: r for r in period_decisions.get(rec["page_id"], [])}
        for hint, rule in ((rec["title_period"], "period_differs_from_title"),
                           (rec["fname_period"], "period_differs_from_filename")):
            if hint and hint != rec["period"]:
                d = decided.get(hint)
                if d and d.get("decision") == "keep_listed":
                    issues.append(_issue(fid, rule, "info", f"listed under {rec['period']}, file says {hint}; "
                                         f"decided: keep {rec['period']} ({d.get('reason', '')})"))
                else:
                    issues.append(_issue(fid, rule, "error", f"listed under {rec['period']}, file says {hint}"))
        amounts = any(any(v for v in r[11:15] if isinstance(v, int)) for r in parsed.detail)
        shared[rec["sha256"]].append((fid, amounts))
        key = (fid, rec["dataset"], rec["bank_id"], rec["period"])
        detail.extend(key + row for row in parsed.detail)
        ents.extend(key + row for row in parsed.entities)
        sums.extend(key + row for row in parsed.summary)
        rec["n_fac"] = sum(1 for r in parsed.detail if r[0] == schema.FAC)
        rec["n_com"] = len(parsed.detail) - rec["n_fac"]
        rec["n_ent"], rec["n_sum"] = len(parsed.entities), len(parsed.summary)
        log(f"  parsed {fid} bank={rec['bank_id']} fac={rec['n_fac']} com={rec['n_com']} ent={rec['n_ent']}")

    for sha, owners in shared.items():
        if len(owners) > 1 and any(a for _, a in owners):
            for fid, _ in owners:
                issues.append(_issue(fid, "shared_file_has_amounts", "error",
                                     "the same file with amounts is counted for " + ", ".join(f for f, _ in owners)))
    head = ["file_id", "dataset", "bank_id", "period"]
    exp = _frame(detail, head + schema.DETAIL_COLUMNS)
    ent = _frame(ents, head + schema.ENT_COLUMNS)
    summ = _frame(sums, head + schema.SUM_COLUMNS)
    exp, more = _enrich_detail(exp)
    issues.extend(more)
    ent = _enrich_ids(ent, "nid_raw", "nid")
    summ = _enrich_ids(summ, "group_nid_raw", "group_nid")
    return dict(files=pd.DataFrame(files), sheets=pd.DataFrame(sheets), exposures=exp,
                entities_raw=ent, group_totals=summ, issues=pd.DataFrame(issues))


def _frame(rows: list[tuple], columns: list[str]) -> pd.DataFrame:
    """Build a frame column by column so that rials stay exact integers.

    Letting pandas infer the type would turn a money column with gaps into
    floats; Int64 keeps every rial and still allows missing values.
    """
    cols = list(zip(*rows)) if rows else [[] for _ in columns]
    data = {}
    for name, values in zip(columns, cols):
        if name in schema.MONEY_FIELDS:
            data[name] = pd.array(list(values), dtype="Int64")
        elif name in schema.FLOAT_FIELDS:
            data[name] = pd.array(list(values), dtype="Float64")
        elif name == "row_no":
            data[name] = pd.array(list(values), dtype="Int64")
        else:
            data[name] = pd.Series(list(values), dtype="object")
    return pd.DataFrame(data, columns=columns)


def _enrich_ids(df: pd.DataFrame, raw_col: str, out_col: str) -> pd.DataFrame:
    cache: dict = {}

    def one(v):
        if v not in cache:
            cache[v] = parse_nid(v)
        return cache[v]
    parsed = [one(v) for v in df[raw_col]]
    for suffix, values in (("", [p.value for p in parsed]), ("_kind", [p.kind for p in parsed]),
                           ("_ok", [p.checksum_ok for p in parsed]), ("_note", [p.note for p in parsed])):
        df[out_col + suffix] = pd.Series(values, dtype="object", index=df.index)
    return df


def _enrich_detail(exp: pd.DataFrame) -> tuple[pd.DataFrame, list[dict]]:
    issues = []
    exp = _enrich_ids(exp, "customer_nid_raw", "customer_nid_given")
    exp = _enrich_ids(exp, "group_nid_raw", "group_nid_given")
    cache: dict = {}

    def jd(v):
        if v not in cache:
            cache[v] = parse_jdate(v)
        return cache[v]
    dates = [jd(v) for v in exp["contract_date_raw"]]
    jdates = [d[0] for d in dates]
    iso: dict = {}
    exp["contract_jdate"] = pd.Series(jdates, dtype="object", index=exp.index)
    exp["contract_date_note"] = pd.Series([d[1] for d in dates], dtype="object", index=exp.index)
    exp["contract_gdate"] = pd.Series([iso.setdefault(j, jdate_to_iso(j)) if j else None for j in jdates],
                                      dtype="object", index=exp.index)
    codes = [int(m.group(1)) if isinstance(v, str) and (m := _LEADING_INT.match(v)) else None
             for v in exp["type_raw"]]
    exp["type_code"] = pd.array(codes, dtype="Int64")
    # Early templates have no «خالص تسهیلات» column; the outstanding balance stands in for it.
    balance = exp["bal_current"].fillna(0) + exp["bal_npl"].fillna(0)
    derived = exp["net"].isna() & (exp["bal_current"].notna() | exp["bal_npl"].notna())
    exp["net_eff"] = exp["net"].where(~derived, balance)
    exp["net_is_derived"] = derived.astype(bool)
    parts = exp["npl_overdue"].fillna(0) + exp["npl_deferred"].fillna(0) + exp["npl_doubtful"].fillna(0)
    has_parts = exp[["npl_overdue", "npl_deferred", "npl_doubtful"]].notna().any(axis=1)
    exp["npl_eff"] = exp["bal_npl"].where(exp["bal_npl"].notna(), parts.where(has_parts))
    for (fid, kind), part in exp.groupby(["file_id", "kind"]):
        bad = part[part["contract_jdate"].isna() & part["contract_date_note"].notna()]
        if len(bad):
            sample = ", ".join(map(repr, bad["contract_date_raw"].head(5)))
            issues.append(_issue(fid, "unreadable_contract_date", "warn", sample, kind, len(bad)))
        two = int((part["contract_date_note"] == "two_digit_year").sum())
        if two:
            issues.append(_issue(fid, "two_digit_year_in_date", "info", "13xx assumed", kind, two))
    return exp, issues
