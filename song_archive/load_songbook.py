"""Load JP Songbook Vol 1 (the parts we have) as a release.

Usage (from song_archive/):
  docker compose run --rm -v "$PWD:/load:ro" -v "$PWD/..:/archive:ro" \
    -e DATABASE_URL=postgresql://archive:archive@db:5432/song_archive \
    ui python /load/load_songbook.py /archive [tracks.json] [--dry-run]

Run once per tracks file (tracks.json = letters E I K N Q U V Y Z from email; tracks2.json = the other
letters, from Jim's local copy). A second run appends to the release and renumbers it alphabetically.

Reads archives/jp_songbook/Volume_1/tracks.json (made from the Songbook zip file names:
"Title (writers) - date - PERFORMER.mp3"). For each track:
  same_take set -> the release lists that existing take (same recording, matched by duration)
  matched song  -> new take on the song's first version
  otherwise     -> new song + version (writer credits from the file name) + take
New takes get performer credits from the file name's performer tag. One transaction.
"""
import hashlib
import os
import re
import sys
import json

import psycopg

ROOT = sys.argv[1]
DRY = "--dry-run" in sys.argv
TRACKS = next((a for a in sys.argv[2:] if a.endswith(".json")), "tracks.json")
REL = "archives/jp_songbook/Volume_1"
REF = "jp_songbook/Volume_1"

WRITERS = {"B. Kleiman": "Brad Kleiman", "J. Williams": "Jim Williams", "Jim Williams": "Jim Williams",
           "J. Braverman": "Joe Braverman", "G. Hillman": "Glenn Hillman", "D.L. Roth": "David Lee Roth",
           "Ricky": "Ricky", "D. Young": "Dennis Young", "J. Garrett": "Joaner Garrett", "Jackie Town": "Jackie Town",
           "E. Villegas": "E. Villegas"}
PERFORMERS = {"BK": "Brad Kleiman", "SLIM": "Jim Williams", "SAXY": "Joe Braverman", "JACKIE PUPPET": "Jackie Puppet",
              "JACKIE TOWN": "Jackie Town", "TERRY V": "Terry V"}


