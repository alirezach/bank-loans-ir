#!/usr/bin/env bash
# Copy this build's dashboard data to the branch gh-pages, folder data/, so the published
# dashboard (https://alirezach.github.io/bank-loans-ir/) shows it without being rebuilt. The
# page itself (index.html, app.part*.txt) is not touched: it reads data/dashboard_years.json,
# then data/dashboard_<year>.json and data/trend.json. When the data equals what is already
# published (apart from the build time) nothing is committed.
set -euo pipefail
out=data/out
shopt -s nullglob
files=("$out"/dashboard_years.json "$out"/dashboard_[0-9]*.json "$out"/trend.json)
if [ "${#files[@]}" -lt 3 ]; then echo "::error::The build wrote no archive for the dashboard."; exit 1; fi
for f in "${files[@]}"; do [ -s "$f" ] || { echo "::error::$f is empty"; exit 1; }; done

site=$(mktemp -d)
git fetch --depth 1 origin gh-pages
git worktree add --detach "$site" FETCH_HEAD
trap 'git worktree remove --force "$site" || true' EXIT
mkdir -p "$site/data"

if python3 - "$site/data" "${files[@]}" <<'PY'
import json, os, sys
site, new = sys.argv[1], sys.argv[2:]
def body(path):
    with open(path, encoding="utf-8") as fh:
        d = json.load(fh)
    if isinstance(d, dict) and isinstance(d.get("meta"), dict):
        d["meta"].pop("generated", None)
    return d
old = sorted(f for f in os.listdir(site) if f.endswith(".json"))
if old != sorted(os.path.basename(f) for f in new):
    sys.exit(1)
sys.exit(0 if all(body(f) == body(os.path.join(site, os.path.basename(f))) for f in new) else 1)
PY
then
  echo "The published dashboard data is already current."
  exit 0
fi

rm -f "$site"/data/*.json
cp "${files[@]}" "$site/data/"
cd "$site"
git add -A data
git -c user.name="bank-loans-ir-bot" -c user.email="bank-loans-ir-bot@users.noreply.github.com" \
  commit -q -m "data: dashboard $(date -u +%F)"
git push origin HEAD:gh-pages
ls -l data
