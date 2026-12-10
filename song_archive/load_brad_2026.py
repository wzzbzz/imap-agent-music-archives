"""Collection "Brad Kleiman's 2026": every song Brad first emailed in 2026, in send order.

Each track is the song's first-sent take. Input: strays/brad_2026_release.json ([take_id, first_sent_date] rows).
Rerunnable: replaces the release's tracks.
Usage: python load_brad_2026.py <archive root>
"""
import json, os, sys
import psycopg

root = sys.argv[1]
rows = json.load(open(os.path.join(root, "strays/brad_2026_release.json")))
with psycopg.connect(os.environ["DATABASE_URL"]) as conn, conn.cursor() as cur:
    cur.execute("""INSERT INTO collection (slug, name, kind, notes, project_id)
                   VALUES ('brad_kleiman_2026', 'Brad Kleiman''s 2026', 'playlist',
                           'Every song Brad Kleiman first emailed in 2026, in the order sent.',
                           (SELECT id FROM project WHERE slug = 'jackie-puppet'))
                   ON CONFLICT (slug) DO UPDATE SET name = EXCLUDED.name RETURNING id""")
    cid = cur.fetchone()[0]
    cur.execute("""INSERT INTO release (collection_id, number, name, released_on, source_ref)
                   VALUES (%s, 1, 'Brad Kleiman''s 2026', '2026-12-10', 'brad_kleiman_2026/1')
                   ON CONFLICT (source_ref) DO UPDATE SET name = EXCLUDED.name RETURNING id""", (cid,))
    rid = cur.fetchone()[0]
    cur.execute("DELETE FROM release_track WHERE release_id = %s", (rid,))
    for pos, (take_id, sent) in enumerate(rows, 1):
        cur.execute("""INSERT INTO release_track (release_id, take_id, position, notes)
                       VALUES (%s, %s, %s, %s)""", (rid, take_id, pos, f"first sent {sent}"))
    print("release", rid, "tracks", len(rows))
