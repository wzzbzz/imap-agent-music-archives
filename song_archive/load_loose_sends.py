"""Load Brad's 'Loose Sends: Volume 1' (email of 2026-06-14) as a release of existing takes.

Brad's own audio zip (on Drive) wasn't reachable, so each of his 139 files is linked to the take already in the DB
that is the same song and, where there are several, the closest file name / date. Reads
strays/docs_msg/loose_sends_release.json. take may be an id, "song:<title>" (that song's only take),
"path:<uid>" (take whose audio_path has that email uid), or "new:hideaway" (a take created here from Brad's
2025-02-17 email, which the 2025 strays pass missed).
Usage: ... ui python /load/load_loose_sends.py /archive [--dry-run]
"""
import json, os, sys
import psycopg

ROOT = sys.argv[1]; DRY = "--dry-run" in sys.argv; REF = "loose_sends/1"
rows = json.load(open(os.path.join(ROOT, "strays/docs_msg/loose_sends_release.json")))
with psycopg.connect(os.environ["DATABASE_URL"]) as conn, conn.cursor() as cur:
    def scalar(sql, *a):
        cur.execute(sql, a); r = cur.fetchone(); return r[0] if r else None
    if scalar("SELECT id FROM release WHERE source_ref = %s", REF):
        sys.exit("already loaded")
    coll = scalar("SELECT id FROM collection WHERE slug = 'loose_sends'") or scalar(
        "INSERT INTO collection (slug, name, kind, notes) VALUES ('loose_sends', 'Loose Sends', 'bound_volume', %s) RETURNING id",
        "Brad's own collections of songs he emailed over the years that aren't in any other collection.")
    rel = scalar("""INSERT INTO release (collection_id, number, name, released_on, source_ref, notes)
                    VALUES (%s, 1, 'Loose Sends: Volume 1', '2026-06-14', %s, %s) RETURNING id""", coll, REF,
                 "Brad's compilation of 139 emailed songs, with a tracklist and lyrics book (email of 2026-06-14). "
                 "His audio zip wasn't reachable; tracks link to the matching takes already in the archive.")
    for r in rows:
        t = r["take"]
        if isinstance(t, str) and t.startswith("song:"):
            t = scalar("""SELECT t.id FROM take t JOIN version v ON v.id = t.version_id JOIN song s ON s.id = v.song_id
                          WHERE s.title = %s ORDER BY t.id LIMIT 1""", t[5:])
        elif isinstance(t, str) and t.startswith("path:"):
            t = scalar("SELECT id FROM take WHERE audio_path LIKE %s ORDER BY id LIMIT 1", f"%/{t[5:]}_%")
        elif t == "new:hideaway":
            vid = scalar("""SELECT v.id FROM version v JOIN song s ON s.id = v.song_id
                            WHERE s.title = 'Welcome To The Hideaway' ORDER BY v.id LIMIT 1""")
            path = "archives/strays/2025/audio/709975_06 Welcome To The Hideaway - 2025-02.mp3"
            t = scalar("""INSERT INTO take (version_id, audio_path, audio_md5, duration_seconds, notes, source_ref)
                          VALUES (%s, %s, 'db69ed6310013d58604bf4018501ce51', 160.65, %s, 'strays/2025/709975#6') RETURNING id""",
                       vid, path, "Recorded Feb 2025. From Brad's email of 2025-02-17: an now one about Saved By The Bell! "
                                  "(file: 06 Welcome To The Hideaway - 2025-02.mp3)")
        if not t:
            sys.exit(f"no take for {r['code']}")
        cur.execute("""INSERT INTO release_track (release_id, take_id, position, title_as_listed, notes)
                       VALUES (%s, %s, %s, %s, %s)""",
                    (rel, t, r["pos"], r["listed"],
                     f"{r['code']}: {r['file']}" + (f" ({'; '.join(r['meta'])})" if r["meta"] else "") + f". Take: {r['how']}."))
    print(len(rows), "tracks")
    if DRY:
        conn.rollback(); print("(dry run)")
