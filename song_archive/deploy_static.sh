#!/bin/sh
# Upload the static song site (built by export_static.py) and any MP3s the server doesn't have yet.
#
#   ./deploy_static.sh [-v]
#
# RADIO is the server folder behind http://jackiepuppet.com/radio/. The site's own parts are replaced:
# index.html, songs/, releases/, data/, art/. Everything else there (archives/, assets/, images/, share/,
# player.html, ...) is left alone. Any file this overwrites is first saved on the server under
# _backup/<date-time>/, so the previous /radio/ page can be put back. MP3s go to archives/ and existing
# files are never overwritten or deleted.
#
# By default it prints one line per step (files sent, size). -v (or VERBOSE=1) lists every file and shows
# per-file progress for the audio. DRY_RUN=1 shows what would be sent without sending it.
set -eu
[ "${1:-}" = "-v" ] && VERBOSE=1
RADIO=${RADIO:-jackiepuppet@jackiepuppet.com:/home/jackiepuppet/public_html/radio}   # override with RADIO=login@server:/folder
here=$(cd "$(dirname "$0")" && pwd)
site="$here/static_site"
[ -f "$site/index.html" ] || { echo "No $site: run python3 export_static.py first" >&2; exit 1; }
dry=${DRY_RUN:+--dry-run}
# One SSH connection for all the steps below, so a password (if the server asks for one) is typed once.
key=$HOME/.ssh/jackiepuppet_deploy; [ -f "$key" ] && keyopt="-i $key" || keyopt=""
export RSYNC_RSH="ssh $keyopt -o ControlMaster=auto -o ControlPath=$HOME/.ssh/cm-%r@%h:%p -o ControlPersist=120"
stamp=$(date +%Y-%m-%d_%H%M%S)
[ -n "$dry" ] && echo "(dry run: nothing is sent)"

# sync LABEL rsync-args...: quiet = one summary line from --stats; verbose = rsync's own file list.
sync() {
  label=$1; shift
  if [ -n "${VERBOSE:-}" ]; then
    echo "== $label"
    rsync -avz $dry "$@"
  else
    printf '%-34s' "$label"
    rsync -az $dry --stats "$@" | awk -F': ' '
      /^Number of files transferred/ {n=$2}
      /^Total transferred file size/ {split($2, a, " "); b=a[1]}
      END {printf "%5d files sent, %.1f MB\n", n, b/1e6}'
  fi
}

sync "Front page (old one -> _backup/)" --backup --backup-dir="_backup/$stamp" "$site/index.html" "$RADIO/"
for d in songs releases data art; do
  sync "$d/" --delete --backup --backup-dir="../_backup/$stamp/$d" "$site/$d/" "$RADIO/$d/"
done
if [ -n "${VERBOSE:-}" ] && [ -z "$dry" ]; then
  echo "== Audio the server lacks -> archives/"
  rsync -avz --progress --ignore-existing --files-from="$site/audio_files.txt" "$here/.." "$RADIO/"
else
  sync "Audio the server lacks" --ignore-existing --files-from="$site/audio_files.txt" "$here/.." "$RADIO/"
fi
[ -n "$dry" ] && echo "Dry run finished. Nothing was sent." || echo "Done. Backups of anything replaced: $RADIO/_backup/$stamp/"
