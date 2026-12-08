"""Merge songs that are really the same song (spelling variants, catalog copies).

Usage (from song_archive/):
  docker compose run --rm -v "$PWD:/load:ro" -e DATABASE_URL=postgresql://archive:archive@db:5432/song_archive \
    ui python /load/merge_songs.py "Main Title" "Other Title" ["Other Title 2" ...]

The first title names the song to keep (and its title stays the main title); the others are merged into it
and become alternate titles. Versions with matching lyrics (>= 85% word similarity, or no lyrics on either
side) are combined: their takes and credits move over. Other versions move as they are.
Characters, locations, settings, themes and alternate titles move too. One transaction.
"""
import difflib
import os
import re
import sys

import psycopg


def lnorm(s):
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9\s]", "", (s or "").lower())).strip()


def merge(cur, keep_title, other_title):
    def one(sql, *args):
        cur.execute(sql, args)
        return cur.fetchone()

    keep = one("SELECT id, slug FROM song WHERE title = %s", keep_title)
    other = one("SELECT id, slug, notes FROM song WHERE title = %s", other_title)
    if not keep or not other:
        sys.exit(f"not found: {keep_title if not keep else other_title}")
    k, o = keep[0], other[0]
    cur.execute("SELECT id, lyrics FROM version WHERE song_id = %s ORDER BY id", (k,))
    keep_versions = cur.fetchall()
    cur.execute("SELECT id, lyrics FROM version WHERE song_id = %s ORDER BY id", (o,))
    for vid, lyrics in cur.fetchall():
        L = lnorm(lyrics)
        target = next((kv for kv, kl in keep_versions
                       if not L or not lnorm(kl) or
                       difflib.SequenceMatcher(None, L.split(), lnorm(kl).split(), autojunk=False).ratio() >= 0.85), None)
        if target:
            cur.execute("UPDATE take SET version_id = %s WHERE version_id = %s", (target, vid))
            cur.execute("""INSERT INTO version_credit (version_id, person_id, role, credit_as_written, position)
                           SELECT %s, person_id, role, credit_as_written, position FROM version_credit WHERE version_id = %s
                           ON CONFLICT DO NOTHING""", (target, vid))
            cur.execute("""UPDATE version t SET lyrics = coalesce(t.lyrics, o.lyrics),
                                  date_written = coalesce(t.date_written, o.date_written),
                                  credits_as_written = concat_ws(E'\\n', t.credits_as_written, o.credits_as_written)
                             FROM version o WHERE t.id = %s AND o.id = %s""", (target, vid))
            cur.execute("DELETE FROM version WHERE id = %s", (vid,))
        else:
            cur.execute("UPDATE version SET song_id = %s WHERE id = %s", (k, vid))
            keep_versions.append((vid, lyrics))
    for table, col in (("song_character", "person_id"), ("song_location", "location_id"),
                       ("song_setting", "setting_id"), ("song_theme", "theme_id"), ("song_alt_title", "title")):
        cur.execute(f"INSERT INTO {table} (song_id, {col}) SELECT %s, {col} FROM {table} WHERE song_id = %s ON CONFLICT DO NOTHING", (k, o))
    cur.execute("INSERT INTO song_alt_title VALUES (%s, %s) ON CONFLICT DO NOTHING", (k, other_title))
    cur.execute("DELETE FROM song WHERE id = %s", (o,))
    cur.execute("UPDATE song SET slug = coalesce(slug, %s), notes = concat_ws(E'\\n', notes, %s::text) WHERE id = %s",
                (other[1], other[2], k))
    # versions need labels once there is more than one
    cur.execute("SELECT id FROM version WHERE song_id = %s ORDER BY id", (k,))
    vids = [r[0] for r in cur.fetchall()]
    if len(vids) > 1:
        for i, vid in enumerate(vids, 1):
            cur.execute("UPDATE version SET label = coalesce(label, %s) WHERE id = %s", (str(i), vid))
    print(f"merged '{other_title}' into '{keep_title}'")


if __name__ == "__main__":
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn, conn.cursor() as cur:
        for other in sys.argv[2:]:
            merge(cur, sys.argv[1], other)
