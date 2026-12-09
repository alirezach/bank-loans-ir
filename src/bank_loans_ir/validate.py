"""Checks that do not change data: they only say where a file disagrees with itself."""
from __future__ import annotations

import pandas as pd

from . import schema
from .jalali import period_end

RATE_MAX, TERM_MAX_MONTHS = 60, 480


def _issue(file_id, rule, severity, detail="", sheet="", count=1):
    return dict(file_id=file_id, sheet=sheet, rule=rule, severity=severity, count=int(count), detail=detail)


def control_totals(exp: pd.DataFrame, sums: pd.DataFrame) -> pd.DataFrame:
    """Detail rows added up per group, next to the bank's own summary sheet."""
    d = (exp.groupby(["file_id", "group_id", "kind"])["net_eff"].sum().unstack("kind")
         .reindex(columns=[schema.FAC, schema.COM]).rename(columns={schema.FAC: "detail_fac", schema.COM: "detail_com"}))
    n = exp.groupby(["file_id", "group_id"]).size().rename("n_rows")
    s = sums.groupby(["file_id", "group_id"]).agg(summary_fac=("net_fac", "sum"), summary_com=("net_com", "sum"),
                                                  summary_label=("group_name", "first"),
                                                  summary_rows=("row_no", "size"))
    j = d.join(s, how="outer").join(n).reset_index()
    for col in ("detail_fac", "detail_com", "summary_fac", "summary_com"):
        j[col] = j[col].fillna(0).astype("Int64")
    j["n_rows"] = j["n_rows"].fillna(0).astype("Int64")
    j["side"] = "both"
    j.loc[j["summary_rows"].isna(), "side"] = "detail_only"
    j.loc[j["n_rows"] == 0, "side"] = "summary_only"
    j["diff_fac"] = j["detail_fac"] - j["summary_fac"]
    j["diff_com"] = j["detail_com"] - j["summary_com"]
    tolerance = j["n_rows"] + 1  # each cell may have lost up to half a rial to rounding
    j["ok"] = (j["diff_fac"].abs() <= tolerance) & (j["diff_com"].abs() <= tolerance) & (j["side"] == "both")
    return j


SHIFT_RULES = {
    # rule: (threshold, how the share is measured)
    "numeric_currency": 0.20,
    "type_code_over_99": 0.05,
    "unreadable_contract_date": 0.05,
    "rate_zero": 0.90,
    "rate_over_100": 0.02,
    "total_twice_other": 0.05,
}


def column_shift_checks(exp: pd.DataFrame) -> list[dict]:
    """Warn when a sheet's values look like they sit one column off. Nothing is repaired or dropped."""
    out: list[dict] = []
    for (fid, kind), part in exp.groupby(["file_id", "kind"]):
        def share(mask, base):
            n = int(base.sum())
            return (int(mask.sum()) / n) if n else 0.0, int(mask.sum())

        def add(rule, ratio_hits, detail):
            ratio, hits = ratio_hits
            if hits and ratio > SHIFT_RULES[rule.removeprefix("column_shift_suspect_")]:
                out.append(_issue(fid, rule, "warn", detail, kind, hits))

        if "currency" in part:
            cur = part["currency"].dropna().astype(str).str.strip()
            is_num = pd.to_numeric(cur, errors="coerce").notna()
            add("column_shift_suspect_numeric_currency", share(is_num, pd.Series(True, index=cur.index)),
                "ارز عددی است: " + ", ".join(cur[is_num].head(3)))
        if "type_raw" in part:
            t = pd.to_numeric(part["type_raw"], errors="coerce")
            big = t > 99
            add("column_shift_suspect_type_code_over_99", share(big, t.notna()),
                "کد نوع بزرگ‌تر از ۹۹: " + ", ".join(str(int(v)) for v in t[big].dropna().drop_duplicates().head(3)))
        if "contract_date_raw" in part and "contract_jdate" in part:
            has_raw = part["contract_date_raw"].notna() & part["contract_date_raw"].astype(str).str.strip().ne("")
            bad = has_raw & part["contract_jdate"].isna()
            add("column_shift_suspect_unreadable_contract_date", share(bad, has_raw),
                "تاریخ قرارداد خوانده نشد: " + ", ".join(part.loc[bad, "contract_date_raw"].astype(str).head(3)))
        if kind == schema.FAC and "rate_pct" in part:
            r = part["rate_pct"]
            known = r.notna()
            add("column_shift_suspect_rate_zero", share(r.eq(0), known), "نرخ صفر در بیشتر ردیف‌ها")
            add("column_shift_suspect_rate_over_100", share(r > 100, known), "نرخ بیش از ۱۰۰: " + ", ".join(
                str(v) for v in r[r > 100].dropna().drop_duplicates().head(3)))
        if "col_total" in part and "col_other" in part:
            other = part["col_other"]
            has = other.notna() & (other > 0) & part["col_total"].notna()
            twice = has & ((part["col_total"] - 2 * other).abs() <= 20)
            add("column_shift_suspect_total_twice_other", share(twice, has), "جمع وثایق دو برابر «سایر» است")
    return out


