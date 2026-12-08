"""Add releases that are archived on disk but not yet in the database.

Usage (from song_archive/):
  docker compose run --rm -v "$PWD:/load:ro" -v "$PWD/..:/archive:ro" \
    -e DATABASE_URL=postgresql://archive:archive@db:5432/song_archive \
    ui python /load/load_new_releases.py /archive [--dry-run]

Same matching rules as the draft translation (drafts/song-translation/translate.py):
  song    = same normalized title (alternate titles count too)
  version = lyrics with >= 85% word-level similarity to an existing version of that song, else a new version
  take    = same audio file content (md5), else a new take
New versions get their credit lines parsed into people with link_credits.parse_line.
Skips releases whose source_ref (e.g. sonic_twist/Issue_79) is already loaded. One transaction.
"""
import difflib
import glob
import hashlib
import json
import os
import re
import sys

import psycopg
from psycopg.types.json import Jsonb

sys.path.insert(0, os.path.dirname(__file__))
from link_credits import parse_line  # noqa: E402

ROOT = sys.argv[1]
DRY = "--dry-run" in sys.argv
SRC = os.path.join(ROOT, "archives")


def norm(s):
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def lnorm(s):
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9\s]", "", (s or "").lower())).strip()


def main():
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn, conn.cursor() as cur:
        def scalar(sql, *args):
            cur.execute(sql, args)
            row = cur.fetchone()
            return row[0] if row else None

        cur.execute("SELECT source_ref FROM release WHERE source_ref IS NOT NULL")
        loaded = {r[0] for r in cur.fetchall()}
        cur.execute("SELECT id, title FROM song UNION ALL SELECT song_id, title FROM song_alt_title")
        songs = {}
        for sid, title in cur.fetchall():
            songs.setdefault(norm(title), sid)
        cur.execute("SELECT id, lower(name) FROM person")
        people = {name: pid for pid, name in cur.fetchall()}

        todo = []
        for f in sorted(glob.glob(SRC + "/*/*/metadata.json")):
            d = os.path.dirname(f)
            ref = os.path.relpath(d, SRC)
            if ref not in loaded:
                todo.append((ref, d, json.load(open(f)), json.load(open(os.path.join(d, "raw.json")))))
        todo.sort(key=lambda x: x[3].get("date") or "")

        for ref, d, meta, raw in todo:
            coll_slug, _ = ref.split("/")
            coll_id = scalar("SELECT id FROM collection WHERE slug = %s", coll_slug)
            if not coll_id:
                print(f"skip {ref}: unknown collection"); continue
            num = meta.get("release_number", meta.get("issue_number"))
            rel_id = scalar("""INSERT INTO release (collection_id, number, released_on, image_path, source_ref)
                               VALUES (%s, %s, %s::timestamptz::date, %s, %s) RETURNING id""",
                            coll_id, num, raw.get("date"), meta.get("release_image") or meta.get("issue_image"), ref)
            print(f"\n{ref}  ({raw.get('date', '')[:10]})")
            for t in meta["tracks"]:
                path = next(p for p in (os.path.join(d, "audio", t["audio_file"]), os.path.join(d, t["audio_file"]))
                            if os.path.isfile(p))
                md5 = hashlib.md5(open(path, "rb").read()).hexdigest()
                lyrics = t.get("lyrics") or None
                what = []
                take_id = scalar("SELECT id FROM take WHERE audio_md5 = %s", md5)
                if take_id:
                    what.append("existing take")
                else:
                    sid = songs.get(norm(t["title"]))
                    if not sid:
                        sid = scalar("INSERT INTO song (title, source_ref) VALUES (%s, %s) RETURNING id",
                                     t["title"], f"{ref}#{t['track_num']}")
                        songs[norm(t["title"])] = sid
                        what.append("new song")
                    else:
                        what.append("existing song")
                    cur.execute("SELECT id, lyrics FROM version WHERE song_id = %s ORDER BY id", (sid,))
                    vid = None
                    L = lnorm(lyrics)
                    for cand_id, cand_lyrics in cur.fetchall():
                        C = lnorm(cand_lyrics)
                        if not L or not C or difflib.SequenceMatcher(None, L.split(), C.split(), autojunk=False).ratio() >= 0.85:
                            vid = cand_id
                            if L and not C:
                                cur.execute("UPDATE version SET lyrics = %s WHERE id = %s", (lyrics, vid))
                            break
                    if vid:
                        what.append("existing version")
                    else:
                        n = scalar("SELECT count(*) FROM version WHERE song_id = %s", sid)
                        vid = scalar("""INSERT INTO version (song_id, label, lyrics, date_written, credits_as_written, notes)
                                        VALUES (%s, %s, %s, %s, %s, %s) RETURNING id""",
                                     sid, str(n + 1) if n else None, lyrics, t.get("date_written"),
                                     t.get("credits") or None, f"First seen: {ref}")
                        if n == 1:   # the song now has two versions: label the first one too
                            cur.execute("UPDATE version SET label = '1' WHERE song_id = %s AND label IS NULL AND id <> %s", (sid, vid))
                        what.append("new version")
                        for line in (t.get("credits") or "").split("\n"):
                            for name, role, target in parse_line(line)[0] if line else []:
                                pid = people.get(name.lower())
                                if not pid:
                                    pid = scalar("INSERT INTO person (name, kind) VALUES (%s, 'human') RETURNING id", name)
                                    people[name.lower()] = pid
                                    what.append(f"new person {name}")
                                if target == "version":
                                    cur.execute("""INSERT INTO version_credit (version_id, person_id, role, credit_as_written)
                                                   VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING""", (vid, pid, role, line))
                    take_id = scalar("""INSERT INTO take (version_id, audio_path, audio_md5, duration_seconds, source_ref)
                                        VALUES (%s, %s, %s, %s, %s) RETURNING id""",
                                     vid, os.path.relpath(path, ROOT), md5, t.get("duration"), f"{ref}#{t['track_num']}")
                    what.append("new take")
                extra = {k: t[k] for k in ("track_image", "sources", "reference_link", "reference_link_title", "reference_video") if t.get(k)}
                cur.execute("""INSERT INTO release_track (release_id, take_id, position, title_as_listed, notes, extra)
                               VALUES (%s, %s, %s, %s, %s, %s)""",
                            (rel_id, take_id, t["track_num"], t["title"], t.get("notes"), Jsonb(extra) if extra else None))
                print(f"  {t['track_num']:>2} {t['title']}: {', '.join(what)}")
        if DRY:
            conn.rollback()
            print("\n(dry run, nothing written)")


if __name__ == "__main__":
    main()
