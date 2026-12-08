-- Song archive schema (Postgres 16)
--
-- Status: AI-DRAFT. Entity and column names are placeholders, not final.
--
-- Model:
--   Song      the song as an idea, independent of any lyric set or recording
--   Version   a variant of the song (e.g. a different lyric set; Twin Mops = 2 versions)
--   Take      one performance of a version, live or multitrack
--   Person    anyone credited, human or AI
--   Credits   sit on each Version (authorship) and on each Take (performance/production)
--
--   Collection > Release > Release track   how takes were published (Sonic Twist issues etc.)

CREATE TABLE person (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name        text NOT NULL UNIQUE,
    kind        text NOT NULL DEFAULT 'human' CHECK (kind IN ('human', 'ai', 'character', 'group')),  -- character: fictional singer; group: a band
    notes       text,
    created_at  timestamptz NOT NULL DEFAULT now()
);

-- Members of a group (a band is a person row with kind = 'group')
CREATE TABLE group_member (
    group_id    bigint NOT NULL REFERENCES person(id) ON DELETE CASCADE,
    member_id   bigint NOT NULL REFERENCES person(id) ON DELETE CASCADE,
    PRIMARY KEY (group_id, member_id)
);

CREATE TABLE song (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    title       text NOT NULL,
    notes       text,
    source_ref  text UNIQUE,     -- id in the source it was loaded from, e.g. song-0001
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE version (
    id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    song_id       bigint NOT NULL REFERENCES song(id) ON DELETE CASCADE,
    label         text,            -- e.g. "A", "B", "original", "rewrite"
    title         text,            -- only when this version is titled differently from the song
    lyrics        text,
    date_written  text,            -- free text on purpose: the archive has values like "1/19"
    credits_as_written text,       -- raw credit lines from the archive, before they become person credits
    notes         text,
    source_ref    text UNIQUE,
    created_at    timestamptz NOT NULL DEFAULT now()
);

-- Authorship of a version. Multiple authors per version, each with a role.
CREATE TABLE version_credit (
    id                 bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    version_id         bigint NOT NULL REFERENCES version(id) ON DELETE CASCADE,
    person_id          bigint NOT NULL REFERENCES person(id),
    role               text NOT NULL DEFAULT 'author',   -- e.g. lyrics, music, author
    credit_as_written  text,                             -- original credit line, kept verbatim
    position           int,
    UNIQUE (version_id, person_id, role)
);

CREATE TABLE take (
    id                bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    version_id        bigint NOT NULL REFERENCES version(id) ON DELETE CASCADE,
    kind              text CHECK (kind IN ('live', 'multitrack')),  -- null until known
    recorded_on       date,
    location          text,
    audio_path        text,          -- relative to the email archive root
    audio_md5         text UNIQUE,
    duration_seconds  numeric,
    notes             text,
    source_ref        text UNIQUE,
    created_at        timestamptz NOT NULL DEFAULT now()
);

-- Who performed or produced a take. Multiple people per take, each with a role.
CREATE TABLE take_credit (
    id                 bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    take_id            bigint NOT NULL REFERENCES take(id) ON DELETE CASCADE,
    person_id          bigint NOT NULL REFERENCES person(id),
    role               text NOT NULL DEFAULT 'performer',  -- e.g. vocals, guitar, producer
    credit_as_written  text,
    position           int,
    UNIQUE (take_id, person_id, role)
);

CREATE TABLE collection (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    slug        text NOT NULL UNIQUE,   -- e.g. sonic_twist
    name        text NOT NULL,
    kind        text,                   -- bound_volume / playlist / named_release
    notes       text
);

CREATE TABLE release (
    id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    collection_id  bigint NOT NULL REFERENCES collection(id) ON DELETE CASCADE,
    number         int,
    name           text,
    released_on    date,
    image_path     text,
    notes          text,
    source_ref     text UNIQUE,
    UNIQUE (collection_id, number)
);

CREATE TABLE release_track (
    id               bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    release_id       bigint NOT NULL REFERENCES release(id) ON DELETE CASCADE,
    take_id          bigint NOT NULL REFERENCES take(id),
    position         int NOT NULL,
    title_as_listed  text,
    notes            text,
    extra            jsonb,         -- other per-track fields from the archive (sources, links, track image)
    UNIQUE (release_id, position)
);

CREATE INDEX ON version (song_id);
CREATE INDEX ON version_credit (person_id);
CREATE INDEX ON take (version_id);
CREATE INDEX ON take_credit (person_id);
CREATE INDEX ON release (collection_id);
CREATE INDEX ON release_track (take_id);
