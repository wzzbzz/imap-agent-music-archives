-- Channel 3: "Scrambled", the whole library in a fixed shuffled order.
-- One take per song: the take on the song's first release if it has one, otherwise its newest playable take.
-- The order comes from an md5 of a seed plus the take id, so it is shuffled but fixed until the seed changes
-- (everyone's browser agrees on what's playing). ./rescramble.sh picks a new seed and restarts the channel.
-- Run by hand: psql -v seed=whatever -f 06-scrambled.sql  (no seed = the original order).
\if :{?seed} \else \set seed scrambled \endif
BEGIN;

INSERT INTO program (slug, name, description, project_id)
VALUES ('scrambled', 'Scrambled', 'The entire library, one take of every song, shuffled.',
        (SELECT id FROM project WHERE slug = 'jackie-puppet'))
ON CONFLICT (slug) DO NOTHING;

DELETE FROM program_item WHERE program_id = (SELECT id FROM program WHERE slug = 'scrambled');

WITH pick AS (
  SELECT DISTINCT ON (s.id) t.id AS take_id
    FROM song s
    JOIN version v ON v.song_id = s.id
    JOIN take t ON t.version_id = v.id AND t.audio_path IS NOT NULL AND NOT t.private
    LEFT JOIN release_track rt ON rt.take_id = t.id
    LEFT JOIN release r ON r.id = rt.release_id
   ORDER BY s.id, r.released_on NULLS LAST, t.recorded_on DESC NULLS LAST, t.id DESC
)
INSERT INTO program_item (program_id, position, take_id)
SELECT (SELECT id FROM program WHERE slug = 'scrambled'),
       row_number() OVER (ORDER BY md5(:'seed' || '-' || take_id)), take_id
  FROM pick;

INSERT INTO channel (slug, name, position, project_id, program_id)
SELECT 'channel-3', 'Channel 3', 3, (SELECT id FROM project WHERE slug = 'jackie-puppet'),
       (SELECT id FROM program WHERE slug = 'scrambled')
 WHERE NOT EXISTS (SELECT 1 FROM channel WHERE slug = 'channel-3');

-- A new order starts from its first track now (only when a seed was given, i.e. a rescramble).
\if :{?restart}
UPDATE channel SET epoch = now() WHERE slug = 'channel-3';
\endif

COMMIT;
