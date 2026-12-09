"""Add the tags from Brad's 'Song Additions 3-26-23' doc (email of 2023-03-26) that the catalog import didn't have.

Reads strays/titles_msg/additions.json: [song title, kind, name, parent theme or null]. Existing people, places,
settings and themes are reused by name; new ones are created. Links only, nothing removed.
Usage: ... ui python /load/add_song_additions_tags.py /archive [--dry-run]
"""
import html, json, os, re, sys
import psycopg

ROOT = sys.argv[1]; DRY = "--dry-run" in sys.argv
FIX = {"Me. Freeland": "Mr. Freeland"}  # typo in the doc
HUMANS = {"Sebastian Bach", "Gary Dell’Abate", "Artie Lange", "Beth Stern"}  # real people who appear as characters


def norm(s):
    s = html.unescape(s or "").lower().replace("’", "'").replace("‘", "'")
    s = re.sub(r"in'(?=\s|$)", "ing", s)
    return re.sub(r"[^a-z0-9]+", " ", s.replace("'", "")).strip()


def slugify(s):
    return re.sub(r"[^a-z0-9]+", "-", norm(s)).strip("-")


adds = json.load(open(os.path.join(ROOT, "strays/titles_msg/additions.json")))
with psycopg.connect(os.environ["DATABASE_URL"]) as conn, conn.cursor() as cur:
    def scalar(sql, *a):
        cur.execute(sql, a); r = cur.fetchone(); return r[0] if r else None

    def find(table, name):
        cur.execute(f"SELECT id, name FROM {table}")
        return next((i for i, n in cur.fetchall() if norm(n) == norm(name)), None)

    def get(table, name, parent=None):
        i = find(table, name)
        if i:
            return i, False
        if table == "person":
            return scalar("INSERT INTO person (name, kind) VALUES (%s, %s) RETURNING id", name,
                          "human" if name in HUMANS else "character"), True
        slug = slugify(name)
        while scalar(f"SELECT 1 FROM {table} WHERE slug = %s", slug):
            slug += "-2"
        if table == "setting":
            return scalar("INSERT INTO setting (slug, name) VALUES (%s, %s) RETURNING id", slug, name), True
        return scalar(f"INSERT INTO {table} (slug, name, parent_id) VALUES (%s, %s, %s) RETURNING id", slug, name, parent), True

    TABLE = {"characters": ("person", "song_character"), "locations": ("location", "song_location"),
             "settings": ("setting", "song_setting"), "themes": ("theme", "song_theme")}
    n = 0
    for title, kind, name, parent in adds:
        name = FIX.get(name, name)
        cur.execute("SELECT id, title FROM song UNION ALL SELECT song_id, title FROM song_alt_title")
        sid = next((i for i, t in cur.fetchall() if norm(t) == norm(title)), None)
        if not sid:
            sys.exit(f"no song {title}")
        table, link = TABLE[kind]
        pid = get("theme", parent)[0] if parent else None
        eid, new = get(table, name, pid)
        cur.execute(f"INSERT INTO {link} VALUES (%s, %s) ON CONFLICT DO NOTHING RETURNING 1", (sid, eid))
        if cur.fetchone():
            n += 1
            print(f"  {title}: {kind[:-1]} {name}{' (new)' if new else ''}")
    print(n, "links added")
    if DRY:
        conn.rollback(); print("(dry run)")
