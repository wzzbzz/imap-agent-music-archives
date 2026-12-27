-- Private takes (2026-12-27): a take cut from a raw recording (./recordings.sh extract) starts private.
-- Private takes play in the local app but never reach jackiepuppet.com: song pages built for the static site leave them out,
-- export_static.py never uploads their audio, and the channel scripts (06-09) skip them.
-- Make one public: ./recordings.sh publish-take TAKE_ID
-- On a fresh database 01-schema.sql already has the column; this is for the live one:
--   docker compose exec -T db psql -U archive song_archive -f - < db/11-private-takes.sql
ALTER TABLE take ADD COLUMN IF NOT EXISTS private boolean NOT NULL DEFAULT false;
