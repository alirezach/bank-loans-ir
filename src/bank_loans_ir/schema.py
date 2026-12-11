"""Column contract: every header a bank has ever used, mapped to one canonical field.

A header that is not listed here stops the sheet. That is deliberate: a new
column means the template changed and a person should look before numbers move.
To accept a new spelling, add it to the list of its field below.
"""
from __future__ import annotations

from .textnorm import tight_key

FAC, COM, ENT, SUM = "fac", "com", "ent", "sum"

_COLLATERAL = {
    "col_goods": ["ارزش وثیقه کالا"],
    "col_guarantee": ["ارزش وثیقه ضمانت نامه"],
    "col_real_estate": ["ملکی"],
    "col_project_site": ["محل طرح"],
    "col_factory": ["کارخانه"],
    "col_machinery": ["ماشین آلات و تجهیزات"],
    "col_promissory": ["سفته و برات", "سفته و بروات"],
    "col_shares": ["سهام"],
    "col_bonds": ["اوراق مشارکت"],
    "col_other_securities": ["سایر اوراق بهادار", "اوراق بهادر"],
    "col_cheque": ["چک"],
    "col_deposits": ["سپرده ها", "سپرده", "سپرده های قرض الحسنه پس انداز و سرمایه گذاری مدت دار"],
    "col_cash": ["نقدی"],
    "col_binding_contract": ["قرارداد لازم الاجرا", "قرارداد لازم اجرا"],
    "col_other": ["سایر"],
    "col_total": ["جمع ارزش وثایق", "جمع وثایق"],
}
_PARTY = {
    "customer_name": ["نام مشتری"],
    "customer_nid_raw": ["کد/ شناسه ملی مشتری", "شناسه ملی مشتری", "کد ملی مشتری"],
    "group_nid_raw": ["شناسه/کد ملی ذینفع واحد", "شناسه ملی ذینفع واحد"],
    "group_name": ["نام ذینفع واحد"],
    "samat_code": ["کد رهگیری سمات", "شماره قرارداد بانک مرکزی"],
    "contract_date_raw": ["تاریخ قرارداد"],
    "relation_code": ["نوع ارتباط"],
    "contract_type_text": ["نوع قرارداد یا نوع بدهی"],
}

HEADERS: dict[str, dict[str, list[str]]] = {
    FAC: {
        **_PARTY,
        "type_raw": ["نوع تسهیلات"],
        "net": ["خالص تسهیلات"],
        "principal": ["اصل مبلغ پرداختی"],
        "bal_current": ["مانده اصل تسهیلات/بدهی جاری", "مبلغ مانده جاری"],
        "bal_npl": ["مانده اصل تسهیلات/بدهی غیرجاری", "مبلغ مانده غیرجاری"],
        "npl_overdue": ["مانده غیرجاری سررسید گذشته تسهیلات", "مانده سررسید گذشته تسهیلات"],
        "npl_deferred": ["مانده غیرجاری معوق تسهیلات", "مانده معوق تسهیلات"],
        "npl_doubtful": ["مانده غیرجاری مشکوک الوصول تسهیلات", "مانده مشکوک الوصول تسهیلات"],
        "currency": ["نوع ارز", "کد ارز"],
        "fx_rate": ["نرخ تسعیر"],
        "term_months": ["مدت قرارداد (ماه)"],
        "grace_months": ["دوره تنفس (ماه)", "دوره تنفس"],
        "rate_pct": ["نرخ سود/کارمزد (درصد)", "نرخ سود کارمزد"],
        **_COLLATERAL,
    },
    COM: {
        **_PARTY,
        "type_raw": ["نوع تعهدات"],
        "gross": ["مبلغ اصلی تعهدات", "تعهدات ناخالص"],
        "net": ["خالص تعهدات"],
        **_COLLATERAL,
    },
    ENT: {
        "nid_raw": ["شناسه ملی", "شناسه/کد ملی"],
        "name": ["نام شرکت", "نام"],
        "reg_no": ["شماره ثبت"],
        "reg_date_raw": ["تاریخ ثبت"],
        "reg_place": ["محل ثبت"],
        "note": ["توضیحات"],
    },
    SUM: {
        "row_label": ["ردیف"],
        "group_nid_raw": ["شناسه/کد ملی سرگروه", "شناسه ملی سرگروه"],
        "group_name": ["نام ذینفع واحد سرگروه", "نام ذینفع واحد"],
        "net_fac": ["خالص تسهیلات", "مانده خالص تسهیلات/بدهی"],
        "net_com": ["خالص تعهدات"],
        "total": ["جمع تسهیلات، تعهدات"],
    },
}

