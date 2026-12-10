#!/bin/sh
# Upload the static song site (built by export_static.py) and any MP3s the server doesn't have yet.
#
#   RADIO=user@host:/path/to/jackiepuppet.com/radio  ./deploy_static.sh
#
# RADIO is the server folder behind http://jackiepuppet.com/radio/ (the one holding archives/ and player.html).
# The site goes to $RADIO/new/ (replaced wholesale); MP3s go to $RADIO/archives/... and existing files are
# never overwritten or deleted. Add DRY_RUN=1 to see what would be sent without sending it.
set -eu
: "${RADIO:?set RADIO=user@host:/path/to/jackiepuppet.com/radio}"
here=$(cd "$(dirname "$0")" && pwd)
site="$here/static_site"
[ -f "$site/index.html" ] || { echo "No $site: run python3 export_static.py first" >&2; exit 1; }
dry=${DRY_RUN:+--dry-run}

echo "== Site -> $RADIO/new/"
rsync -avz $dry --delete --exclude audio_files.txt "$site/" "$RADIO/new/"

echo "== Audio the site plays, only files the server lacks -> $RADIO/archives/"
rsync -avz $dry --ignore-existing --files-from="$site/audio_files.txt" "$here/.." "$RADIO/"
