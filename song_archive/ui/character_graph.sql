-- The character network as one JSON document: who is in which song, and who appears with whom.
-- Run: ./export_character_graph.sh  (writes character_graph.json)
WITH cs AS (SELECT DISTINCT song_id, person_id FROM song_character),
first_rel AS (
  SELECT DISTINCT ON (v.song_id) v.song_id, c.name || coalesce(' #' || r.number, '') AS release, r.released_on
    FROM version v JOIN take t ON t.version_id = v.id JOIN release_track rt ON rt.take_id = t.id
    JOIN release r ON r.id = rt.release_id JOIN collection c ON c.id = r.collection_id
   ORDER BY v.song_id, r.released_on NULLS LAST),
links AS (
  SELECT a.person_id AS a, b.person_id AS b, array_agg(a.song_id ORDER BY a.song_id) AS songs
    FROM cs a JOIN cs b ON a.song_id = b.song_id AND a.person_id < b.person_id
   GROUP BY 1, 2)
SELECT jsonb_pretty(jsonb_build_object(
  'generated', now()::date,
  'model', jsonb_build_object(
     'characters', 'People and characters tagged on songs. kind: character | human | ai. songs = ids of songs they appear in.',
     'songs', 'Songs that have at least one tagged character, with their first release and themes.',
     'themes', 'Theme tree (parent = broader theme), limited to themes used on these songs and their parents.',
     'links', 'Two characters who share at least one song; weight = number of shared songs.'),
  'characters', (SELECT jsonb_agg(jsonb_build_object('id', p.id, 'slug', p.slug, 'name', p.name, 'kind', p.kind,
                        'notes', p.notes, 'songs', (SELECT jsonb_agg(song_id ORDER BY song_id) FROM cs WHERE cs.person_id = p.id))
                        ORDER BY p.name)
                   FROM person p WHERE p.id IN (SELECT person_id FROM cs)),
  'songs', (SELECT jsonb_agg(jsonb_build_object('id', s.id, 'slug', s.slug, 'title', s.title,
                   'first_release', fr.release, 'released_on', fr.released_on,
                   'characters', (SELECT jsonb_agg(person_id ORDER BY person_id) FROM cs WHERE cs.song_id = s.id),
                   'themes', (SELECT jsonb_agg(st.theme_id ORDER BY st.theme_id) FROM song_theme st WHERE st.song_id = s.id))
                   ORDER BY s.title)
              FROM song s LEFT JOIN first_rel fr ON fr.song_id = s.id WHERE s.id IN (SELECT song_id FROM cs)),
  'themes', (WITH RECURSIVE used AS (
                 SELECT DISTINCT theme_id AS id FROM song_theme WHERE song_id IN (SELECT song_id FROM cs)
                 UNION SELECT t.parent_id FROM theme t JOIN used ON t.id = used.id WHERE t.parent_id IS NOT NULL)
             SELECT jsonb_agg(jsonb_build_object('id', t.id, 'slug', t.slug, 'name', t.name, 'parent', t.parent_id) ORDER BY t.name)
               FROM theme t WHERE t.id IN (SELECT id FROM used)),
  'links', (SELECT jsonb_agg(jsonb_build_object('a', a, 'b', b, 'weight', cardinality(songs), 'songs', to_jsonb(songs))
                   ORDER BY cardinality(songs) DESC, a, b) FROM links)
));
