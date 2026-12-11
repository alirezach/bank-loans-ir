#!/usr/bin/env bash
# Bank files are not in git. The Actions cache carries them between runs, but GitHub deletes
# a cache nobody has read for 7 days. This script keeps a lasting copy: one zip per quarter
# in the release "raw-files".
#
#   raw_files_release.sh push   upload every quarter whose files changed since the last upload
#   raw_files_release.sh pull   bring the files back when data/raw is empty
#
# Needs gh, zip and unzip, and GH_TOKEN and GH_REPO in the environment.
set -euo pipefail

tag="raw-files"
sums="SHA256SUMS.txt"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

quarter_digest() {   # one hash over the names and contents of a quarter's files
  find "$1" -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum | sha256sum | cut -d' ' -f1
}

case "${1:-}" in
  push)
    if [ -z "$(find data/raw -type f -print -quit 2>/dev/null)" ]; then
      echo "no bank files on this machine; the release is left as it is"
      exit 0
    fi
    if ! gh release view "$tag" >/dev/null 2>&1; then
      gh release create "$tag" --latest=false \
        --title "Bank files as downloaded from cbi.ir" \
        --notes "One zip per dataset and quarter, exactly as the Central Bank of Iran published the files. Unzip at the repository root to get data/raw back. $sums lists a hash per zip's contents. The update workflow refreshes this release."
    fi
    gh release download "$tag" --pattern "$sums" --dir "$work" >/dev/null 2>&1 || true
    touch "$work/$sums"
    : > "$work/new"
    uploaded=0; kept=0
    for dir in data/raw/*/*/; do
      dir="${dir%/}"
      [ -n "$(find "$dir" -type f -print -quit)" ] || continue
      name="raw__$(basename "$(dirname "$dir")")__$(basename "$dir").zip"
      line="$(quarter_digest "$dir")  $name"
      if grep -qxF "$line" "$work/$sums"; then
        kept=$((kept + 1))
      else
        find "$dir" -type f | LC_ALL=C sort | zip -q -X -@ "$work/$name"
        gh release upload "$tag" "$work/$name" --clobber
        rm -f "$work/$name"
        uploaded=$((uploaded + 1))
        echo "uploaded $name"
      fi
      echo "$line" >> "$work/new"
    done
    # The list goes up last: a run that dies half way uploads the rest next time.
    cp "$work/new" "$work/$sums"
    gh release upload "$tag" "$work/$sums" --clobber
    echo "release $tag: $uploaded quarter(s) uploaded, $kept unchanged"
    ;;
  pull)
    if [ -n "$(find data/raw -type f -print -quit 2>/dev/null)" ]; then
      echo "bank files are already here"
      exit 0
    fi
    if ! gh release view "$tag" >/dev/null 2>&1; then
      echo "no release $tag yet; the crawl will download from cbi.ir"
      exit 0
    fi
    gh release download "$tag" --pattern 'raw__*.zip' --dir "$work"
    n=0
    for z in "$work"/raw__*.zip; do
      unzip -q -o "$z" -d .
      n=$((n + 1))
    done
    echo "restored $n quarter(s) from release $tag"
    ;;
  *)
    echo "usage: $0 push|pull" >&2
    exit 2
    ;;
esac
