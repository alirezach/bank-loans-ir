"""Run every stage in order and write every output. `bank-loans-ir build` calls this."""
from __future__ import annotations

import glob
import json
import os
import time
import tomllib

import pandas as pd

from . import board, entities as ent_mod, export, validate as val_mod
from .banks import Banks
from .fx import UsdSeries, update as update_usd
from .ids import NATURAL
from .ingest import ingest
from .jalali import period_end
from .privacy import Masker, is_code
from .resolve import load_overrides, resolve
from .store import EXPOSURE_COLUMNS, write_db

MASKED_RULES = {"samat_was_numeric", "group_id_fails_checksum", "customer_id_fails_checksum"}


def load_config(root: str = ".") -> dict:
    with open(os.path.join(root, "config", "datasets.toml"), "rb") as fh:
        return tomllib.load(fh)


def _obj(values, index) -> pd.Series:
    return pd.Series(list(values), dtype="object", index=index)


def mask_natural_persons(exp, sums, facts, masker: Masker):
    """Swap every natural person's national code for a pseudonym, everywhere."""
    for frame in (exp, sums):
        for col in ("customer_id", "group_id"):
            if col in frame:
                frame[col] = _obj((masker.pid(v) if is_code(v) else v for v in frame[col]), frame.index)
    for frame, prefixes in ((exp, ("customer_nid_given", "group_nid_given")), (sums, ("group_nid",))):
        for prefix in prefixes:
            natural = (frame[prefix + "_kind"] == NATURAL).to_numpy()
            raw = prefix.replace("_given", "") + "_raw"
            for col in (raw, prefix):
                frame[col] = _obj((None if n else v for v, n in zip(frame[col], natural)), frame.index)
    exp["customer_candidates"] = _obj((masker.text(v) for v in exp["customer_candidates"]), exp.index)
    facts = {(masker.pid(k) if is_code(k) else k): f for k, f in facts.items()}
    return exp, sums, facts