def main():
    tracks = json.load(open(os.path.join(ROOT, REL, TRACKS)))
    tracks.sort(key=lambda t: re.sub(r"^(the|a) ", "", t["title"].lower()))
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn, conn.cursor() as cur:
        def scalar(sql, *args):
            cur.execute(sql, args)
            row = cur.fetchone()
            return row[0] if row else None

        rel = scalar("SELECT id FROM release WHERE source_ref = %s", REF)
        start = scalar("SELECT coalesce(max(position), 0) FROM release_track WHERE release_id = %s", rel) if rel else 0
        if rel and scalar("SELECT count(*) FROM take WHERE audio_path = %s", os.path.join(REL, "audio", tracks[-1]["file"])):
            sys.exit(f"{TRACKS} looks already loaded")
        cur.execute("SELECT id, lower(name) FROM person")
        people = {n: i for i, n in cur.fetchall()}

        def person(name):
            pid = people.get(name.lower())
            if not pid:
                pid = scalar("INSERT INTO person (name, kind) VALUES (%s, 'human') RETURNING id", name)
                people[name.lower()] = pid
                print(f"    new person {name}")
            return pid

        coll = scalar("SELECT id FROM collection WHERE slug = 'jp_songbook'") or scalar(
            "INSERT INTO collection (slug, name, kind, notes) VALUES ('jp_songbook', 'JP Songbook', 'songbook', %s) RETURNING id",
            "Brad's alphabetical compilation of JP songs, sent as one zip per letter (Aug 8, 2024).")
        rel = rel or scalar("""INSERT INTO release (collection_id, number, name, released_on, source_ref, notes)
                        VALUES (%s, 1, 'JP Songbook Vol. 1', '2024-08-08', %s, %s) RETURNING id""",
                     coll, REF, "Partial: only letters E, I, K, N, Q, U, V, Y, Z were email attachments; "
                                "the other letters were Google Drive links that no longer exist.")
        counts = {}
        for pos, t in enumerate(tracks, start + 1):
            path = os.path.join(REL, "audio", t["file"])
            md5 = hashlib.md5(open(os.path.join(ROOT, path), "rb").read()).hexdigest()
            if t.get("same_take"):
                take, what = t["same_take"], "existing take"
            else:
                sid = scalar("""SELECT song_id FROM (SELECT id song_id, title FROM song UNION ALL
                                SELECT song_id, title FROM song_alt_title) x WHERE title = %s LIMIT 1""", t["match"]) if t["match"] else None
                if sid:
                    vid, what = scalar("SELECT id FROM version WHERE song_id = %s ORDER BY id LIMIT 1", sid), "new take"
                    if not vid:
                        vid = scalar("INSERT INTO version (song_id) VALUES (%s) RETURNING id", sid)
                else:
                    sid = scalar("INSERT INTO song (title, source_ref) VALUES (%s, %s) RETURNING id",
                                 t["title"], f"{REF}#{pos}")
                    vid = scalar("""INSERT INTO version (song_id, credits_as_written, notes) VALUES (%s, %s, %s) RETURNING id""",
                                 sid, t["cred"].strip(), f"First seen: {REF}")
                    for i, n in enumerate(re.split(r"[,;]\s*", t["cred"].strip())):
                        cur.execute("""INSERT INTO version_credit (version_id, person_id, role, credit_as_written, position)
                                       VALUES (%s, %s, 'author', %s, %s)""", (vid, person(WRITERS.get(n, n)), t["cred"].strip(), i))
                    what = "new song + take"
                day = re.match(r"\d{4}-\d{2}-\d{2}", t["date"])
                take = scalar("""INSERT INTO take (version_id, recorded_on, audio_path, audio_md5, duration_seconds, notes, source_ref)
                                 VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id""",
                              vid, day[0] if day else None, path, md5, round(t["dur"], 2),
                              f"Recorded: {t['date']}", f"{REF}#{pos}")
                for i, code in enumerate(re.split(r"\s*&\s*", t["who"])):
                    cur.execute("""INSERT INTO take_credit (take_id, person_id, role, credit_as_written, position)
                                   VALUES (%s, %s, 'performer', %s, %s)""", (take, person(PERFORMERS.get(code, code)), t["who"], i))
            cur.execute("""INSERT INTO release_track (release_id, take_id, position, title_as_listed)
                           VALUES (%s, %s, %s, %s)""", (rel, take, pos, t["title"]))
            if t.get("alt_title") and t["title"] != t["match"]:
                cur.execute("""INSERT INTO song_alt_title (song_id, title) SELECT v.song_id, %s FROM take tk
                               JOIN version v ON v.id = tk.version_id WHERE tk.id = %s
                               AND NOT EXISTS (SELECT 1 FROM song_alt_title WHERE title = %s)""", (t["title"], take, t["title"]))
            counts[what] = counts.get(what, 0) + 1
            print(f"  {pos:>2} {t['title']}: {what}")
        # keep the release in alphabetical order (ignoring a leading The/A)
        cur.execute("""UPDATE release_track rt SET position = -o.n FROM (SELECT id, row_number() OVER (ORDER BY
                       regexp_replace(lower(title_as_listed), '^(the|a|an) ', ''), id) n FROM release_track
                       WHERE release_id = %s) o WHERE rt.id = o.id""", (rel,))
        cur.execute("UPDATE release_track SET position = -position WHERE release_id = %s", (rel,))
        cur.execute("""UPDATE release SET notes = 'Brad''s alphabetical compilation, A-Z (no X). E I K N Q U V Y Z came as email
                       attachments; the rest from Jim''s local copy of the Drive zips.' WHERE id = %s""", (rel,)) if start else None
        print(counts)
        if DRY:
            conn.rollback()
            print("(dry run, nothing written)")


if __name__ == "__main__":
    main()
