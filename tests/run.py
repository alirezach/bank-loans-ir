"""Run every test without pytest:  python tests/run.py"""
import importlib
import pathlib
import sys
import time
import traceback

here = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(here), str(here.parent / "src")]
total = failed = 0
for path in sorted(here.glob("test_*.py")):
    mod = importlib.import_module(path.stem)
    for name in sorted(n for n in dir(mod) if n.startswith("test_") and callable(getattr(mod, n))):
        total += 1
        t0 = time.time()
        try:
            getattr(mod, name)()
            print(f"ok    {path.stem}.{name}  ({time.time() - t0:.1f}s)")
        except Exception:
            failed += 1
            print(f"FAIL  {path.stem}.{name}")
            traceback.print_exc()
print(f"{total - failed} passed, {failed} failed")
sys.exit(1 if failed else 0)
