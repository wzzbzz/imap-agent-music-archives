-- Channel 5: "The Bold & The Beautiful", every song tagged with that theme or a theme under it
-- one take each, in a fixed shuffled order.
-- Re-run after tagging more songs: psql -f 08-bold-and-beautiful.sql  (add -v restart=1 to start the channel over now).
\if :{?seed} \else \set seed bold-and-beautiful \endif
BEGIN;

INSERT INTO program (slug, name, description, project_id)
VALUES ('bold-and-beautiful', 'The Bold & The Beautiful', 'Songs from the soap: Sheila Carter, Deacon, the Forresters, Logans and Spencers.',
        (SELECT id FROM project WHERE slug = 'jackie-puppet'))
ON CONFLICT (slug) DO UPDATE SET description = EXCLUDED.description;

DELETE FROM program_item WHERE program_id = (SELECT id FROM program WHERE slug = 'bold-and-beautiful');

WITH RECURSIVE th AS (
  SELECT id FROM theme WHERE slug = 'bold-and-the-beautiful'
  UNION SELECT c.id FROM theme c JOIN th ON c.parent_id = th.id
), songs AS (
  SELECT DISTINCT song_id FROM song_theme WHERE theme_id IN (SELECT id FROM th)
), pick AS (
  SELECT DISTINCT ON (s.song_id) t.id AS take_id
    FROM songs s
    JOIN version v ON v.song_id = s.song_id
    JOIN take t ON t.version_id = v.id AND t.audio_path IS NOT NULL AND NOT t.private AND t.duration_seconds > 0
    LEFT JOIN release_track rt ON rt.take_id = t.id
    LEFT JOIN release r ON r.id = rt.release_id
   ORDER BY s.song_id, r.released_on NULLS LAST, t.recorded_on DESC NULLS LAST, t.id DESC
)
INSERT INTO program_item (program_id, position, take_id)
SELECT (SELECT id FROM program WHERE slug = 'bold-and-beautiful'),
       row_number() OVER (ORDER BY md5(:'seed' || '-' || take_id)), take_id
  FROM pick;

INSERT INTO channel (slug, name, position, project_id, program_id)
SELECT 'channel-5', 'Channel 5', 5, (SELECT id FROM project WHERE slug = 'jackie-puppet'),
       (SELECT id FROM program WHERE slug = 'bold-and-beautiful')
 WHERE NOT EXISTS (SELECT 1 FROM channel WHERE slug = 'channel-5');

\if :{?restart}
UPDATE channel SET epoch = now() WHERE slug = 'channel-5';
\endif

COMMIT;
