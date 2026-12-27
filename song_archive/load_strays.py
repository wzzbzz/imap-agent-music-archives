"""Load a batch of stray emails (songs sent outside the collections) as one release.

A batch of another collection (e.g. slims_pickins/2020, Jim's own sends) gives its path instead of a year
and an archives/<path>/batch.json naming the collection, release and whose email it was.

Usage (from song_archive/):
  docker compose run --rm -v "$PWD:/load:ro" -v "$PWD/..:/archive:ro" \
    -e DATABASE_URL=postgresql://archive:archive@db:5432/song_archive \
    ui python /load/load_strays.py /archive 2025 [--dry-run]

Reads archives/strays/<batch>/plan.json, one row per audio file (built and reviewed by hand):
  same = ["take", id]  -> the release lists that existing take (same recording)
  same = ["file", row] -> same file as an earlier row (re-sent): reuse that row's take
  db_song             -> new take on that song (first version; fills in lyrics if the version has none)
  otherwise           -> new song + version (lyrics, writer credits) + take
Takes get no performer credits: the emails don't say who plays.
A row with "release": "<collection_slug>/<number>" (and "rel_pos") is listed in that release instead of the
batch's; its collection and release are created from archives/strays/<batch>/releases.json if missing.
"""
import os
import sys
import json

import psycopg

ROOT, BATCH = sys.argv[1], sys.argv[2]
DRY = "--dry-run" in sys.argv
# "2025" means strays/2025; "slims_pickins/2020" is a batch of another collection, described by its batch.json
REF = BATCH if "/" in BATCH else f"strays/{BATCH}"
BATCH = REF.rsplit("/", 1)[1]
_bj = os.path.join(ROOT, "archives", REF, "batch.json")
B = json.load(open(_bj)) if os.path.exists(_bj) else {}
COLL = B.get("collection", "strays")
FROM = B.get("from_label", "Brad's email")


