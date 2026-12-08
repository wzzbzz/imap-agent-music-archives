"""Load the draft song-model translation JSON into the song archive database.

Usage (from song_archive/):
  docker compose run --rm -v "$PWD:/load:ro" -v "<dir with json>:/data:ro" \
    -e DATABASE_URL=postgresql://archive:archive@db:5432/song_archive \
    ui python /load/load_translation.py /data/song-model-translation.json

Runs in one transaction and refuses to load into a database that already has songs.
Credits are loaded verbatim into version.credits_as_written; no people are created.
"""
import json
import os
import sys

import psycopg
from psycopg.types.json import Jsonb

src = json.load(open(sys.argv[1]))

with psycopg.connect(os.environ["DATABASE_URL"]) as conn, conn.cursor() as cur:
    cur.execute("SELECT count(*) FROM song")
    if cur.fetchone()[0]:
        sys.exit("song table is not empty; refusing to load")

    def ins(sql, *args):
        cur.execute(sql + " RETURNING id", args)
        return cur.fetchone()[0]

    version_ids, take_ids = {}, {}
    for s in src["songs"]:
        notes = "Also listed as: " + "; ".join(s["title_variants"]) if s["title_variants"] else None
        song_id = ins("INSERT INTO song (title, notes, source_ref) VALUES (%s, %s, %s)", s["title"], notes, s["id"])
        # Credits in the draft are per song, so every version of the song gets the same raw lines.
        credits = "\n".join(c for c in s["credits_as_written"] if c) or None
        multi = len(s["versions"]) > 1
        for i, v in enumerate(s["versions"], 1):
            version_ids[v["id"]] = ins(
                """INSERT INTO version (song_id, label, lyrics, date_written, credits_as_written, notes, source_ref)
                   VALUES (%s, %s, %s, %s, %s, %s, %s)""",
                song_id, str(i) if multi else None, v["lyrics"], "; ".join(v["dates_written"]) or None,
                credits, f"First seen: {v['first_seen']}", v["id"])

    for t in src["takes"]:
        notes = "\n".join(t.get("conflicts", [])) or None
        take_ids[t["id"]] = ins(
            """INSERT INTO take (version_id, audio_path, audio_md5, duration_seconds, notes, source_ref)
               VALUES (%s, %s, %s, %s, %s, %s)""",
            version_ids[t["version_id"]], t["audio_files"][0], t["audio_md5"], t["duration"], notes, t["id"])

    for c in src["collections"]:
        coll_id = ins("INSERT INTO collection (slug, name, kind) VALUES (%s, %s, %s)",
                      c["id"], c["name"], c["source_collection_type"])
        for r in c["releases"]:
            rel_id = ins(
                """INSERT INTO release (collection_id, number, name, released_on, image_path, source_ref)
                   VALUES (%s, %s, %s, %s::timestamptz::date, %s, %s)""",
                coll_id, r["number"], r["name"], r["email_date"], r["image"], r["id"])
            for tr in r["tracks"]:
                extra = {k: v for k, v in tr.items()
                         if k not in ("position", "take_id", "title_as_listed", "notes") and v}
                cur.execute(
                    """INSERT INTO release_track (release_id, take_id, position, title_as_listed, notes, extra)
                       VALUES (%s, %s, %s, %s, %s, %s)""",
                    (rel_id, take_ids[tr["take_id"]], tr["position"], tr["title_as_listed"],
                     tr.get("notes"), Jsonb(extra) if extra else None))

    for table in ("song", "version", "take", "collection", "release", "release_track"):
        cur.execute(f"SELECT count(*) FROM {table}")
        print(f"{table:14} {cur.fetchone()[0]}")
