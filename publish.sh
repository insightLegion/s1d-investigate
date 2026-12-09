#!/bin/sh
# Publish the console and an ENCRYPTED investigate.db to GitHub Pages. encrypt.py writes 32 MB ciphertext parts
# (Pages: 100 MB a file, 1 GB a site) and keys.json, where the data key is wrapped once per access code in
# ~/.config/s1d/investigate-codes. One orphan commit is force-pushed to gh-pages, so the repo keeps no old copies.
#   ./publish.sh /path/to/investigate.db [owner/repo]
set -eu
DB=${1:?usage: publish.sh investigate.db [owner/repo]}
REPO=${2:-insightLegion/s1d-investigate-beta}
HERE=$(cd "$(dirname "$0")" && pwd)
OUT=$(mktemp -d)
trap 'rm -rf "$OUT"' EXIT
cp -r "$HERE/site/." "$OUT"
python3 "$HERE/encrypt.py" "$DB" "$OUT/db"
# never publish the plain database: the first part must not start with the SQLite header
if head -c 15 "$OUT/db/db.000" | grep -q "SQLite format"; then echo "db.000 is not encrypted" >&2; exit 1; fi
du -sh "$OUT"
cd "$OUT"
git init -q -b gh-pages
git add -A
git -c commit.gpgsign=false commit -qm "Console and data of $(date +%F)"
git push -f "https://github.com/$REPO.git" gh-pages