def build(root: str = ".", db: bool = True, log=print) -> dict:
    t0 = time.time()
    cfg = load_config(root)
    out_dir = os.path.join(root, "data", "out")
    os.makedirs(out_dir, exist_ok=True)
    banks = Banks(os.path.join(root, "config", "banks.csv"))
    manifests = sorted(glob.glob(os.path.join(root, "data", "manifest", "*.csv")))
    if not manifests:
        raise SystemExit("no manifest under data/manifest; run `bank-loans-ir crawl` first")

    bundle = ingest(manifests, banks, cache_dir=os.path.join(root, "data", "cache", "parsed"),
                    log=lambda *_: None, root=root)
    files = bundle["files"]
    log(f"ingest   {int((files['status'] == 'active').sum())} files, {len(bundle['exposures']):,} rows  [{time.time() - t0:.0f}s]")
    res = resolve(bundle["exposures"], bundle["entities_raw"], bundle["group_totals"],
                  load_overrides(os.path.join(root, "config", "manual", "overrides.csv")), log=lambda *_: None)
    masker = Masker(os.path.join(root, "config", "manual", ".salt"))
    exp, sums, facts = mask_natural_persons(res["exposures"], res["group_totals"], res["facts"], masker)
    log(f"resolve  {exp['customer_id'].nunique():,} customers, {exp['group_id'].nunique():,} groups  [{time.time() - t0:.0f}s]")

    checks, more = val_mod.validate(exp, sums, files)
    issues = pd.concat([bundle["issues"], pd.DataFrame(more)], ignore_index=True)
    hide = issues["rule"].isin(MASKED_RULES)
    issues.loc[hide, "detail"] = [masker.text(v) for v in issues.loc[hide, "detail"]]
    cov = val_mod.coverage(files)
    entities = ent_mod.build_entities(exp, facts)
    name_map = ent_mod.build_name_map(exp, entities)
    log(f"validate {len(issues)} issue records, {len(entities):,} entities  [{time.time() - t0:.0f}s]")

    usd_path = os.path.join(root, "data", "fx", "USD2Rials.csv")
    usd = UsdSeries.from_csv(usd_path) if os.path.exists(usd_path) else update_usd(usd_path)
    periods = sorted(exp["period"].unique())
    fx_rows = []
    for p in periods:
        rate, used = usd.rate_on(period_end(p))
        fx_rows.append(dict(period=p, period_end=period_end(p), usd_rial=rate, rate_date=used,
                            source="alirezach/usd2Rials-tracker"))
    fx = pd.DataFrame(fx_rows)

    per_period = files[files["status"] == "active"].groupby("period").size()
    full = [p for p in periods if per_period.get(p, 0) >= 10]
    dash_periods = full[-2:] or periods[-1:]
    latest = dash_periods[-1]
    ids, queue = export.id_list(entities, exp, latest)

    review_counts = ent_mod.write_review_form(name_map, entities, banks, os.path.join(out_dir, "review_form.xlsx"))
    export.write_csv(ids, os.path.join(out_dir, "legal_ids.csv"))
    export.write_csv(queue, os.path.join(out_dir, "scrape_queue.csv"))
    export.write_csv(name_map, os.path.join(out_dir, "name_map.csv"))
    export.write_csv(cov, os.path.join(out_dir, "coverage.csv"))
    export.write_csv(issues, os.path.join(out_dir, "issues.csv"))
    export.write_csv(checks, os.path.join(out_dir, "control_totals.csv"))
    export.write_csv(fx, os.path.join(out_dir, "fx_period_end.csv"))
    exp[[c for c in EXPOSURE_COLUMNS if c in exp.columns]].to_parquet(
        os.path.join(out_dir, "exposures.parquet"), compression="zstd", index=False)

    payload = export.dashboard_payload(exp, entities, files, checks, issues, cov, banks, fx, dash_periods,
                                       quarters=cfg["datasets"]["large_current"].get("quarters", {}))
    payload_path = os.path.join(out_dir, "dashboard.json")
    with open(payload_path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, separators=(",", ":"))
    log(f"export   dashboard {os.path.getsize(payload_path) / 1e6:.1f} MB, {len(ids):,} legal IDs  [{time.time() - t0:.0f}s]")

    # The archive for the published site: the same payload, one file per Jalali year, plus an
    # index the page reads first. dashboard.json above stays the built-in copy (last two quarters).
    years = []
    for year in sorted({p.split("-")[0] for p in periods}):
        year_periods = [p for p in periods if p.startswith(year + "-") and per_period.get(p, 0) > 0]
        if not year_periods:
            continue
        part = export.dashboard_payload(exp, entities, files, checks, issues, cov, banks, fx, year_periods,
                                        quarters=cfg["datasets"]["large_current"].get("quarters", {}))
        year_path = os.path.join(out_dir, f"dashboard_{year}.json")
        with open(year_path, "w", encoding="utf-8") as fh:
            json.dump(part, fh, ensure_ascii=False, separators=(",", ":"))
        years.append(dict(year=year, periods=year_periods, rows=len(part["rows"]), bytes=os.path.getsize(year_path)))
        del part
    with open(os.path.join(out_dir, "dashboard_years.json"), "w", encoding="utf-8") as fh:
        json.dump(dict(years=years), fh, ensure_ascii=False, separators=(",", ":"))
    log("export   archive " + ", ".join(f"{y['year']} {y['bytes'] / 1e6:.1f} MB" for y in years) + f"  [{time.time() - t0:.0f}s]")

    trend = export.trend_payload(exp, cov, banks, fx)
    trend_path = os.path.join(out_dir, "trend.json")
    with open(trend_path, "w", encoding="utf-8") as fh:
        json.dump(trend, fh, ensure_ascii=False, separators=(",", ":"))

    summary = dict(
        periods=periods, dashboard_periods=dash_periods, files_active=int((files["status"] == "active").sum()),
        rows=int(len(exp)), entities={k: int(v) for k, v in entities["kind"].value_counts().items()},
        legal_ids=int(len(ids)), queue={str(k): int(v) for k, v in queue["priority"].value_counts().sort_index().items()},
        review_form=review_counts, usd={r["period"]: [r["usd_rial"], r["rate_date"]] for r in fx_rows},
        totals={p["key"]: p["totals"] for p in payload["periods"]},
        trend=dict(periods=len(trend["periods"]), banks=len(trend["banks"]), bytes=os.path.getsize(trend_path)),
        payload=dict(entities=len(payload["ents"]), rows=len(payload["rows"]), bytes=os.path.getsize(payload_path)),
        archive={y["year"]: dict(periods=y["periods"], rows=y["rows"], bytes=y["bytes"]) for y in years})
    with open(os.path.join(out_dir, "summary.json"), "w", encoding="utf-8") as fh:
        json.dump(summary, fh, ensure_ascii=False, indent=1)

    if db:
        db_path = os.path.join(out_dir, "bank-loans-ir.sqlite")
        bank_table = pd.DataFrame(list(banks.rows.values()))
        write_db(db_path, dict(files=files, sheets=bundle["sheets"], exposures=exp, group_totals=sums,
                               entities=entities, name_map=name_map, control_totals=checks, issues=issues,
                               coverage=cov, banks=bank_table, fx_period_end=fx, scrape_queue=queue))
        loaded = board.load_into_db(db_path, os.path.join(root, "data", "board"))
        log(f"store    {os.path.getsize(db_path) / 1e6:.0f} MB sqlite, board rows {loaded}  [{time.time() - t0:.0f}s]")
    return dict(exposures=exp, group_totals=sums, entities=entities, name_map=name_map, checks=checks,
                issues=issues, coverage=cov, files=files, fx=fx, ids=ids, queue=queue, summary=summary)
