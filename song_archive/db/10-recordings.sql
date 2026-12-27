-- Raw recordings (2026-12-27): show and rehearsal files, audio or video, mostly unexplored.
--
-- A recording is one file. One file can hold many songs, so the songs hang off marks:
--   recording_mark        a moment (end_seconds empty) or a range in the file, with a note.
--                         Optionally linked to a song, or to a take once one is cut from it.
--                         Most marks start out unidentified.
--   recording_appearance  who is in the recording (or in one mark), with a free-text role.
-- Everything except the file path is optional.
--
-- Run once on the live database:
--   docker compose exec -T db psql -U archive song_archive -f - < db/10-recordings.sql

BEGIN;

CREATE TABLE recording (
    id                bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    file_path         text NOT NULL UNIQUE,     -- relative to the raw media folder (RAW_MEDIA_DIR)
    title             text,
    kind              text,                     -- show, rehearsal, jam, demo ... free text on purpose
    media             text CHECK (media IN ('audio', 'video')),
    recorded_on       date,
    recorded_at       timestamptz,              -- when the file says it started, if it says
    location          text,                     -- free text: "Jim's basement", "The Bitter End"
    source            text,                     -- device or origin: "iPhone 12", "Zoom H4n", "board feed"
    project_id        bigint REFERENCES project(id),
    duration_seconds  numeric,
    size_bytes        bigint,
    media_info        jsonb,                    -- tags read from the file (device, GPS, codec) as found
    notes             text,
    created_at        timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE recording_mark (
    id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    recording_id   bigint NOT NULL REFERENCES recording(id) ON DELETE CASCADE,
    start_seconds  numeric NOT NULL CHECK (start_seconds >= 0),
    end_seconds    numeric CHECK (end_seconds > start_seconds),   -- empty = a single moment
    label          text,                    -- short name: "Twin Mops (false start)", "tuning", "banter"
    note           text,
    song_id        bigint REFERENCES song(id) ON DELETE SET NULL,
    take_id        bigint REFERENCES take(id) ON DELETE SET NULL,
    created_at     timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE recording_appearance (
    id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    recording_id   bigint NOT NULL REFERENCES recording(id) ON DELETE CASCADE,
    mark_id        bigint REFERENCES recording_mark(id) ON DELETE CASCADE,   -- empty = the whole recording
    person_id      bigint REFERENCES person(id),
    project_id     bigint REFERENCES project(id),
    role           text,                    -- guitar, vocals, sound, audience, filming ...
    note           text,
    CONSTRAINT recording_appearance_one_party CHECK ((person_id IS NULL) <> (project_id IS NULL))
);

CREATE INDEX ON recording (recorded_on);
CREATE INDEX ON recording_mark (recording_id, start_seconds);
CREATE INDEX ON recording_mark (song_id);
CREATE INDEX ON recording_mark (take_id);
CREATE INDEX ON recording_appearance (recording_id);
CREATE INDEX ON recording_appearance (person_id);

-- The UI role only reads (default privileges cover this when run as archive; this makes it explicit).
GRANT SELECT ON recording, recording_mark, recording_appearance TO archive_reader;

COMMIT;
