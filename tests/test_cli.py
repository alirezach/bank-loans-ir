"""The commands that need the network, run against stand-ins for it."""
import contextlib
import io
import os
import tempfile
import urllib.error
import urllib.request

from bank_loans_ir import fx
from bank_loans_ir.cli import main
from bank_loans_ir.crawl import FetchError, Http, SiteUnreachable

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SERIES = (b'date_pr,date_gr,source,price_avg\n'
          b'1405/06/30,2026/9/21,tgju,"2,338,000"\n'
          b'1405/06/31,2026/9/22,tgju,"2,340,400"\n')


@contextlib.contextmanager
def patched(obj, name, value):
    old = getattr(obj, name)
    setattr(obj, name, value)
    try:
        yield
    finally:
        setattr(obj, name, old)


def run(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(list(argv))
    return code, out.getvalue(), err.getvalue()


def refuse(req, timeout=None):
    raise urllib.error.URLError("connection refused")


def config_without_delay(root):
    os.makedirs(os.path.join(root, "config"))
    with open(os.path.join(REPO, "config", "datasets.toml"), encoding="utf-8") as fh:
        text = fh.read()
    assert "delay_seconds = 3" in text
    with open(os.path.join(root, "config", "datasets.toml"), "w", encoding="utf-8") as fh:
        fh.write(text.replace("delay_seconds = 3", "delay_seconds = 0"))


def test_fx_update_stores_the_series_and_names_its_last_day():
    with tempfile.TemporaryDirectory() as root, patched(fx, "_download", lambda url, timeout: SERIES):
        code, out, _ = run("--root", root, "fx-update")
        assert code == 0 and "1405/06/31" in out, out
        with open(os.path.join(root, "data", "fx", "USD2Rials.csv"), "rb") as fh:
            assert fh.read() == SERIES


def test_fx_update_keeps_the_old_copy_when_the_download_is_not_the_series():
    with tempfile.TemporaryDirectory() as root:
        path = os.path.join(root, "data", "fx", "USD2Rials.csv")
        os.makedirs(os.path.dirname(path))
        with open(path, "wb") as fh:
            fh.write(SERIES)
        with patched(fx, "_download", lambda url, timeout: b"<html>\n<body>503</body>\n</html>\n"):
            try:
                run("--root", root, "fx-update")
            except ValueError:
                pass
            else:
                raise AssertionError("an error page must not pass as the series")
        with open(path, "rb") as fh:
            assert fh.read() == SERIES


def test_crawl_gives_up_at_once_and_exits_1_when_the_site_does_not_answer():
    calls = []

    def counted(req, timeout=None):
        calls.append(req.full_url)
        return refuse(req, timeout)

    with tempfile.TemporaryDirectory() as root:
        config_without_delay(root)
        with patched(urllib.request, "urlopen", counted):
            code, out, err = run("--root", root, "crawl", "--year", "1405")
        assert code == 1, (out, err)
        assert len(calls) == 2 and "did not answer" in out, (calls, out)      # the probe and its one retry
        assert not os.path.exists(os.path.join(root, "data", "manifest", "large_current.csv"))


def test_three_dead_addresses_in_a_row_stop_the_crawl():
    http = Http("https://cbi.ir", "test", delay=0)
    with patched(urllib.request, "urlopen", refuse):
        for n in (1, 2):
            try:
                http.get(f"/page/{n}.aspx")
            except FetchError:
                continue
            raise AssertionError("a dead address must raise FetchError")
        try:
            http.get("/page/3.aspx")
        except SiteUnreachable:
            return
    raise AssertionError("the third dead address in a row must stop the crawl")


def test_a_missing_page_is_asked_for_once():
    calls = []

    def missing(req, timeout=None):
        calls.append(req.full_url)
        raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, None)

    http = Http("https://cbi.ir", "test", delay=0)
    with patched(urllib.request, "urlopen", missing):
        try:
            http.get("/page/1.aspx")
        except FetchError:
            pass
    assert calls == ["https://cbi.ir/page/1.aspx"], calls


def test_a_crawl_stopped_part_way_says_what_it_kept():
    from bank_loans_ir import crawl as crawl_mod

    def stopped(*args, **kwargs):
        return dict(quarters=19, listed=500, new=0, downloaded=99, no_file=0, failed=9, stopped=True,
                    notes=["stopped: 3 addresses in a row could not be read"])

    with tempfile.TemporaryDirectory() as root:
        config_without_delay(root)
        with patched(crawl_mod, "crawl", stopped):
            code, out, err = run("--root", root, "crawl")
    assert code == 1, (out, err)
    assert "99 files downloaded before that are kept" in out + err, (out, err)
    assert "nothing else was done" not in out + err
