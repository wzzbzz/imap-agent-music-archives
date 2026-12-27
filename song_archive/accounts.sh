#!/bin/bash
# Accounts: ./accounts.sh invite EMAIL [--name N] [--person NAME] [--admin] | list | disable EMAIL | enable EMAIL
# Runs in the UI container, which has the mailer and the MAIL_TRANSPORT setting.
cd "$(dirname "$0")"
exec docker compose run --rm -v "$PWD:/load:ro" \
  -e DATABASE_URL=postgresql://archive:${ARCHIVE_DB_PASSWORD:-archive}@db:5432/song_archive \
  ui python /load/accounts.py "$@"
