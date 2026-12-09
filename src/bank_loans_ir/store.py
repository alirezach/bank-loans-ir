"""SQLite as the reference store. Amounts are INTEGER rials, never REAL."""
from __future__ import annotations

import os
import sqlite3

import pandas as pd

from . import schema

BOARD_SCHEMA = """
CREATE TABLE IF NOT EXISTS persons (
    person_id   TEXT PRIMARY KEY,   -- 'P:<source id>' for a natural person, the national ID for a legal one
    kind        TEXT NOT NULL CHECK (kind IN ('natural', 'legal')),
    name        TEXT NOT NULL,
    nid         TEXT,               -- only for legal persons
    source      TEXT,
    source_id   TEXT
);
CREATE TABLE IF NOT EXISTS roles (
    company_nid       TEXT NOT NULL,
    person_id         TEXT NOT NULL REFERENCES persons(person_id),
    role_title        TEXT,
    is_board          INTEGER, is_ceo INTEGER, is_chairman INTEGER, is_inspector INTEGER,
    representing_nid  TEXT,         -- the legal person this board member sits for
    representing_name TEXT,
    start_date        TEXT, end_date TEXT,
    source            TEXT NOT NULL,
    source_url        TEXT,
    grade             TEXT,         -- الف / ب / پ / ت
    fetched_at        TEXT,
    PRIMARY KEY (company_nid, person_id, role_title, start_date)
);
CREATE TABLE IF NOT EXISTS ownership (
    parent_nid  TEXT NOT NULL,
    child_nid   TEXT NOT NULL,
    share_pct   REAL,
    relation    TEXT,               -- shareholder / bank_subsidiary / representative
    period      TEXT,
    source      TEXT NOT NULL,
    source_url  TEXT,
    grade       TEXT,
    fetched_at  TEXT,
    PRIMARY KEY (parent_nid, child_nid, period, source)
);
"""

VIEWS = """
DROP VIEW IF EXISTS v_bank_group;
CREATE VIEW v_bank_group AS
SELECT period, bank_id, group_id,
       SUM(CASE WHEN kind = 'fac' THEN net_eff END) AS net_fac,
       SUM(CASE WHEN kind = 'com' THEN net_eff END) AS net_com,
       SUM(CASE WHEN kind = 'fac' THEN npl_eff END) AS npl,
       COUNT(DISTINCT customer_id) AS customers, COUNT(*) AS contracts
FROM exposures GROUP BY period, bank_id, group_id;

DROP VIEW IF EXISTS v_group_customer;
CREATE VIEW v_group_customer AS
SELECT period, group_id, customer_id, bank_id,
       SUM(CASE WHEN kind = 'fac' THEN net_eff END) AS net_fac,
       SUM(CASE WHEN kind = 'com' THEN net_eff END) AS net_com,
       SUM(CASE WHEN kind = 'fac' THEN npl_eff END) AS npl,
       COUNT(*) AS contracts
FROM exposures GROUP BY period, group_id, customer_id, bank_id;

-- Who sits on the boards of borrowers, and how much those borrowers owe.
DROP VIEW IF EXISTS v_person_exposure;
CREATE VIEW v_person_exposure AS
SELECT r.person_id, p.name AS person_name, p.kind AS person_kind, x.period, x.bank_id,
       COUNT(DISTINCT x.customer_id) AS companies,
       SUM(x.net_fac) AS net_fac, SUM(x.net_com) AS net_com, SUM(x.npl) AS npl
FROM roles r
JOIN persons p ON p.person_id = r.person_id
JOIN (SELECT period, bank_id, customer_id,
             SUM(CASE WHEN kind = 'fac' THEN net_eff END) AS net_fac,
             SUM(CASE WHEN kind = 'com' THEN net_eff END) AS net_com,
             SUM(CASE WHEN kind = 'fac' THEN npl_eff END) AS npl
      FROM exposures GROUP BY period, bank_id, customer_id) x ON x.customer_id = r.company_nid
WHERE r.end_date IS NULL OR r.end_date = ''
GROUP BY r.person_id, x.period, x.bank_id;

-- People who link borrowers that the banks report under different groups.
DROP VIEW IF EXISTS v_shared_directors;
CREATE VIEW v_shared_directors AS
SELECT r.person_id, p.name AS person_name, COUNT(DISTINCT r.company_nid) AS companies,
       COUNT(DISTINCT g.group_id) AS groups
FROM roles r
JOIN persons p ON p.person_id = r.person_id
JOIN (SELECT DISTINCT customer_id, group_id FROM exposures) g ON g.customer_id = r.company_nid
GROUP BY r.person_id HAVING COUNT(DISTINCT r.company_nid) > 1;
"""

EXPOSURE_COLUMNS = [
    "file_id", "dataset", "bank_id", "period", "kind", "row_no",
    "customer_name", "customer_id", "customer_method", "customer_score",
    "group_name", "group_id", "group_method",
    "customer_nid_raw", "group_nid_raw", "samat_code", "type_raw", "type_code",
    "contract_date_raw", "contract_jdate", "contract_gdate",
    "net", "net_eff", "net_is_derived", "principal", "gross", "bal_current", "bal_npl", "npl_eff",
    "npl_overdue", "npl_deferred", "npl_doubtful", "currency", "fx_rate",
    "term_months", "grace_months", "rate_pct", "relation_code", "contract_type_text",
    *[c for c in schema.DETAIL_COLUMNS if c.startswith("col_")],
]
INDEXES = [
    ("exposures", "period, bank_id"), ("exposures", "group_id"), ("exposures", "customer_id"),
    ("exposures", "samat_code"), ("name_map", "name_key"), ("entities", "nid"),
]


def _sqlite_ready(df: pd.DataFrame) -> pd.DataFrame:
    """Int64 -> Python ints (so no value passes through a float), NA -> None."""
    out = {}
    for col in df.columns:
        s = df[col]
        if str(s.dtype) in ("Int64", "boolean"):
            out[col] = [None if v is pd.NA else int(v) for v in s.array]
        elif str(s.dtype) == "Float64":
            out[col] = [None if v is pd.NA else float(v) for v in s.array]
        elif s.dtype == bool:
            out[col] = s.astype(int).tolist()
        else:
            out[col] = [None if (v is None or v is pd.NA or (isinstance(v, float) and v != v)) else v for v in s.tolist()]
    return pd.DataFrame(out, columns=df.columns, dtype="object")


def write_db(path: str, tables: dict[str, pd.DataFrame]) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    if os.path.exists(path):
        os.remove(path)
    con = sqlite3.connect(path)
    try:
        for name, df in tables.items():
            if name == "exposures":
                df = df[[c for c in EXPOSURE_COLUMNS if c in df.columns]]
            dtype = {c: "INTEGER" for c in df.columns
                     if str(df[c].dtype) in ("Int64", "boolean") or df[c].dtype == bool}
            _sqlite_ready(df).to_sql(name, con, index=False, dtype=dtype, chunksize=20000)
        for table, cols in INDEXES:
            if table in tables:
                con.execute(f"CREATE INDEX IF NOT EXISTS ix_{table}_{cols.replace(', ', '_')} ON {table} ({cols})")
        con.executescript(BOARD_SCHEMA)
        con.executescript(VIEWS)
        con.commit()
    finally:
        con.close()
