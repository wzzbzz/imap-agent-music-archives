#!/bin/sh
# Upload the static song site (built by export_static.py) and any MP3s the server doesn't have yet.
#
#   RADIO=user@host:/path/to/jackiepuppet.com/radio  ./deploy_static.sh
#
# RADIO is the server folder behind http://jackiepuppet.com/radio/. The site's own parts are replaced:
# index.html, songs/, releases/, data/, art/. Everything else there (archives/, assets/, images/, share/,
# player.html, ...) is left alone. Any file this overwrites is first saved on the server under
# _backup/<date-time>/, so the previous /radio/ page can be put back. MP3s go to archives/ and existing
# files are never overwritten or deleted. Add DRY_RUN=1 to see what would be sent without sending it.
set -eu
: "${RADIO:?set RADIO=user@host:/path/to/jackiepuppet.com/radio}"
here=$(cd "$(dirname "$0")" && pwd)
site="$here/static_site"
[ -f "$site/index.html" ] || { echo "No $site: run python3 export_static.py first" >&2; exit 1; }
dry=${DRY_RUN:+--dry-run}
stamp=$(date +%Y-%m-%d_%H%M%S)
keep="--backup --backup-dir=_backup/$stamp"    # relative to the destination folder

echo "== Front page -> $RADIO/index.html (old one kept in _backup/$stamp/)"
rsync -avz $dry $keep "$site/index.html" "$RADIO/"
for d in songs releases data art; do
  echo "== $d/ -> $RADIO/$d/"
  rsync -avz $dry --delete --backup --backup-dir="../_backup/$stamp/$d" "$site/$d/" "$RADIO/$d/"
done

echo "== Audio the site plays, only files the server lacks -> $RADIO/archives/"
rsync -avz $dry --ignore-existing --files-from="$site/audio_files.txt" "$here/.." "$RADIO/"