# One header that only this kind of sheet has. Order matters: first hit wins.
_MARKERS = [
    (ENT, ["شماره ثبت", "شناسه/کد ملی"]),
    (SUM, ["جمع تسهیلات، تعهدات", "نام ذینفع واحد سرگروه"]),
    (FAC, ["اصل مبلغ پرداختی"]),
    (COM, ["مبلغ اصلی تعهدات", "تعهدات ناخالص"]),
]

KEYMAP = {kind: {tight_key(h): field for field, hs in fields.items() for h in hs}
          for kind, fields in HEADERS.items()}
_MARKER_KEYS = [(kind, {tight_key(h) for h in hs}) for kind, hs in _MARKERS]

MONEY_FIELDS = {
    "net", "principal", "gross", "bal_current", "bal_npl", "npl_overdue", "npl_deferred",
    "npl_doubtful", "net_fac", "net_com", "total", *_COLLATERAL.keys(),
}
FLOAT_FIELDS = {"fx_rate", "term_months", "grace_months", "rate_pct"}
COLLATERAL_PARTS = [f for f in _COLLATERAL if f != "col_total"]

DETAIL_COLUMNS = [
    "kind", "row_no", "customer_name", "customer_nid_raw", "group_nid_raw", "group_name",
    "samat_code", "type_raw", "contract_date_raw", "relation_code", "contract_type_text",
    "net", "principal", "gross", "bal_current", "bal_npl", "npl_overdue", "npl_deferred",
    "npl_doubtful", "currency", "fx_rate", "term_months", "grace_months", "rate_pct",
    *_COLLATERAL.keys(),
]
ENT_COLUMNS = ["row_no", "nid_raw", "name", "reg_no", "reg_date_raw", "reg_place", "note"]
SUM_COLUMNS = ["row_no", "row_label", "group_nid_raw", "group_name", "net_fac", "net_com", "total"]


def classify(header_cells) -> str | None:
    keys = {tight_key(c) for c in header_cells if c not in (None, "")}
    for kind, markers in _MARKER_KEYS:
        if keys & markers:
            return kind
    return None


def map_headers(kind: str, header_cells) -> tuple[dict[int, str], list[str]]:
    """Return ({column index: field}, [headers we do not recognise])."""
    mapping, unknown, seen = {}, [], set()
    table = KEYMAP[kind]
    for idx, cell in enumerate(header_cells):
        if cell in (None, ""):
            continue
        field = table.get(tight_key(cell))
        if field is None or field in seen:
            unknown.append(str(cell).strip())
            continue
        seen.add(field)
        mapping[idx] = field
    return mapping, unknown


def schema_version(kind: str, fields: set[str]) -> str:
    """A readable label for the template generation a sheet belongs to."""
    if kind not in (FAC, COM):
        return "ids" if ("nid_raw" in fields or "group_nid_raw" in fields) else "names"
    if "customer_nid_raw" in fields and "customer_name" not in fields:
        return "v3-customer-id-only"
    if "customer_nid_raw" in fields:
        return "v3-customer-id"
    if "group_nid_raw" in fields:
        return "v3"
    if "contract_date_raw" in fields:
        return "v3-no-group-id"
    if "samat_code" in fields:
        return "v2"
    if kind == FAC and "net" in fields:
        return "v1b"
    return "v1"