def validate(exp: pd.DataFrame, sums: pd.DataFrame, files: pd.DataFrame) -> tuple[pd.DataFrame, list[dict]]:
    issues: list[dict] = []
    checks = control_totals(exp, sums)
    has_summary = set(sums["file_id"])
    for fid, part in checks.groupby("file_id"):
        if fid not in has_summary:
            issues.append(_issue(fid, "no_summary_sheet", "info", "control totals not possible"))
            continue
        bad = part[~part["ok"]]
        if len(bad):
            gap = int(bad["diff_fac"].abs().sum() + bad["diff_com"].abs().sum())
            worst = bad.reindex(bad["diff_fac"].abs().add(bad["diff_com"].abs()).sort_values(ascending=False).index).head(3)
            sample = "; ".join(f"{g}: Δfac={int(a)}, Δcom={int(b)}" for g, a, b in
                               zip(worst["group_id"], worst["diff_fac"], worst["diff_com"]))
            issues.append(_issue(fid, "detail_differs_from_summary", "warn",
                                 f"{len(bad)} of {len(part)} groups, {gap} rials in total. {sample}", count=len(bad)))

    ends = {p: period_end(p) for p in exp["period"].unique()}
    for fid, part in exp.groupby("file_id"):
        end = ends[part["period"].iloc[0]]
        fac = part[part["kind"] == schema.FAC]
        rules = [
            ("rate_out_of_range", "warn", fac["rate_pct"].notna() & ((fac["rate_pct"] < 0) | (fac["rate_pct"] > RATE_MAX)),
             fac, "rate_pct"),
            ("term_out_of_range", "warn", fac["term_months"].notna() & ((fac["term_months"] < 0) | (fac["term_months"] > TERM_MAX_MONTHS)),
             fac, "term_months"),
            ("contract_dated_after_quarter", "warn", part["contract_jdate"].notna() & (part["contract_jdate"] > end),
             part, "contract_jdate"),
            ("npl_parts_differ_from_npl", "warn",
             fac["bal_npl"].notna() & fac[["npl_overdue", "npl_deferred", "npl_doubtful"]].notna().any(axis=1)
             & ((fac["npl_overdue"].fillna(0) + fac["npl_deferred"].fillna(0) + fac["npl_doubtful"].fillna(0)
                 - fac["bal_npl"]).abs() > 3), fac, "bal_npl"),
            ("collateral_parts_differ_from_total", "info",
             part["col_total"].notna() & ((sum(part[c].fillna(0) for c in schema.COLLATERAL_PARTS) - part["col_total"]).abs() > 20),
             part, "col_total"),
            ("group_id_fails_checksum", "warn", part["group_nid_given_ok"].eq(False), part, "group_nid_given"),
            ("customer_id_fails_checksum", "warn", part["customer_nid_given_ok"].eq(False), part, "customer_nid_given"),
        ]
        for rule, severity, mask, frame, col in rules:
            mask = mask.fillna(False).astype(bool)
            hits = int(mask.sum())
            if hits:
                sample = ", ".join(str(v) for v in frame.loc[mask, col].dropna().drop_duplicates().head(5))
                issues.append(_issue(fid, rule, severity, sample, count=hits))
        for kind, sub in part.groupby("kind"):
            codes = sub["samat_code"].dropna()
            dup = int(codes.duplicated().sum())
            if dup:
                issues.append(_issue(fid, "repeated_samat_code", "info",
                                     ", ".join(codes[codes.duplicated()].head(3)), kind, dup))
    issues.extend(column_shift_checks(exp))
    return checks, issues


def coverage(files: pd.DataFrame) -> pd.DataFrame:
    """One row per bank and quarter: present, not_fetched, no_file, failed or absent.

    'absent' means the bank was not on that quarter's list at all, which is how a
    closed or merged bank shows up: present until its last quarter, absent after.
    """
    as_status = {"active": "present", "superseded": "present", "duplicate": "present", "failed": "failed",
                 "not_fetched": "not_fetched", "no_file": "no_file", "misfiled": "no_file"}
    rank = ["present", "failed", "not_fetched", "no_file"]
    rows = []
    for dataset, part in files.groupby("dataset"):
        banks = sorted(part["bank_id"].dropna().unique(), key=int)
        seen: dict = {}
        active: dict = {}
        for r in part.itertuples():
            seen.setdefault((r.period, r.bank_id), set()).add(as_status.get(r.status, "no_file"))
            if r.status == "active":
                active[(r.period, r.bank_id)] = r
        for period in sorted(part["period"].unique()):
            for bank in banks:
                states = seen.get((period, bank), set())
                r = active.get((period, bank))
                rows.append(dict(dataset=dataset, period=period, bank_id=bank,
                                 status=next((s for s in rank if s in states), "absent"),
                                 published=r.published if r is not None else "",
                                 file_id=r.file_id if r is not None else ""))
    return pd.DataFrame(rows)
