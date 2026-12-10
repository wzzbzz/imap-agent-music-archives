#!/bin/sh
# One step: rebuild the public site from the local archive, then rsync it (and any missing MP3s) to jackiepuppet.com.
#   RADIO=user@host:/path/to/jackiepuppet.com/radio ./publish.sh        (DRY_RUN=1 to preview the upload)
# The local UI (docker compose up -d) must be running.
set -eu
cd "$(dirname "$0")"
: "${RADIO:?set RADIO=user@host:/path/to/jackiepuppet.com/radio}"
python3 export_static.py
./deploy_static.sh
