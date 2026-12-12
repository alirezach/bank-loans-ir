"""Outputs people use: the dashboard payload, the list of legal IDs, the scrape queue."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone

import pandas as pd

from . import schema
from .entities import confidence
from .ids import LEGAL, NATURAL
from .jalali import period_end

SAFE_INT = 2 ** 53 - 1   # the largest integer JavaScript holds exactly
HEMMAT = 10 ** 13        # rials in one «همت» (a thousand billion tomans)
CONF_CODE = {"exact": 0, "suggested": 1, "none": 2}
ROW_FIELDS = ["bank", "group", "customer", "match", "per period: fac, com, npl, balance, contracts"]

CUSTOMER_BUCKETS = [
    ("given", "شناسه در خود ردیف آمده", {"given"}),
    ("file", "برگهٔ «اشخاص حقوقی» همان فایل", {"file"}),
    ("reordered", "همان فایل، با ترتیب دیگرِ واژه‌ها", {"file_reordered"}),
    ("head", "مشتری همان سرگروه است", {"same_as_group"}),
    ("bank", "فایل‌های دیگر همان بانک", {"bank", "bank_reordered"}),
    ("global", "فایل بانک‌های دیگر", {"global", "global_reordered", "group_head"}),
    ("manual", "تصمیم دستی", {"manual"}),
    ("fuzzy", "شباهت نوشتاری (موقت تا تأیید)", {"file_fuzzy", "bank_fuzzy", "global_fuzzy"}),
    ("ambiguous", "مبهم: چند نامزد", {"ambiguous"}),
    ("none", "بدون تطبیق", {"none"}),
]
GROUP_BUCKETS = [
    ("given", "شناسه در خود ردیف آمده", {"given"}),
    ("bank", "از روی نام، در فایل‌های همان بانک", {"bank", "bank_reordered"}),
    ("global", "از روی نام، در فایل بانک‌های دیگر", {"global", "global_reordered"}),
    ("manual", "تصمیم دستی", {"manual"}),
    ("none", "بدون شناسه", {"none"}),
]
ISSUE_FA = {
    "fraction": "ریالِ اعشاری در سلول (به نزدیک‌ترین ریال گرد شد)",
    "beyond_exact_range": "عددی بزرگ‌تر از دقت سلول اکسل",
    "negative_amount": "مبلغ منفی",
    "total_or_orphan_row": "ردیف جمع یا بی‌نام (کنار گذاشته شد)",
    "list_entry_without_file": "ردیف فهرست بدون فایل",
    "same_file_in_two_quarters": "یک فایل زیر دو فصل فهرست شده",
    "unreadable_contract_date": "تاریخ قرارداد ناخوانا",
    "two_digit_year_in_date": "سال دورقمی در تاریخ",
    "detail_differs_from_summary": "جمع ریزِ قراردادها با برگهٔ جمع‌بندی بانک نمی‌خواند",
    "no_summary_sheet": "فایل برگهٔ جمع‌بندی ندارد",
    "rate_out_of_range": "نرخ سود بیرون از بازهٔ ۰ تا ۶۰ درصد",
    "term_out_of_range": "مدت قرارداد بیرون از بازهٔ ۰ تا ۴۰ سال",
    "contract_dated_after_quarter": "تاریخ قرارداد پس از پایان فصل",
    "npl_parts_differ_from_npl": "اجزای غیرجاری با جمع غیرجاری نمی‌خواند",
    "collateral_parts_differ_from_total": "اجزای وثیقه با جمع وثایق نمی‌خواند",
    "group_id_fails_checksum": "شناسهٔ ذینفع واحد با رقم کنترل نمی‌خواند",
    "customer_id_fails_checksum": "شناسهٔ مشتری با رقم کنترل نمی‌خواند",
    "repeated_samat_code": "کد سمات تکراری در یک فایل",
    "not_a_number_minor": "متن در ستون عددی غیرمبلغی (وثیقه، نرخ، مدت)؛ خالی ماند",
    "dotted_thousands": "عدد با نقطهٔ هزارگان به عدد صحیح خوانده شد",
    "null_text": "واژهٔ NULL در سلول؛ خالی حساب شد",
    "wrong_dataset": "فایل دیتاست دیگری (اشخاص مرتبط) زیر این دیتاست آمده",
    "same_file_for_two_banks": "یک فایل برای دو بانک در یک فصل (معمولاً فرم خالی)",
    "shared_file_has_amounts": "فایل مشترک دو بانک مبلغ دارد",
    "column_fix_applied": "نقشهٔ ستون دستی اعمال شد",
    "column_fix_not_applied": "نقشهٔ ستون دستی اعمال نشد",
    "net_balance_gap": "خالص تسهیلات با ماندهٔ جاری و غیرجاری بیش از ۲۵ درصد فاصله دارد",
    "samat_was_numeric": "کد یا شناسه به‌شکل عدد ذخیره شده",
    "revised_file": "فایل اصلاحی جایگزین شد",
    "duplicate_listing": "فایل تکراری در فهرست",
    "unknown_header": "ستون ناشناخته",
    "unknown_sheet": "برگهٔ ناشناخته",
    "repeated_sheet_dropped": "برگهٔ دوم فقط تکرار ردیف‌های برگهٔ اول بود و یک بار شمرده شد",
    "repeated_sheet_collateral_differs": "برگهٔ تکراری همان تسهیلات را با رقم وثیقهٔ دیگری آورده بود؛ برگهٔ اول ماند",
    "second_detail_sheet_differs": "دو برگهٔ ریز از یک نوع با ردیف‌های متفاوت؛ جمع زده نشد",
    "bank_differs_from_filename": "نام بانک در فهرست با نام فایل نمی‌خواند",
    "period_differs_from_title": "فصل فهرست با عنوان فایل نمی‌خواند",
    "period_differs_from_filename": "فصل فهرست با نام فایل نمی‌خواند",
    "column_shift_suspect_numeric_currency": "ستون با سرستونش نمی‌خواند: زیر «نوع ارز» عدد نشسته",
    "column_shift_suspect_type_code_over_99": "ستون با سرستونش نمی‌خواند: زیر «نوع» عدد بالای ۹۹ نشسته",
    "column_shift_suspect_unreadable_contract_date": "ستون با سرستونش نمی‌خواند: زیر «تاریخ قرارداد» تاریخ نیست",
    "column_shift_suspect_rate_zero": "ستون با سرستونش نمی‌خواند: «نرخ سود» تقریباً همه‌جا صفر است",
    "column_shift_suspect_rate_over_100": "ستون با سرستونش نمی‌خواند: زیر «نرخ سود» عدد بالای ۱۰۰ نشسته",
    "column_shift_suspect_total_twice_other": "ستون با سرستونش نمی‌خواند: «جمع ارزش وثایق» دو برابر «سایر» است",
}


def _amount(value):
    """A JSON number when JavaScript can hold it exactly, otherwise a string."""
    value = 0 if value is None or value is pd.NA else int(value)
    return value if abs(value) <= SAFE_INT else str(value)


def split_measures(exp: pd.DataFrame) -> pd.DataFrame:
    fac = exp["kind"] == schema.FAC
    return exp.assign(
        _fac=exp["net_eff"].where(fac), _com=exp["net_eff"].where(~fac), _npl=exp["npl_eff"].where(fac),
        _bal=(exp["bal_current"].fillna(0) + exp["bal_npl"].fillna(0)).where(fac))


def _triples(part: pd.DataFrame) -> dict:
    g = part.groupby(["bank_id", "group_id", "customer_id"], sort=False).agg(
        f=("_fac", "sum"), c=("_com", "sum"), n=("_npl", "sum"), b=("_bal", "sum"),
        k=("row_no", "size"), method=("customer_method", "first"))
    return dict(zip(g.index, zip(g["f"], g["c"], g["n"], g["b"], g["k"], g["method"])))


def _buckets(part: pd.DataFrame, column: str, buckets) -> list:
    g = part.groupby(column).agg(rows=("row_no", "size"), value=("net_eff", "sum"))
    total_rows, total_value = int(g["rows"].sum()), float(g["value"].sum())
    out = []
    for key, label, methods in buckets:
        sub = g[g.index.isin(methods)]
        rows = int(sub["rows"].sum()) if len(sub) else 0
        if rows:
            value = float(sub["value"].sum())
            out.append([key, label, rows, round(100 * rows / total_rows, 2),
                        round(100 * value / total_value, 2) if total_value else 0.0])
    return out


def _control(checks: pd.DataFrame, bank_of: dict) -> dict:
    out = {}
    checks = checks.assign(period=checks["file_id"].str.split(":").str[1])
    for period, part in checks.groupby("period"):
        both = part[part["side"] == "both"]
        gaps = []
        for fid, sub in both[~both["ok"]].groupby("file_id"):
            fac, com = float(sub["diff_fac"].abs().sum()) / HEMMAT, float(sub["diff_com"].abs().sum()) / HEMMAT
            if fac + com >= 0.05:
                gaps.append([bank_of.get(fid, ""), round(fac, 2), round(com, 2), int(len(sub))])
        sides = {}
        for side in ("detail_only", "summary_only"):
            sub = part[part["side"] == side]
            amount = (sub["detail_fac"] + sub["detail_com"]) if side == "detail_only" else (sub["summary_fac"] + sub["summary_com"])
            per_bank = defaultdict(float)
            for fid, value in zip(sub["file_id"], amount):
                per_bank[bank_of.get(fid, "")] += float(value) / HEMMAT
            sides[side] = [int(len(sub)), round(float(amount.sum()) / HEMMAT, 2),
                           sorted(([b, round(v, 2)] for b, v in per_bank.items() if v >= 0.05), key=lambda x: -x[1])[:6]]
        out[period] = dict(groups=int(len(both)), agree=int(both["ok"].sum()), gaps=gaps, **sides)
    return out


def dashboard_payload(exp, entities, files, checks, issues, cov, banks, fx, periods, quarters=None,
                      dataset: str = "large_current") -> dict:
    """Everything the 1405 dashboard reads, at (bank, group, customer) level."""
    exp = split_measures(exp[exp["dataset"] == dataset])
    lookup = {p: _triples(exp[exp["period"] == p]) for p in periods}
    keys = sorted(set().union(*(d.keys() for d in lookup.values())))
    weight: dict[str, int] = defaultdict(int)
    for d in lookup.values():
        for (_, g, c), (f, com, *_rest) in d.items():
            weight[g] += int(f) + int(com)
            weight[c] += int(f) + int(com)
    order = sorted(weight, key=lambda k: (-weight[k], k))
    index = {eid: i for i, eid in enumerate(order)}
    name_of = dict(zip(entities["entity_id"], entities["name"]))
    kind_of = dict(zip(entities["entity_id"], entities["kind"]))
    bad_ids = set(entities.loc[entities["checksum_ok"] == False, "entity_id"])  # noqa: E712
    ents = []
    for eid in order:
        kind = {LEGAL: "L", NATURAL: "N"}.get(kind_of.get(eid), "U")
        ents.append([name_of.get(eid) or "(بی‌نام)", eid if kind == "L" else "", kind, 1 if eid in bad_ids else 0])

    bank_ids = sorted({k[0] for k in keys}, key=int)
    bank_index = {b: i for i, b in enumerate(bank_ids)}
    rows = []
    for key in keys:
        rec = [bank_index[key[0]], index[key[1]], index[key[2]], 2]
        for p in periods:
            d = lookup[p].get(key)
            if d is None:
                rec += [0, 0, 0, 0, 0]
            else:
                rec += [_amount(d[0]), _amount(d[1]), _amount(d[2]), _amount(d[3]), int(d[4])]
                rec[3] = CONF_CODE[confidence(d[5])]
        rows.append(rec)

    active = files[(files["status"] == "active") & (files["dataset"] == dataset)]
    bank_of = dict(zip(active["file_id"], active["bank_id"]))
    src = {(r.period, r.bank_id): [r.page_id, r.published] for r in active.itertuples()}
    fx_of = {r.period: r for r in fx.itertuples()}
    period_recs = []
    for p in periods:
        part = exp[exp["period"] == p]
        rate = fx_of[p]
        period_recs.append(dict(
            key=p, end=period_end(p), usd=int(rate.usd_rial), usd_date=rate.rate_date,
            files=int((active["period"] == p).sum()),
            fac_rows=int((part["kind"] == schema.FAC).sum()), com_rows=int((part["kind"] == schema.COM).sum()),
            totals=dict(fac=str(int(part["_fac"].sum())), com=str(int(part["_com"].sum())),
                        npl=str(int(part["_npl"].sum())), bal=str(int(part["_bal"].sum())))))

    iss = issues[issues["file_id"].isin(set(active.loc[active["period"].isin(periods), "file_id"]))
                 | issues["file_id"].str.split(":").str[1].isin(periods)]
    issue_rows = []
    for (rule, severity), part in iss.groupby(["rule", "severity"]):
        issue_rows.append([rule, ISSUE_FA.get(rule, rule), severity, int(part["file_id"].nunique()), int(part["count"].sum())])
    issue_rows.sort(key=lambda r: ({"error": 0, "warn": 1, "info": 2}[r[2]], -r[4]))

    cov = cov[cov["dataset"] == dataset]
    cov_periods = sorted(cov["period"].unique())
    cov_banks = sorted(cov["bank_id"].unique(), key=int)
    code = {"present": "p", "not_fetched": "n", "no_file": "x", "wrong_dataset": "x", "failed": "f", "absent": "-"}
    cell = {(r.period, r.bank_id): code[r.status] for r in cov.itertuples()}
    listed = files[files["dataset"] == dataset].groupby("period")["status"].agg(
        lambda s: [int((s == "active").sum()), int(len(s))])
    archive = []
    for q in sorted(set(quarters or {}) | set(cov_periods)):
        got = listed.get(q)
        archive.append([q, got[0] if got is not None else 0, got[1] if got is not None else None])

    match = {}
    for period, part in exp.groupby("period"):
        match[period] = dict(customer=_buckets(part, "customer_method", CUSTOMER_BUCKETS),
                             group=_buckets(part, "group_method", GROUP_BUCKETS),
                             rows=int(len(part)), files=int(part["file_id"].nunique()))

    return dict(
        meta=dict(dataset=dataset, generated=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
                  source="https://cbi.ir/category/24795.aspx",
                  fx_source="https://github.com/alirezach/usd2Rials-tracker", row_fields=ROW_FIELDS),
        periods=period_recs,
        banks=[[b, banks.name(b), banks.rows.get(b, {}).get("category", ""),
                {p: src[(p, b)] for p in periods if (p, b) in src}] for b in bank_ids],
        ents=ents, rows=rows,
        quality=dict(match=match, control=_control(checks, bank_of), issues=issue_rows, archive=archive,
                     coverage=dict(periods=cov_periods,
                                   banks=[[b, banks.name(b), "".join(cell.get((p, b), "-") for p in cov_periods)]
                                          for b in cov_banks])),
    )


def trend_payload(exp, cov, banks, fx, dataset: str = "large_current") -> dict:
    """Every quarter of the archive per bank: what the trend view of the dashboard reads.

    A cell is [facilities, commitments, non-performing, principal balance, facilities rows,
    groups, facilities rows whose amount was derived from balances]. Amounts are rials, as
    strings, so nothing is rounded on the way to the browser.
    """
    exp = split_measures(exp[exp["dataset"] == dataset])
    fac = exp["kind"] == schema.FAC
    exp = exp.assign(_fac_row=fac.astype("int64"),
                     _derived=(fac & exp["net_is_derived"].fillna(False).astype(bool)).astype("int64"))
    g = exp.groupby(["period", "bank_id"], sort=True).agg(
        f=("_fac", "sum"), c=("_com", "sum"), n=("_npl", "sum"), b=("_bal", "sum"),
        rows=("_fac_row", "sum"), groups=("group_id", "nunique"), derived=("_derived", "sum"))
    cells: dict[str, dict] = defaultdict(dict)
    for (period, bank), r in zip(g.index, g.itertuples(index=False)):
        cells[period][bank] = [str(int(r.f)), str(int(r.c)), str(int(r.n)), str(int(r.b)),
                               int(r.rows), int(r.groups), int(r.derived)]
    periods = sorted(cells)
    cov = cov[cov["dataset"] == dataset]
    status = {(r.period, r.bank_id): r.status for r in cov.itertuples()}
    bank_ids = sorted({b for p in periods for b in cells[p]}
                      | {b for (p, b), s in status.items() if p in cells and s != "absent"}, key=int)
    fx_of = {r.period: r for r in fx.itertuples()}
    per = exp.groupby("period").agg(groups=("group_id", "nunique"), custs=("customer_id", "nunique"))
    return dict(
        meta=dict(dataset=dataset, generated=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
                  cell=["fac", "com", "npl", "bal", "fac_rows", "groups", "fac_rows_net_derived"]),
        periods=[dict(key=p, groups=int(per.loc[p, "groups"]), custs=int(per.loc[p, "custs"]),
                      usd=int(fx_of[p].usd_rial), usd_date=fx_of[p].rate_date) for p in periods],
        banks=[[b, banks.name(b), banks.rows.get(b, {}).get("category", "")] for b in bank_ids],
        cov={p: {b: status.get((p, b), "") for b in bank_ids} for p in periods},
        cells={p: cells[p] for p in periods},
    )


def id_list(entities: pd.DataFrame, exp: pd.DataFrame, period: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(every legal ID with what we know about it, the same list ordered for scraping)."""
    e = split_measures(exp[exp["period"] == period])
    as_b = e.groupby("customer_id").agg(borrower_fac=("_fac", "sum"), borrower_com=("_com", "sum"),
                                         borrower_npl=("_npl", "sum"), borrower_banks=("bank_id", "nunique"))
    as_g = e.groupby("group_id").agg(group_fac=("_fac", "sum"), group_com=("_com", "sum"),
                                      group_banks=("bank_id", "nunique"), group_members=("customer_id", "nunique"))
    span = pd.concat([exp.groupby("customer_id")["period"].agg(["min", "max"]),
                      exp.groupby("group_id")["period"].agg(["min", "max"])])
    span = span.groupby(level=0).agg({"min": "min", "max": "max"}).rename(
        columns={"min": "first_period", "max": "last_period"})
    out = entities[entities["kind"] == LEGAL].set_index("entity_id").join(as_b).join(as_g).join(span)
    numeric = ["borrower_fac", "borrower_com", "borrower_npl", "borrower_banks",
               "group_fac", "group_com", "group_banks", "group_members"]
    for col in numeric:
        out[col] = out[col].fillna(0).astype("Int64")
    borrowed, grouped = out["borrower_fac"] + out["borrower_com"], out["group_fac"] + out["group_com"]
    out["exposure"] = borrowed.where(borrowed >= grouped, grouped)
    out = out.sort_values(["exposure", "nid"], ascending=[False, True])
    ids = out.reset_index(drop=True)[["nid", "name", "other_names", "checksum_ok", "reg_no", "reg_date", "reg_place",
                                      "roles", "in_registry_sheet", "first_period", "last_period", *numeric]]
    priority, reason = [], []
    for rank, r in enumerate(out.itertuples()):
        if r.checksum_ok == False:  # noqa: E712
            priority.append(4); reason.append("رقم کنترل شناسه نمی‌خواند؛ اول بررسی شود")
        elif int(r.exposure) == 0:
            priority.append(3); reason.append(f"در {period} مانده‌ای ندارد (فقط برگهٔ اشخاص حقوقی یا فصل‌های قدیمی)")
        elif int(r.group_banks) >= 2:
            priority.append(1); reason.append(f"سرگروه در {int(r.group_banks)} بانک")
        elif rank < 1000:
            priority.append(1); reason.append("سرگروه بزرگ" if int(r.group_fac) + int(r.group_com) else "وام‌گیرندهٔ بزرگ")
        else:
            priority.append(2); reason.append("سرگروه" if int(r.group_fac) + int(r.group_com) else "وام‌گیرنده")
    queue = pd.DataFrame(dict(
        nid=out["nid"].to_list(), name=out["name"].to_list(), priority=priority, reason=reason,
        exposure_rial=[int(v) for v in out["exposure"]],
        exposure_hemmat=[round(int(v) / HEMMAT, 3) for v in out["exposure"]],
        group_banks=[int(v) for v in out["group_banks"]], borrower_banks=[int(v) for v in out["borrower_banks"]],
        status="pending", last_attempt=""))
    queue = queue.sort_values(["priority", "exposure_rial"], ascending=[True, False]).reset_index(drop=True)
    return ids, queue


def write_csv(df: pd.DataFrame, path: str) -> None:
    df.to_csv(path, index=False, encoding="utf-8-sig")
