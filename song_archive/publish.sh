#!/bin/sh
# One step: rebuild the public site from the local archive, then rsync it (and any missing MP3s) to jackiepuppet.com.
#
#   ./publish.sh [-v]
#
# Quiet by default: a few summary lines. -v (or VERBOSE=1) shows export progress and every file uploaded.
# DRY_RUN=1 previews the upload. The local UI (docker compose up -d) must be running.
set -eu
cd "$(dirname "$0")"
[ "${1:-}" = "-v" ] && export VERBOSE=1
RADIO=${RADIO:-jackiepuppet@jackiepuppet.com:/home/jackiepuppet/public_html/radio}   # override with RADIO=login@server:/folder
echo "Building the site from the local archive..."
python3 export_static.py ${VERBOSE:+--verbose}
echo "Uploading to $RADIO ..."
./deploy_static.sh
