"""Fill empty version lyrics from Brad's 'Loose Sends: Volume 1' lyrics book (email of 2026-06-14).

Reads strays/docs_msg/loose_sends_lyrics.json (parsed from the .docx). Only versions with no lyrics are filled.
Usage: ... ui python /load/fill_lyrics_loose_sends.py /archive [--dry-run]
"""
import json, os, re, sys, unicodedata
import psycopg

ROOT = sys.argv[1]; DRY = "--dry-run" in sys.argv


def key(t):
    t = unicodedata.normalize("NFKD", t).lower().replace("&", "and")
    t = re.sub(r"^(the|a|an)\s+", "", t)
    return re.sub(r"[^a-z0-9]", "", t)


ents = json.load(open(os.path.join(ROOT, "strays/docs_msg/loose_sends_lyrics.json")))
with psycopg.connect(os.environ["DATABASE_URL"]) as conn, conn.cursor() as cur:
    cur.execute("SELECT id, title FROM song UNION ALL SELECT song_id, title FROM song_alt_title")
    songs = {}
    for sid, t in cur.fetchall():
        for k in (key(t), key(re.sub(r"\(.*?\)", "", t))):
            songs.setdefault(k, sid)
    n = 0
    for e in ents:
        title = re.split(r"[”\"]", e["title"])[0].strip()
        sid = songs.get(key(title)) or songs.get(key(re.sub(r"\(.*?\)", "", title)))
        if not sid or len(e["lyrics"]) < 10:
            continue
        cur.execute("""UPDATE version SET lyrics = %s WHERE id = (SELECT id FROM version WHERE song_id = %s ORDER BY id LIMIT 1)
                       AND coalesce(lyrics, '') = '' RETURNING id""", (e["lyrics"], sid))
        if cur.fetchone():
            n += 1
            print(f"  lyrics: {title}")
    print(n, "filled")
    if DRY:
        conn.rollback(); print("(dry run)")
