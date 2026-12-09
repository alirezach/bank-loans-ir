"""Entity table, the name-to-ID crosswalk, and the form a person fills for the rest."""
from __future__ import annotations

import csv
import os
from collections import Counter, defaultdict

import pandas as pd

from .ids import LEGAL, NATURAL, parse_nid
from .jalali import parse_jdate
from .resolve import EXACT
from .textnorm import clean_text, name_key, tight_key

REVIEW_SHEETS = {"unmatched": "بدون تطبیق", "suggested": "پیشنهادی", "ambiguous": "مبهم", "groups": "گروه‌های بدون شناسه"}
DECISION_COL, NOTE_COL = "شناسهٔ ملی درست (یا «رد»)", "یادداشت"
REJECT_WORDS = {"رد", "reject", "x", "-"}


def confidence(method: str) -> str:
    if method in EXACT:
        return "exact"
    if method.endswith("_fuzzy"):
        return "suggested"
    return "none"


def _best(counter: Counter) -> str | None:
    return counter.most_common(1)[0][0] if counter else None


def build_entities(exp: pd.DataFrame, facts: dict) -> pd.DataFrame:
    seen_c: dict[str, Counter] = defaultdict(Counter)
    seen_g: dict[str, Counter] = defaultdict(Counter)
    for seen, ids, names in ((seen_c, exp["customer_id"], exp["customer_name"]),
                             (seen_g, exp["group_id"], exp["group_name"])):
        for eid, name in zip(ids, names):
            counter = seen[eid]
            if isinstance(name, str):
                counter[name] += 1
    rows = []
    for eid in sorted(set(seen_c) | set(seen_g) | set(facts)):
        f = facts.get(eid)
        raw_c = [n for n, _ in seen_c[eid].most_common(6)] if eid in seen_c else []
        raw_g = [n for n, _ in seen_g[eid].most_common(6)] if eid in seen_g else []
        if f:
            ranked = [n for n, _ in f["names"].most_common()]
            name = ranked[0] if ranked else (raw_c or raw_g or [""])[0]
            kind, ok = f["kind"], f["ok"]
            reg_date, _ = parse_jdate(_best(f["reg_date"]))
            rec = dict(nid=eid if kind == LEGAL else None, reg_no=_best(f["reg_no"]), reg_date=reg_date or _best(f["reg_date"]),
                       reg_place=_best(f["reg_place"]), in_registry_sheet=bool(f["listed"]))
        else:
            ranked, name = [], (raw_c or raw_g or [""])[0]
            kind, ok = None, None
            rec = dict(nid=None, reg_no=None, reg_date=None, reg_place=None, in_registry_sheet=False)
        alts, used = [], {tight_key(name)}
        for cand in [*ranked, *raw_c, *raw_g]:
            key = tight_key(cand)
            if key and key not in used:
                used.add(key)
                alts.append(clean_text(cand))
        roles = sorted(({"borrower"} if eid in seen_c else set()) | ({"group"} if eid in seen_g else set()))
        rows.append(dict(entity_id=eid, kind=kind or "unknown", checksum_ok=ok, name=clean_text(name),
                         other_names=" | ".join(alts[:5]), roles="|".join(roles), **rec))
    return pd.DataFrame(rows)


def build_name_map(exp: pd.DataFrame, entities: pd.DataFrame) -> pd.DataFrame:
    """The crosswalk: every spelling a bank used in a quarter, and the ID it was given."""
    names = dict(zip(entities["entity_id"], entities["name"]))
    exp = exp.assign(_fac=exp["net_eff"].where(exp["kind"] == "fac"), _com=exp["net_eff"].where(exp["kind"] == "com"))
    cust = (exp.assign(customer_name=exp["customer_name"].fillna(""), customer_candidates=exp["customer_candidates"].fillna(""))
            .groupby(["period", "bank_id", "customer_name", "customer_id", "customer_method", "customer_candidates"], dropna=False)
            .agg(score=("customer_score", "max"), group_name=("group_name", "first"), rows=("row_no", "size"),
                 net_fac=("_fac", "sum"), net_com=("_com", "sum")).reset_index()
            .rename(columns={"customer_name": "name_raw", "customer_id": "entity_id", "customer_method": "method",
                             "customer_candidates": "candidates"}))
    cust["role"] = "customer"
    grp = (exp.assign(group_name=exp["group_name"].fillna(""))
           .groupby(["period", "bank_id", "group_name", "group_id", "group_method"], dropna=False)
           .agg(rows=("row_no", "size"), net_fac=("_fac", "sum"), net_com=("_com", "sum")).reset_index()
           .rename(columns={"group_name": "name_raw", "group_id": "entity_id", "group_method": "method"}))
    grp["role"], grp["candidates"], grp["score"], grp["group_name"] = "group", "", None, None
    out = pd.concat([cust, grp], ignore_index=True)
    out["score"] = pd.to_numeric(out["score"], errors="coerce")
    out["confidence"] = out["method"].map(confidence)
    out["entity_name"] = out["entity_id"].map(names)
    out["name_key"] = out["name_raw"].map(name_key)
    cols = ["role", "period", "bank_id", "name_raw", "entity_id", "entity_name", "method", "confidence", "score",
            "candidates", "group_name", "rows", "net_fac", "net_com", "name_key"]
    return out[cols].sort_values(["role", "period", "bank_id", "name_raw"]).reset_index(drop=True)


