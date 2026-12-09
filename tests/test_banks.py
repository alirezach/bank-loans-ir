"""Bank labels as the list pages spell them, and what `status` says about a manifest."""
import contextlib
import io
import os
import shutil
import tempfile

from bank_loans_ir.banks import Banks
from bank_loans_ir.cli import main

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HEADER = "dataset,period,page_id,label,published,size_label,orig_name,file_url,local_path,state,note"


def test_misspelt_labels_on_the_site_still_find_their_bank():
    banks = Banks(os.path.join(REPO, "config", "banks.csv"))
    # both come from the list of Azar 1403 on cbi.ir
    assert banks.match("گردشکری") == banks.match("بانک گردشگری") == "64"
    assert banks.match("ایرام و ونزوئلا") == banks.match("ایران و ونزوئلا") == "95"


def test_status_counts_the_files_on_this_machine_and_names_unknown_labels():
    with tempfile.TemporaryDirectory() as root:
        os.makedirs(os.path.join(root, "config"))
        shutil.copy(os.path.join(REPO, "config", "banks.csv"), os.path.join(root, "config", "banks.csv"))
        os.makedirs(os.path.join(root, "data", "manifest"))
        os.makedirs(os.path.join(root, "data", "raw"))
        with open(os.path.join(root, "data", "raw", "a.xls"), "wb") as fh:
            fh.write(b"x")
        rows = [HEADER,
                "lc,1405-06,1,ملت,,,,,data/raw/a.xls,fetched,",      # the file is here
                "lc,1405-06,2,ملی,,,,,data/raw/b.xls,fetched,",      # fetched on another machine
                "lc,1405-06,3,سینا,,,,,,pending,",
                "lc,1405-06,4,بانک ناشناس,,,,,,pending,",
                "lc,1405-03,5,دی,,,,,,no_file,"]
        with open(os.path.join(root, "data", "manifest", "lc.csv"), "w", encoding="utf-8", newline="") as fh:
            fh.write("\n".join(rows) + "\n")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            assert main(["--root", root, "status"]) == 0
        lines = [" ".join(line.split()) for line in out.getvalue().splitlines()]
        assert "1405-06 listed 4 on this machine 1 to fetch 3 no_file 0" in lines, lines
        assert "1405-03 listed 1 on this machine 0 to fetch 0 no_file 1" in lines, lines
        assert "all listed 5 on this machine 1 to fetch 3 no_file 1" in lines, lines
        assert any("بانک ناشناس" in line and "config/banks.csv" in line for line in lines), lines
