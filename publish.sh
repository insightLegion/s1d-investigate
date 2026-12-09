#!/bin/sh
# Publish the console and investigate.db to GitHub Pages: the db split in 32 MB parts (Pages: 100 MB a file, 1 GB a site),
# site/ copied beside it, one orphan commit force-pushed to gh-pages, so the repo keeps no old copies.
#   ./publish.sh /path/to/investigate.db [owner/repo]
set -eu
DB=${1:?usage: publish.sh investigate.db [owner/repo]}
REPO=${2:-insightLegion/s1d-investigate-data}
CHUNK=$((32 * 1024 * 1024))
OUT=$(mktemp -d)
trap 'rm -rf "$OUT"' EXIT
cp -r "$(dirname "$0")/site/." "$OUT"
mkdir "$OUT/db"
split -b "$CHUNK" -d -a 3 "$DB" "$OUT/db/db."
printf '{"serverMode":"chunked","requestChunkSize":%s,"databaseLengthBytes":%s,"serverChunkSize":%s,"urlPrefix":"db.","suffixLength":3,"cacheBust":"%s"}\n' \
  "$(sqlite3 "$DB" 'PRAGMA page_size')" "$(stat -c%s "$DB")" "$CHUNK" "$(date +%s)" > "$OUT/db/config.json"
du -sh "$OUT"
cd "$OUT"
git init -q -b gh-pages
git add -A
git -c commit.gpgsign=false commit -qm "Console and data of $(date +%F)"
git push -f "https://github.com/$REPO.git" gh-pages