def write_review_form(name_map: pd.DataFrame, entities: pd.DataFrame, banks, path: str) -> dict:
    """An Excel form listing what the machine could not settle, largest exposure first."""
    import xlsxwriter
    names = dict(zip(entities["entity_id"], entities["name"]))
    nm = name_map.copy()
    nm["exposure"] = nm["net_fac"].fillna(0).astype("float") + nm["net_com"].fillna(0).astype("float")
    agg = (nm.groupby(["role", "bank_id", "name_raw", "name_key", "entity_id", "method", "confidence", "candidates"], dropna=False)
           .agg(periods=("period", lambda s: "، ".join(sorted(set(s)))), rows=("rows", "sum"), exposure=("exposure", "max"),
                group_name=("group_name", "first"), score=("score", "max")).reset_index()
           .sort_values("exposure", ascending=False))

    def cand_text(text):
        parts = []
        for item in filter(None, (text or "").split("; ")):
            nid, _, score = item.partition(":")
            parts.append(f"{nid} · {names.get(nid, '?')} · {score}")
        return parts + [""] * (3 - len(parts))

    book = xlsxwriter.Workbook(path)
    head = book.add_format({"bold": True, "bg_color": "#E8EDF2", "border": 1, "text_wrap": True, "valign": "top"})
    fill = book.add_format({"bg_color": "#FFF7D6", "border": 1})
    text = book.add_format({"num_format": "@"})
    money = book.add_format({"num_format": "#,##0.00"})
    counts = {}

    def sheet(title, frame, columns, getters):
        ws = book.add_worksheet(title)
        ws.right_to_left()
        ws.freeze_panes(1, 0)
        for c, col in enumerate(columns):
            ws.write(0, c, col, head)
        for r, row in enumerate(frame.itertuples(index=False), start=1):
            for c, get in enumerate(getters):
                value = get(row)
                if isinstance(value, float) and value != value:
                    value = None
                if columns[c] in (DECISION_COL, NOTE_COL):
                    ws.write_blank(r, c, None, fill)
                elif isinstance(value, float):
                    ws.write_number(r, c, value, money)
                else:
                    ws.write_string(r, c, "" if value is None else str(value), text)
        widths = {"نام در فایل بانک": 46, "ذینفع واحد": 34, DECISION_COL: 26, NOTE_COL: 30}
        for c, col in enumerate(columns):
            ws.set_column(c, c, widths.get(col, 30 if "نامزد" in col or "پیشنهاد" in col else 14))
        ws.autofilter(0, 0, max(len(frame), 1), len(columns) - 1)
        counts[title] = len(frame)

    base_cols = ["نقش", "کد بانک", "بانک", "نام در فایل بانک", "ذینفع واحد", "فصل‌ها", "ردیف", "بیشترین مانده (همت)"]
    base_get = [lambda r: "مشتری" if r.role == "customer" else "ذینفع واحد", lambda r: r.bank_id,
                lambda r: banks.name(r.bank_id), lambda r: r.name_raw, lambda r: r.group_name,
                lambda r: r.periods, lambda r: float(r.rows), lambda r: float(r.exposure) / 1e13]
    cust = agg[agg["role"] == "customer"]
    sheet(REVIEW_SHEETS["unmatched"], cust[cust["method"] == "none"],
          base_cols + ["نامزد ۱", "نامزد ۲", "نامزد ۳", DECISION_COL, NOTE_COL],
          base_get + [lambda r: cand_text(r.candidates)[0], lambda r: cand_text(r.candidates)[1],
                      lambda r: cand_text(r.candidates)[2], lambda r: None, lambda r: None])
    sheet(REVIEW_SHEETS["suggested"], cust[cust["confidence"] == "suggested"],
          base_cols + ["شناسهٔ پیشنهادی", "نام پیشنهادی", "امتیاز شباهت", DECISION_COL, NOTE_COL],
          base_get + [lambda r: r.entity_id, lambda r: names.get(r.entity_id, ""), lambda r: float(r.score or 0),
                      lambda r: None, lambda r: None])
    sheet(REVIEW_SHEETS["ambiguous"], cust[cust["method"] == "ambiguous"],
          base_cols + ["نامزدها (شناسه و شمار تکرار)", DECISION_COL, NOTE_COL],
          base_get + [lambda r: r.candidates, lambda r: None, lambda r: None])
    sheet(REVIEW_SHEETS["groups"], agg[(agg["role"] == "group") & (agg["method"] == "none")],
          base_cols + [DECISION_COL, NOTE_COL], base_get + [lambda r: None, lambda r: None])

    ws = book.add_worksheet("راهنما")
    ws.right_to_left()
    ws.set_column(0, 0, 120)
    for r, line in enumerate([
        "این فرم نام‌هایی را فهرست می‌کند که برنامه نتوانست با اطمینان به شناسهٔ ملی وصل کند.",
        "ردیف‌ها به ترتیب بزرگ‌ترین مانده آمده‌اند؛ از بالا شروع کنید.",
        f"در ستون زرد «{DECISION_COL}» شناسهٔ ملی ۱۱ رقمی (یا کد ملی ۱۰ رقمی) را بنویسید.",
        "برای ردکردن یک پیشنهاد، در همان ستون بنویسید: رد",
        "ردیفی که خالی بماند دست‌نخورده می‌ماند: «بدون تطبیق» بی‌شناسه می‌ماند و «پیشنهادی» با برچسب پیشنهادی.",
        "پس از پرکردن: bank-loans-ir apply-review <این فایل>  و سپس  bank-loans-ir build",
        "تصمیم‌ها در config/manual/overrides.csv ذخیره می‌شوند و در هر اجرای بعدی، برای همهٔ فصل‌ها، اعمال می‌شوند.",
        "ستون «کد بانک» را نگه دارید: تصمیم فقط برای همان بانک اعمال می‌شود. برای اعمال در همهٔ بانک‌ها آن را خالی کنید.",
    ]):
        ws.write_string(r, 0, line)
    book.close()
    return counts