def main():
    plan = json.load(open(os.path.join(ROOT, "archives", REF, "plan.json")))
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn, conn.cursor() as cur:
        def scalar(sql, *args):
            cur.execute(sql, args)
            row = cur.fetchone()
            return row[0] if row else None

        if scalar("SELECT id FROM release WHERE source_ref = %s", REF):
            sys.exit(f"{REF} already loaded")
        cur.execute("SELECT id, lower(name) FROM person")
        people = {n: i for i, n in cur.fetchall()}

        def person(name):
            pid = people.get(name.lower())
            if not pid:
                pid = scalar("INSERT INTO person (name, kind) VALUES (%s, 'human') RETURNING id", name)
                people[name.lower()] = pid
                print(f"    new person {name}")
            return pid

        coll = scalar("SELECT id FROM collection WHERE slug = %s", COLL) or scalar(
            "INSERT INTO collection (slug, name, kind, notes) VALUES (%s, %s, %s, %s) RETURNING id",
            COLL, B.get("collection_name", "Strays"), B.get("kind", "strays"),
            B.get("collection_notes", "Songs sent by email outside the regular collections, one release per batch."))
        rel = scalar("""INSERT INTO release (collection_id, number, name, released_on, source_ref, notes)
                        VALUES (%s, %s, %s, %s, %s, %s) RETURNING id""",
                     coll, int(BATCH), B.get("release_name", f"{BATCH} strays"), plan[-1]["email_date"], REF,
                     B.get("release_notes", f"Brad's {BATCH} emails with songs that aren't in a collection."))
        rdefs_path = os.path.join(ROOT, "archives", REF, "releases.json")
        rdefs = json.load(open(rdefs_path)) if os.path.exists(rdefs_path) else {}
        other = {}

        def other_release(ref):
            if ref not in other:
                d = rdefs[ref]
                if scalar("SELECT id FROM release WHERE source_ref = %s", ref):
                    sys.exit(f"{ref} already loaded")
                c = scalar("SELECT id FROM collection WHERE slug = %s", d["collection"]) or scalar(
                    "INSERT INTO collection (slug, name, kind, notes) VALUES (%s, %s, %s, %s) RETURNING id",
                    d["collection"], d["collection_name"], d["kind"], d.get("collection_notes"))
                other[ref] = scalar("""INSERT INTO release (collection_id, number, name, released_on, source_ref, notes)
                                       VALUES (%s, %s, %s, %s, %s, %s) RETURNING id""",
                                    c, d["number"], d["name"], d["released_on"], ref, d.get("notes"))
            return other[ref]

        new_songs, takes, counts = {}, {}, {}
        spos = 0
        for pos, t in enumerate(plan, 1):
            same = t.get("same")
            if same and same[0] == "take":
                take, what = same[1], "existing take"
            elif same and same[0] == "file":
                take, what = takes[same[1]], "re-sent file"
            else:
                sid = None
                if t["db_song"]:
                    sid = scalar("""SELECT song_id FROM (SELECT id song_id, title FROM song UNION ALL
                                    SELECT song_id, title FROM song_alt_title) x WHERE title = %s LIMIT 1""", t["db_song"])
                    if not sid:
                        sys.exit(f"no song {t['db_song']!r}")
                sid = sid or new_songs.get(t["title"])
                if sid:
                    vid = scalar("SELECT id FROM version WHERE song_id = %s ORDER BY id LIMIT 1", sid) or \
                        scalar("INSERT INTO version (song_id) VALUES (%s) RETURNING id", sid)
                    if t["lyrics"]:
                        cur.execute("UPDATE version SET lyrics = %s WHERE id = %s AND coalesce(lyrics, '') = ''", (t["lyrics"], vid))
                    what = "new take"
                else:
                    sid = scalar("INSERT INTO song (title, notes, source_ref) VALUES (%s, %s, %s) RETURNING id",
                                 t["title"], "Cover." if t["cover"] else None, f"{REF}/{t['uid']}#{pos}")
                    new_songs[t["title"]] = sid
                    vid = scalar("""INSERT INTO version (song_id, lyrics, credits_as_written, notes)
                                    VALUES (%s, %s, %s, %s) RETURNING id""",
                                 sid, t["lyrics"], ", ".join(t["writers"]), f"First seen: {REF} ({t['email_date']})")
                    for i, n in enumerate(t["writers"]):
                        cur.execute("""INSERT INTO version_credit (version_id, person_id, role, credit_as_written, position)
                                       VALUES (%s, %s, %s, %s, %s)""",
                                    (vid, person(n), "original song" if t["cover"] else "author", n, i))
                    what = "new song"
                take = scalar("""INSERT INTO take (version_id, recorded_on, audio_path, audio_md5, duration_seconds, notes, source_ref)
                                 VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id""",
                              vid, t["recorded"], t["path"], t["md5"], t["dur"],
                              (f"{t['note']}. " if t.get("note") else "")
                              + f"From {FROM} of {t['email_date']}: {t['subject']} (file: {t['file']})",
                              f"{REF}/{t['uid']}#{pos}")
                for i, n in enumerate(t.get("performers") or []):
                    cur.execute("""INSERT INTO take_credit (take_id, person_id, role, credit_as_written, position)
                                   VALUES (%s, %s, 'performer', %s, %s)""", (take, person(n), n, i))
            takes[pos - 1] = take
            if t.get("release"):
                cur.execute("""INSERT INTO release_track (release_id, take_id, position, title_as_listed, notes)
                               VALUES (%s, %s, %s, %s, %s)""",
                            (other_release(t["release"]), take, t["rel_pos"], t.get("listed_as") or t["title"],
                             t.get("track_note")))
            else:
                spos += 1
                cur.execute("""INSERT INTO release_track (release_id, take_id, position, title_as_listed, notes)
                               VALUES (%s, %s, %s, %s, %s)""", (rel, take, spos, t.get("db_song") or t["title"], f"Sent {t['email_date']}"))
            counts[what] = counts.get(what, 0) + 1
            print(f"  {pos:>2} {t['title']}: {what}")
        print(counts)
        if DRY:
            conn.rollback()
            print("(dry run, nothing written)")


if __name__ == "__main__":
    main()
