#!/bin/sh
# Reshuffle Channel 3 (Scrambled): new random order of every song with audio, picks up any new songs,
# and starts the new order from the top right now. Then run ./publish.sh to put it on jackiepuppet.com.
#   ./rescramble.sh            a fresh random order
#   ./rescramble.sh myseed     a repeatable order (same seed, same order)
set -eu
cd "$(dirname "$0")"
seed=${1:-$(date +%Y%m%d%H%M%S)-$$}
docker compose exec -T db psql -q -U archive song_archive -v ON_ERROR_STOP=1 -v seed="$seed" -v restart=1 < db/06-scrambled.sql
docker compose exec -T db psql -U archive song_archive -tA -c "
  SELECT 'Rescrambled (seed $seed): ' || count(*) || ' songs, ' || round(sum(t.duration_seconds) / 3600, 1) || ' hours. Starts with: ' ||
         (SELECT string_agg(title, ', ') FROM (SELECT s.title FROM program_item i JOIN take t ON t.id = i.take_id
            JOIN version v ON v.id = t.version_id JOIN song s ON s.id = v.song_id
           WHERE i.program_id = p.id ORDER BY i.position LIMIT 3) x)
    FROM program p JOIN program_item i ON i.program_id = p.id JOIN take t ON t.id = i.take_id
   WHERE p.slug = 'scrambled' GROUP BY p.id"
echo "Run ./publish.sh to put the new order on jackiepuppet.com."
