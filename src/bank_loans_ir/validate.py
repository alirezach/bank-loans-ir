"""Checks that do not change data: they only say where a file disagrees with itself."""
from __future__ import annotations

import re

import pandas as pd

from . import schema
from .jalali import parse_jdate, period_end

RATE_MAX, TERM_MAX_MONTHS = 60, 480
# Net facilities against current plus non-current balances, per file. Outside this band the bank's
# net is not the same quantity as its balances (accrued profit, a column in the wrong place, an
# empty balance column), and a total built from net should say so.
NET_BALANCE_BAND = (0.8, 1.25)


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
    # rule: share of the sheet's rows above which the column is reported
    "numeric_currency": 0.20,          # numbers where the currency name should be
    "type_code_over_99": 0.05,         # amounts or dates where the type code should be
    "unreadable_contract_date": 0.05,  # neither a date nor an empty marker
    "rate_zero": 0.90,                 # the rate is 0 almost everywhere
    "rate_over_100": 0.02,             # dates or amounts where the rate should be
    "total_twice_other": 0.05,         # total collateral is exactly twice the last part
}
SHIFT_MIN_HITS = 3   # a typo or two in a short sheet is not a shift
SHIFT_PREFIX = "column_shift_suspect_"
_DIGIT = re.compile(r"\d")


def _shape(value) -> str:
    """A cell as a report may show it: short values as they are, longer ones with every digit as 9.

    A value under the wrong header can be anything, a person's national code included, so only
    its shape is reported: '99999999999' is an amount, '9999/99/99' a date.
    """
    text = str(value).strip()
    return text if len(text) <= 6 else _DIGIT.sub("9", text)


def _top(values, n: int = 3) -> str:
    """The most common shapes with their counts, in a fixed order: '0 x444, 9999/99/99 x12'."""
    counts: dict[str, int] = {}
    for value in values:
        key = _shape(value)
        counts[key] = counts.get(key, 0) + 1
    return ", ".join(f"{k} x{c}" for k, c in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:n])


def column_shift_checks(exp: pd.DataFrame) -> list[dict]:
    """Sheets whose values look like they sit under the wrong header. Warnings only: nothing is moved or dropped.

    Every share is taken over all rows of the sheet (one file, one kind), and a rule also needs
    SHIFT_MIN_HITS rows. An empty marker in the date column ('0', '-', '0000/00/00') is not a hit.
    """
    out: list[dict] = []
    for (fid, kind), part in exp.groupby(["file_id", "kind"]):
        rows = len(part)

        def add(rule, mask, sample=None):
            mask = mask.fillna(False).astype(bool)
            hits = int(mask.sum())
            if hits >= SHIFT_MIN_HITS and hits / rows > SHIFT_RULES[rule]:
                detail = f"{hits} of {rows} rows" + (f": {_top(sample[mask])}" if sample is not None else "")
                out.append(_issue(fid, SHIFT_PREFIX + rule, "warn", detail, kind, hits))

        if "currency" in part:
            cur = part["currency"].astype("string").str.strip()
            add("numeric_currency", pd.to_numeric(cur, errors="coerce").notna(), cur)
        if "type_raw" in part:
            raw = part["type_raw"].astype("string").str.strip()
            lead = pd.to_numeric(raw.str.extract(r"^(\d+)", expand=False), errors="coerce")
            add("type_code_over_99", (lead > 99) | (pd.to_numeric(raw, errors="coerce") > 99), raw)
        if "contract_date_raw" in part:
            raw = part["contract_date_raw"]
            unreadable = set()
            for value in raw.dropna().unique():
                jdate, note = parse_jdate(value)
                if jdate is None and note is not None:   # the same test as unreadable_contract_date
                    unreadable.add(value)
            add("unreadable_contract_date", raw.isin(unreadable), raw)
        if kind == schema.FAC and "rate_pct" in part:
            rate = part["rate_pct"]
            add("rate_zero", rate.eq(0))
            add("rate_over_100", rate > 100, rate)
        if "col_total" in part and "col_other" in part:
            other, total = part["col_other"], part["col_total"]
            add("total_twice_other", other.notna() & total.notna() & (other > 0) & ((total - 2 * other).abs() <= 20))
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
        net = fac["net"].dropna()
        bal = (fac["bal_current"].fillna(0) + fac["bal_npl"].fillna(0))[fac["net"].notna()]
        if len(net) and int(bal.sum()) > 0:
            ratio = int(net.sum()) / int(bal.sum())
            lo, hi = NET_BALANCE_BAND
            if not lo <= ratio <= hi:
                issues.append(_issue(fid, "net_balance_gap", "warn",
                                     f"net {int(net.sum())} vs balances {int(bal.sum())}: {ratio:.2f}x",
                                     schema.FAC, len(net)))
        for kind, sub in part.groupby("kind"):
            codes = sub["samat_code"].dropna()
            dup = int(codes.duplicated().sum())
            if dup:
                issues.append(_issue(fid, "repeated_samat_code", "info",
                                     ", ".join(codes[codes.duplicated()].head(3)), kind, dup))
    issues.extend(column_shift_checks(exp))
    return checks, issues


def coverage(files: pd.DataFrame) -> pd.DataFrame:
    """One row per bank and quarter: present, not_fetched, no_file, failed, wrong_dataset or absent.

    'absent' means the bank was not on that quarter's list at all, which is how a
    closed or merged bank shows up: present until its last quarter, absent after.
    """
    as_status = {"active": "present", "superseded": "present", "duplicate": "present", "failed": "failed",
                 "wrong_dataset": "wrong_dataset", "not_fetched": "not_fetched", "no_file": "no_file",
                 "misfiled": "no_file"}
    rank = ["present", "failed", "wrong_dataset", "not_fetched", "no_file"]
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
