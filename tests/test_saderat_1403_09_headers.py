"""The header spellings of one bank file (Saderat, Azar 1403) that used to stop the file."""
import os
import tempfile

import openpyxl

from bank_loans_ir import schema
from bank_loans_ir.parse import parse_workbook

FAC_HEADERS = [
    "نام_مشتری", "نام ذینفع واحد", "شماره قراردادبانک مرکزی", "خالص تسهیلات", "اصل مبلغ پرداختی",
    "مانده اصل تسهیلات/بدهی جاری", "مانده اصل تسهیلات/بدهی غیرجاری", "مانده سررسیدگذشته تسهیلات",
    "مانده معوق تسهیلات", "مانده مشکوک الوصول تسهیلات", "کد ارز", "نرخ تسعیر", "مدت قرارداد(ماه)",
    "دوره تنفس", "نرخ سود کارمزد", "ارزش وثیقه کالا", "ارزش وثیقه ضمانت نامه", "ملکی", "محل طرح",
    "کارخانه", "ماشین آلات و تجهیزات", "سفته و بروات", "سهام", "اوراق مشارکت", "اوراق بهادر", "چک",
    "سپرده", "قرارداد لازم اجرا", "سایر", "جمع وثایق",
]
COM_HEADERS = [
    "نام مشتری", "نام ذینفع واحد", "شماره قرارداد بانک مرکزی", "مبلغ اصلی تعهدات", "خالص تعهدات",
    "ارزش وثیقه کالا", "ارزش وثیقه ضمانت نامه", "ملکی", "محل طرح", "کارخانه", "ماشین آلات و تجهیزات",
    "سفته و بروات", "سهام", "اوراق مشارکت", "اوراق بهادر", "چک", "سپرده", "قرارداد لازم اجرا", "سایر",
    "جمع وثایق",
]


def _workbook():
    wb = openpyxl.Workbook()
    fac = wb.active
    fac.title = "ریز تسهیلات"
    fac.append(["ریز تسهیلات مشتریان مشمول بانک نمونه در پایان آذر ماه 1403"])
    fac.append(FAC_HEADERS)
    fac.append(["شرکت نمونه یک", "گروه نمونه", 9001000000000001, 700, 1000, 600, 100, 0, 0, 100, "IRR", 0, 12,
                3, 23, 0, 0, 0, 0, 0, 0, 50, None, None, 7, None, 11, 13, 0, 81])
    com = wb.create_sheet("ریز تعهدات")
    com.append(["ریز تعهدات مشتریان مشمول بانک نمونه در پایان آذر ماه 1403"])
    com.append(COM_HEADERS)
    com.append(["شرکت نمونه یک", "گروه نمونه", "0000000000000002", 500, 400,
                0, 0, 0, 0, 0, 0, 0, None, None, 5, None, 0, 0, 0, 5])
    ent = wb.create_sheet("اشخاص حقوقی ایرانی")
    ent.append(["شناسه/کد ملی", "نام"])
    ent.append([10100000001, "شرکت نمونه یک"])
    path = os.path.join(tempfile.mkdtemp(), "sample.xlsx")
    wb.save(path)
    return path


def _row(parsed, kind):
    (row,) = [r for r in parsed.detail if r[0] == kind]
    return dict(zip(schema.DETAIL_COLUMNS, row))


def test_every_header_is_known_and_lands_in_its_field():
    got = parse_workbook(_workbook())
    assert got.ok
    assert not [i for i in got.issues if i.rule in ("unknown_header", "unknown_sheet")]
    assert got.title_period == "1403-09"
    fac = _row(got, schema.FAC)
    assert fac["samat_code"] == "9001000000000001"
    assert (fac["net"], fac["principal"], fac["bal_current"], fac["bal_npl"]) == (700, 1000, 600, 100)
    assert (fac["currency"], fac["term_months"], fac["grace_months"], fac["rate_pct"]) == ("IRR", 12, 3, 23)
    assert (fac["col_promissory"], fac["col_other_securities"], fac["col_deposits"]) == (50, 7, 11)
    assert (fac["col_binding_contract"], fac["col_total"], fac["col_bonds"]) == (13, 81, None)
    com = _row(got, schema.COM)
    assert com["samat_code"] == "0000000000000002"  # leading zeros survive
    assert (com["gross"], com["net"], com["col_other_securities"], com["col_total"]) == (500, 400, 5, 5)


def test_the_two_column_company_sheet_is_read():
    got = parse_workbook(_workbook())
    (ent,) = [dict(zip(schema.ENT_COLUMNS, r)) for r in got.entities]
    assert (ent["nid_raw"], ent["name"], ent["reg_no"]) == ("10100000001", "شرکت نمونه یک", None)
