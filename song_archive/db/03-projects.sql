-- Projects (2026-12-09)
--
-- A project is the band or body of work a song belongs to (Jackie Puppet, Stupid Town ...).
-- People have projects and projects have people. A band is a project of kind 'band'; its people
-- are members, contributors, featured guests and so on.
--
-- Replaces the old model where a band was a person of kind 'group' with members in group_member.
-- Runs on a fresh database (the data steps then do nothing) and on the live one.

BEGIN;

CREATE TABLE project (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    slug        text NOT NULL UNIQUE,
    name        text NOT NULL UNIQUE,
    kind        text NOT NULL DEFAULT 'band',   -- band, solo, duo, studio project ...
    notes       text,
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE project_member (
    project_id  bigint NOT NULL REFERENCES project(id) ON DELETE CASCADE,
    person_id   bigint NOT NULL REFERENCES person(id) ON DELETE CASCADE,
    relation    text NOT NULL DEFAULT 'member',  -- member, contributor, featured ...
    role        text,                            -- guitar, vocals, producer ...
    PRIMARY KEY (project_id, person_id, relation)
);

CREATE TABLE song_project (
    song_id     bigint NOT NULL REFERENCES song(id) ON DELETE CASCADE,
    project_id  bigint NOT NULL REFERENCES project(id) ON DELETE CASCADE,
    PRIMARY KEY (song_id, project_id)
);

-- Credits can name a project instead of a person.
ALTER TABLE version_credit ALTER COLUMN person_id DROP NOT NULL,
    ADD COLUMN project_id bigint REFERENCES project(id),
    ADD CONSTRAINT version_credit_one_party CHECK ((person_id IS NULL) <> (project_id IS NULL));
ALTER TABLE take_credit ALTER COLUMN person_id DROP NOT NULL,
    ADD COLUMN project_id bigint REFERENCES project(id),
    ADD CONSTRAINT take_credit_one_party CHECK ((person_id IS NULL) <> (project_id IS NULL));

-- Project vocabularies: a blank project means shared.
ALTER TABLE theme          ADD COLUMN project_id bigint REFERENCES project(id);
ALTER TABLE location       ADD COLUMN project_id bigint REFERENCES project(id);
ALTER TABLE setting        ADD COLUMN project_id bigint REFERENCES project(id);
ALTER TABLE song_character ADD COLUMN project_id bigint REFERENCES project(id);
ALTER TABLE collection     ADD COLUMN project_id bigint REFERENCES project(id);

CREATE INDEX ON project_member (person_id);
CREATE INDEX ON song_project (project_id);
CREATE INDEX ON version_credit (project_id);
CREATE INDEX ON take_credit (project_id);

-- ── Data: bands become projects ────────────────────────────────────────────────
CREATE TEMP TABLE band_map AS SELECT id AS person_id, NULL::bigint AS project_id FROM person WHERE kind = 'group';

INSERT INTO project (slug, name, kind, notes)
SELECT coalesce(nullif(p.slug, ''), lower(regexp_replace(p.name, '[^A-Za-z0-9]+', '-', 'g'))), p.name, 'band', nullif(p.notes, '')
  FROM person p WHERE p.kind = 'group';
UPDATE band_map b SET project_id = pr.id FROM person p, project pr WHERE p.id = b.person_id AND pr.name = p.name;

INSERT INTO project_member (project_id, person_id, relation, role)
SELECT b.project_id, g.member_id, 'member', g.role FROM group_member g JOIN band_map b ON b.person_id = g.group_id;

UPDATE version_credit c SET project_id = b.project_id, person_id = NULL FROM band_map b WHERE c.person_id = b.person_id;
UPDATE take_credit    c SET project_id = b.project_id, person_id = NULL FROM band_map b WHERE c.person_id = b.person_id;

-- A band that also appears as a character in a song keeps its person row, as a character.
UPDATE person p SET kind = 'character' FROM band_map b
 WHERE p.id = b.person_id AND EXISTS (SELECT 1 FROM song_character sc WHERE sc.person_id = p.id);
DELETE FROM person p USING band_map b WHERE p.id = b.person_id AND p.kind = 'group';

DROP TABLE group_member;
ALTER TABLE person DROP CONSTRAINT person_kind_check,
    ADD CONSTRAINT person_kind_check CHECK (kind IN ('human', 'ai', 'character'));

-- ── Data: songs and tags go to Jackie Puppet ─────────────────────────────────────
-- Everything in the archive so far is Jackie Puppet material. Songs credited to another band
-- also join that band.
INSERT INTO song_project (song_id, project_id)
SELECT s.id, pr.id FROM song s, project pr WHERE pr.slug = 'jackie-puppet';
INSERT INTO song_project (song_id, project_id)
SELECT DISTINCT v.song_id, c.project_id FROM version_credit c JOIN version v ON v.id = c.version_id WHERE c.project_id IS NOT NULL
UNION
SELECT DISTINCT v.song_id, c.project_id FROM take_credit c JOIN take t ON t.id = c.take_id JOIN version v ON v.id = t.version_id
 WHERE c.project_id IS NOT NULL
ON CONFLICT DO NOTHING;

UPDATE theme          SET project_id = (SELECT id FROM project WHERE slug = 'jackie-puppet');
UPDATE location       SET project_id = (SELECT id FROM project WHERE slug = 'jackie-puppet');
UPDATE setting        SET project_id = (SELECT id FROM project WHERE slug = 'jackie-puppet');
UPDATE song_character SET project_id = (SELECT id FROM project WHERE slug = 'jackie-puppet');
UPDATE collection     SET project_id = (SELECT id FROM project WHERE slug = 'jackie-puppet');

COMMIT;
