"""Walk cbi.ir: year page -> quarter pages -> one file per bank, and keep the manifest up to date.

The manifest (data/manifest/<dataset>.csv) is the record of what the site lists.
States: pending (listed, not downloaded), fetched (file is under data/raw),
no_file (the list entry does not lead to an Excel file).

Not yet run against the live site from this code: the list parser is tested on
saved markup only. Unknown page layouts stop the crawl instead of being guessed.
"""
from __future__ import annotations

import csv
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request

from bs4 import BeautifulSoup

from .readers import XLS_MAGIC, XLSX_MAGIC
from .textnorm import clean_text, to_ascii_digits

FIELDS = ["dataset", "period", "page_id", "label", "published", "size_label", "orig_name",
          "file_url", "local_path", "state", "note"]
_LINK = re.compile(r"/(page|datedlist|simplelist)/(\d+)\.aspx", re.I)
_JDATE = re.compile(r"(1[34]\d{2})/(\d{1,2})/(\d{1,2})")
_SIZE = re.compile(r"(\d[\d.,]*)\s*(KB|MB|GB|B)\b", re.I)
_YEAR = re.compile(r"(1[34]\d{2})")
_UNSAFE = re.compile(r"[^\w.\-\u0600-\u06FF]+")


class ListFormatError(ValueError):
    """The page has neither of the two list layouts this crawler knows."""


class FetchError(IOError):
    pass


class Http:
    """One polite GET at a time: fixed delay, a few retries, a plain user agent."""

    def __init__(self, base_url: str, user_agent: str, delay: float = 3, sleep=time.sleep, timeout: int = 60):
        self.base, self.ua, self.delay, self.sleep, self.timeout = base_url.rstrip("/"), user_agent, delay, sleep, timeout
        self._first = True

    def get(self, path: str) -> tuple[bytes, dict]:
        url = path if path.startswith("http") else self.base + path
        last = None
        for attempt in range(3):
            if not self._first:
                self.sleep(self.delay * (attempt + 1))
            self._first = False
            try:
                req = urllib.request.Request(url, headers={"User-Agent": self.ua})
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    return resp.read(), {k.lower(): v for k, v in resp.headers.items()}
            except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
                last = exc
        raise FetchError(f"{url}: {last}")

    def text(self, path: str) -> str:
        data, _ = self.get(path)
        return data.decode("utf-8", errors="replace")


def parse_list(html: str) -> list[dict]:
    """Rows of a cbi.ir list page, for both layouts: table.itemlist and ul.simplelist."""
    soup = BeautifulSoup(html, "html.parser")
    box = soup.select_one("table.itemlist") or soup.select_one("ul.simplelist")
    if box is None:
        raise ListFormatError("no table.itemlist or ul.simplelist on the page")
    out, seen = [], set()
    for a in box.find_all("a", href=True):
        m = _LINK.search(a["href"])
        if not m:
            continue
        kind, pid = m.group(1).lower(), m.group(2)
        if (kind, pid) in seen:
            continue
        seen.add((kind, pid))
        row = a.find_parent(["tr", "li"]) or a.parent
        label = clean_text(a.get_text(" ", strip=True))
        rest = to_ascii_digits(row.get_text(" ", strip=True)).replace(to_ascii_digits(a.get_text(" ", strip=True)), " ")
        date = _JDATE.search(rest)
        size = _SIZE.search(rest)
        out.append(dict(kind=kind, page_id=pid, label=label,
                        published=f"{date.group(1)}/{int(date.group(2)):02d}/{int(date.group(3)):02d}" if date else "",
                        size_label=f"{size.group(1)} {size.group(2).upper()}" if size else ""))
    return out


def quarter_key(label: str, months: dict, default_year=None) -> str | None:
    """'پایان شهریور ماه ۱۴۰۵' -> '1405-06'. None when the label names no known month."""
    text = to_ascii_digits(clean_text(label))
    month = next((mm for name, mm in months.items() if clean_text(name) in text), None)
    if month is None:
        return None
    year = _YEAR.search(text)
    year = year.group(1) if year else (str(default_year) if default_year else None)
    return f"{year}-{month}" if year else None


def read_manifest(path: str) -> dict:
    rows = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8-sig") as fh:
            for r in csv.DictReader(fh):
                rows[(r["period"], str(r["page_id"]))] = {k: r.get(k, "") or "" for k in FIELDS}
    return rows


def write_manifest(path: str, rows: dict) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        w.writeheader()
        for key in sorted(rows, key=lambda k: (k[0], int(k[1]))):
            w.writerow(rows[key])


def _filename(headers: dict) -> str:
    cd = headers.get("content-disposition", "")
    m = re.search(r"filename\*=(?:UTF-8'')?([^;]+)", cd, re.I) or re.search(r'filename="?([^";]+)"?', cd, re.I)
    if not m:
        return ""
    name = urllib.parse.unquote(m.group(1).strip())
    try:  # servers often send UTF-8 bytes in a Latin-1 header
        name = name.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        pass
    return _UNSAFE.sub("_", os.path.basename(name)).strip("_")


