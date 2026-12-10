-- Radio (2026-12-10)
--
-- A channel is a looping program of takes that plays as if live: everyone tuned in hears the
-- same moment. Position in the loop = (now - epoch) mod total length of the program.

BEGIN;

CREATE TABLE channel (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    slug         text NOT NULL UNIQUE,
    name         text NOT NULL,
    description  text,
    epoch        timestamptz NOT NULL DEFAULT '2026-01-01 00:00:00+00',  -- the program's first track started here
    position     int NOT NULL DEFAULT 0,                                 -- order on the dial
    project_id   bigint REFERENCES project(id),
    created_at   timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE channel_item (
    channel_id  bigint NOT NULL REFERENCES channel(id) ON DELETE CASCADE,
    position    int NOT NULL,
    take_id     bigint NOT NULL REFERENCES take(id),
    PRIMARY KEY (channel_id, position)
);
CREATE INDEX ON channel_item (take_id);

-- Two starting channels.
INSERT INTO channel (slug, name, description, position, project_id) VALUES
  ('brads-2026', 'Brad''s 2026', 'Every song Brad Kleiman first emailed in 2026, in the order sent.', 1,
   (SELECT id FROM project WHERE slug = 'jackie-puppet')),
  ('sonic-twist', 'The Sonic Twist', 'Every issue of The Sonic Twist, first to latest.', 2,
   (SELECT id FROM project WHERE slug = 'jackie-puppet'));

INSERT INTO channel_item (channel_id, position, take_id)
SELECT (SELECT id FROM channel WHERE slug = 'brads-2026'), rt.position, rt.take_id
  FROM release_track rt JOIN release r ON r.id = rt.release_id
 WHERE r.source_ref = 'brad_kleiman_2026/1';

INSERT INTO channel_item (channel_id, position, take_id)
SELECT (SELECT id FROM channel WHERE slug = 'sonic-twist'),
       row_number() OVER (ORDER BY r.number, rt.position), rt.take_id
  FROM release_track rt JOIN release r ON r.id = rt.release_id JOIN collection c ON c.id = r.collection_id
 WHERE c.slug = 'sonic_twist';

COMMIT;
