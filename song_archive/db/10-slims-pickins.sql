-- Channel 7: "Slim's Pickin's", Jim's own riffs, demos and mixes from the slims_pickins collection,
-- one take per song (the last one he sent, usually the furthest along), in a fixed shuffled order.
-- Re-run after loading another year: psql -f 10-slims-pickins.sql  (add -v restart=1 to start the channel over now).
\if :{?seed} \else \set seed slims-pickins \endif
BEGIN;

INSERT INTO program (slug, name, description, project_id)
VALUES ('slims-pickins', 'Slim''s Pickin''s', 'Riffs, demos and mixes Slim sent the band: lockdown sketches, Beetle bait and works in progress.',
        (SELECT id FROM project WHERE slug = 'jackie-puppet'))
ON CONFLICT (slug) DO UPDATE SET name = EXCLUDED.name, description = EXCLUDED.description;

DELETE FROM program_item WHERE program_id = (SELECT id FROM program WHERE slug = 'slims-pickins');

WITH pick AS (
  SELECT DISTINCT ON (v.song_id) t.id AS take_id
    FROM collection c
    JOIN release r ON r.collection_id = c.id
    JOIN release_track rt ON rt.release_id = r.id
    JOIN take t ON t.id = rt.take_id AND t.audio_path IS NOT NULL AND t.duration_seconds > 0
    JOIN version v ON v.id = t.version_id
   WHERE c.slug = 'slims_pickins'
   ORDER BY v.song_id, r.released_on DESC NULLS LAST, rt.position DESC
)
INSERT INTO program_item (program_id, position, take_id)
SELECT (SELECT id FROM program WHERE slug = 'slims-pickins'),
       row_number() OVER (ORDER BY md5(:'seed' || '-' || take_id)), take_id
  FROM pick;

INSERT INTO channel (slug, name, position, project_id, program_id)
SELECT 'channel-7', 'Channel 7', 7, (SELECT id FROM project WHERE slug = 'jackie-puppet'),
       (SELECT id FROM program WHERE slug = 'slims-pickins')
 WHERE NOT EXISTS (SELECT 1 FROM channel WHERE slug = 'channel-7');

\if :{?restart}
UPDATE channel SET epoch = now() WHERE slug = 'channel-7';
\endif

COMMIT;