def download(http, row: dict, prefix: str, root: str) -> None:
    data, headers = http.get(f"/page/{row['page_id']}.aspx")
    ext = "xlsx" if data[:4] == XLSX_MAGIC else "xls" if data[:4] == XLS_MAGIC else None
    if ext is None:
        row["state"] = "no_file"
        row["note"] = f"not an Excel file ({headers.get('content-type', 'unknown type')})"
        return
    name = _filename(headers)
    stem = f"{prefix}__{row['period']}__{row['page_id']}"
    if name and not name.lower().endswith("." + ext):
        name = f"{name}.{ext}"
    local = os.path.join("data", "raw", row["dataset"], row["period"], f"{stem}__{name}" if name else f"{stem}.{ext}")
    os.makedirs(os.path.dirname(os.path.join(root, local)), exist_ok=True)
    with open(os.path.join(root, local), "wb") as fh:
        fh.write(data)
    row.update(state="fetched", local_path=local.replace(os.sep, "/"), orig_name=name or row.get("orig_name", ""), note="")


def crawl(cfg: dict, root: str = ".", dataset: str = "large_current", years=None, do_download: bool = True,
          limit: int | None = None, http=None, log=print) -> dict:
    ds = cfg["datasets"][dataset]
    http = http or Http(cfg["base_url"], cfg["user_agent"], cfg.get("delay_seconds", 3))
    path = os.path.join(root, "data", "manifest", f"{dataset}.csv")
    rows = read_manifest(path)
    report = dict(quarters=0, listed=0, new=0, downloaded=0, no_file=0, notes=[])
    want = {int(y) for y in years} if years else None

    found = {}
    for year, yid in sorted(ds.get("years", {}).items()):
        if want and int(year) not in want:
            continue
        items = None
        for url in (f"/datedlist/{yid}.aspx", f"/simplelist/{yid}.aspx", f"{ds['category']}?docId={yid}"):
            try:
                items = parse_list(http.text(url))
                break
            except (ListFormatError, FetchError) as exc:
                last = exc
        if items is None:
            report["notes"].append(f"year {year}: page not read ({last})")
            continue
        for it in items:
            if it["kind"] == "page":
                continue
            period = quarter_key(it["label"], cfg["months"], default_year=year)
            if period is None:
                report["notes"].append(f"year {year}: link without a known month: {it['label']!r}")
            else:
                found[period] = (it["kind"], it["page_id"])
    for period, pid in ds.get("quarters", {}).items():
        if want and int(period[:4]) not in want:
            continue
        if period not in found:
            found[period] = (None, str(pid))
            report["notes"].append(f"{period}: not found on the year page, taken from config")
        elif found[period][1] != str(pid):
            report["notes"].append(f"{period}: the site says list {found[period][1]}, config says {pid}")

    for period, (kind, pid) in sorted(found.items()):
        items = None
        for k in dict.fromkeys([kind or "datedlist", "datedlist", "simplelist"]):
            try:
                items = parse_list(http.text(f"/{k}/{pid}.aspx"))
                break
            except (ListFormatError, FetchError) as exc:
                last = exc
        if items is None:
            report["notes"].append(f"{period}: list {pid} not read ({last})")
            continue
        report["quarters"] += 1
        for it in items:
            if it["kind"] != "page":
                continue
            report["listed"] += 1
            key = (period, it["page_id"])
            row = rows.get(key)
            if row is None:
                report["new"] += 1
                row = rows[key] = dict.fromkeys(FIELDS, "")
                row.update(dataset=dataset, period=period, page_id=it["page_id"], state="pending",
                           file_url=f"{cfg['base_url']}/page/{it['page_id']}.aspx")
            row["label"] = it["label"] or row["label"]
            row["published"] = it["published"] or row["published"]
            row["size_label"] = it["size_label"] or row["size_label"]
        write_manifest(path, rows)

    if do_download:
        for key in sorted(rows, key=lambda k: (k[0], int(k[1])), reverse=True):  # newest quarters first
            row = rows[key]
            if row["dataset"] != dataset or (want and int(row["period"][:4]) not in want):
                continue
            missing = row["state"] == "fetched" and not os.path.exists(os.path.join(root, row["local_path"]))
            if row["state"] != "pending" and not missing:
                continue
            if limit is not None and report["downloaded"] + report["no_file"] >= limit:
                break
            try:
                download(http, row, ds.get("prefix", dataset), root)
            except FetchError as exc:
                report["notes"].append(f"{row['period']} {row['label']}: {exc}")
                continue
            report["downloaded" if row["state"] == "fetched" else "no_file"] += 1
            write_manifest(path, rows)
            log(f"{row['period']}  {row['label']}  {row['state']}")
    write_manifest(path, rows)
    return report
