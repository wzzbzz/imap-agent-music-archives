-- Programs (2026-12-10)
--
-- A channel is a slot on the dial (Channel 1, Channel 2). A program is the content it plays:
-- an ordered list of takes. A channel plays its current program, looping, as if live.

BEGIN;

CREATE TABLE program (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    slug         text NOT NULL UNIQUE,
    name         text NOT NULL,
    description  text,
    project_id   bigint REFERENCES project(id),
    created_at   timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE program_item (
    program_id  bigint NOT NULL REFERENCES program(id) ON DELETE CASCADE,
    position    int NOT NULL,
    take_id     bigint NOT NULL REFERENCES take(id),
    PRIMARY KEY (program_id, position)
);
CREATE INDEX ON program_item (take_id);

ALTER TABLE channel ADD COLUMN program_id bigint REFERENCES program(id);

-- Each existing channel's track list becomes a program, and the channel takes a plain name.
INSERT INTO program (slug, name, description, project_id)
SELECT CASE c.slug WHEN 'brads-2026' THEN '2026-bk-demos' WHEN 'sonic-twist' THEN 'sonic-twist-radio' ELSE c.slug END,
       CASE c.slug WHEN 'brads-2026' THEN '2026 BK Demos' WHEN 'sonic-twist' THEN 'Sonic Twist Radio' ELSE c.name END,
       c.description, c.project_id
  FROM channel c;

INSERT INTO program_item (program_id, position, take_id)
SELECT p.id, i.position, i.take_id
  FROM channel_item i JOIN channel c ON c.id = i.channel_id
  JOIN program p ON p.slug = CASE c.slug WHEN 'brads-2026' THEN '2026-bk-demos' WHEN 'sonic-twist' THEN 'sonic-twist-radio' ELSE c.slug END;

UPDATE channel c SET program_id = p.id
  FROM program p WHERE p.slug = CASE c.slug WHEN 'brads-2026' THEN '2026-bk-demos' WHEN 'sonic-twist' THEN 'sonic-twist-radio' ELSE c.slug END;

UPDATE channel SET slug = 'channel-' || position, name = 'Channel ' || position, description = NULL;

DROP TABLE channel_item;

COMMIT;
