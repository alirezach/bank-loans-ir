import csv
import os
import tempfile

from bank_loans_ir import crawl as c

HERE = os.path.dirname(os.path.abspath(__file__))
MONTHS = {"خرداد": "03", "شهریور": "06", "آذر": "09", "اسفند": "12"}


def fixture(name):
    with open(os.path.join(HERE, "fixtures", name), encoding="utf-8") as fh:
        return fh.read()


def test_datedlist_rows():
    rows = c.parse_list(fixture("datedlist.html"))
    assert [r["page_id"] for r in rows] == ["36415", "36416", "36629"]
    assert rows[1] == dict(kind="page", page_id="36416", label="بانک مسکن", published="1405/07/28", size_label="356 KB")


def test_simplelist_rows_ignore_the_menu():
    rows = c.parse_list(fixture("simplelist.html"))
    assert [(r["page_id"], r["label"], r["size_label"]) for r in rows] == [
        ("32062", "بانک اقتصادنوین", "512 KB"), ("32081", "بانک سینا", "230 KB")]


def test_unknown_layout_stops_the_crawl():
    try:
        c.parse_list("<html><body><div><a href='/page/1.aspx'>x</a></div></body></html>")
    except c.ListFormatError:
        return
    raise AssertionError("an unknown layout must not be guessed")


def test_quarter_key():
    assert c.quarter_key("پایان شهریور ماه ۱۴۰۵", MONTHS) == "1405-06"
    assert c.quarter_key("اسفند", MONTHS, 1403) == "1403-12"
    assert c.quarter_key("گزارش سالانه", MONTHS, 1403) is None


class FakeSite:
    def __init__(self, pages, files):
        self.pages, self.files = pages, files

    def text(self, path):
        if path not in self.pages:
            raise c.FetchError(path)
        return self.pages[path]

    def get(self, path):
        return self.files[path]


def test_crawl_against_a_fake_site():
    cfg = dict(base_url="https://cbi.ir", user_agent="test", delay_seconds=0, months=MONTHS,
               datasets=dict(large_current=dict(category="/category/24795.aspx", prefix="lc", years={"1405": 35629},
                                                quarters={"1405-03": 35630, "1405-06": 36414})))
    xlsx, xls = b"PK\x03\x04" + b"0" * 20, b"\xd0\xcf\x11\xe0" + b"0" * 20
    pages = {"/datedlist/35629.aspx": fixture("year.html"), "/datedlist/36414.aspx": fixture("datedlist.html"),
             "/datedlist/35630.aspx": fixture("simplelist.html")}
    files = {"/page/36415.aspx": (xlsx, {"content-disposition": 'attachment; filename="140506-13.xlsx"'}),
             "/page/36416.aspx": (xlsx, {}),
             "/page/36629.aspx": (b"<html>not a file</html>", {"content-type": "text/html"}),
             "/page/32062.aspx": (xls, {}), "/page/32081.aspx": (xls, {})}
    with tempfile.TemporaryDirectory() as root:
        rep = c.crawl(cfg, root, http=FakeSite(pages, files), log=lambda *_: None)
        assert (rep["quarters"], rep["listed"], rep["new"], rep["downloaded"], rep["no_file"]) == (2, 5, 5, 4, 1), rep
        with open(os.path.join(root, "data", "manifest", "large_current.csv"), encoding="utf-8") as fh:
            rows = {r["page_id"]: r for r in csv.DictReader(fh)}
        assert rows["36415"]["state"] == "fetched" and rows["36415"]["orig_name"] == "140506-13.xlsx"
        assert rows["36415"]["local_path"] == "data/raw/large_current/1405-06/lc__1405-06__36415__140506-13.xlsx"
        assert rows["36416"]["local_path"].endswith("lc__1405-06__36416.xlsx")
        assert rows["36629"]["state"] == "no_file" and "text/html" in rows["36629"]["note"]
        assert rows["32062"]["period"] == "1405-03" and rows["32062"]["local_path"].endswith(".xls")
        assert os.path.exists(os.path.join(root, rows["36415"]["local_path"]))
        again = c.crawl(cfg, root, http=FakeSite(pages, files), log=lambda *_: None)
        assert (again["new"], again["downloaded"], again["no_file"]) == (0, 0, 0), again
