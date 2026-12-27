#!/bin/bash
# Raw recordings: ./recordings.sh scan | list | show | set | mark | edit-mark | unmark | appear | unappear
# ./recordings.sh --help shows every option. Runs in the UI container (it has ffprobe and the raw media folder).
cd "$(dirname "$0")"
mkdir -p ../archives/raw_extracts   # extract writes MP3s here (the rest of archives/ stays read-only)
exec docker compose run --rm -v "$PWD:/load:ro" -v "$PWD/../archives/raw_extracts:/archive/archives/raw_extracts" \
  -e DATABASE_URL=postgresql://archive:${ARCHIVE_DB_PASSWORD:-archive}@db:5432/song_archive \
  ui python /load/recordings.py "$@"