def apply_review(form_path: str, overrides_path: str) -> int:
    """Copy filled decisions from the Excel form into overrides.csv. Returns how many."""
    import openpyxl
    wb = openpyxl.load_workbook(form_path, read_only=True, data_only=True)
    decisions = []
    for title in REVIEW_SHEETS.values():
        if title not in wb.sheetnames:
            continue
        rows = wb[title].iter_rows(values_only=True)
        header = [clean_text(c) for c in next(rows)]
        col = {name: i for i, name in enumerate(header)}
        d_idx = col.get(clean_text(DECISION_COL))
        if d_idx is None:
            continue
        for row in rows:
            decision = clean_text(row[d_idx]) if d_idx < len(row) else ""
            if not decision:
                continue
            role = "group" if clean_text(row[col["نقش"]]) == "ذینفع واحد" else "customer"
            nid = "" if decision in REJECT_WORDS else parse_nid(decision).value
            if nid is None:
                raise ValueError(f"{title}: {decision!r} is not a valid ID (name {row[col['نام در فایل بانک']]!r})")
            note = clean_text(row[col[clean_text(NOTE_COL)]]) if clean_text(NOTE_COL) in col else ""
            decisions.append(dict(role=role, bank_id=clean_text(row[col["کد بانک"]]),
                                  name=clean_text(row[col["نام در فایل بانک"]]), nid=nid, note=note))
    existing = []
    if os.path.exists(overrides_path):
        with open(overrides_path, encoding="utf-8-sig") as fh:
            existing = list(csv.DictReader(fh))
    merged = {(r["role"], r["bank_id"], name_key(r["name"])): r for r in existing if r.get("name")}
    for r in decisions:
        merged[(r["role"], r["bank_id"], name_key(r["name"]))] = r
    os.makedirs(os.path.dirname(overrides_path) or ".", exist_ok=True)
    with open(overrides_path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["role", "bank_id", "name", "nid", "note"])
        w.writeheader()
        w.writerows(merged.values())
    return len(decisions)
