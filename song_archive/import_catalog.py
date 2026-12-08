"""Import the JackiePuppet song catalog into the song archive.

Usage (from song_archive/):
  docker compose run --rm -v "$PWD:/load:ro" \
    -v "$HOME/DISORGANIZED PROJECTS/network/radio/channels/jackie-puppet/programs/JackiePuppet:/jp:ro" \
    -e DATABASE_URL=postgresql://archive:archive@db:5432/song_archive \
    ui python /load/import_catalog.py /jp

Reads data-files/songs.json (246), data-files/new-songs-raw.json (110), songtitles.txt, and the
characters / locations / settings / themes / people / dates files. One transaction; refuses to run twice.

Songs are matched to existing archive songs by normalized title (also alternate titles). Matched songs get
the catalog's details and any catalog credits for people not already credited. Unmatched songs are created
with one version (holding the credits) and no takes. Titles only in songtitles.txt become bare songs.
"""
import html
import json
import os
import re
import sys

import psycopg

JP = sys.argv[1]
D = os.path.join(JP, "data-files")


def load(name):
    with open(os.path.join(D, name)) as f:
        return json.load(f)


def norm(s):
    s = html.unescape(s or "").lower().replace("’", "'")
    s = re.sub(r"in'(?=\s|$)", "ing", s)          # Drinkin' -> drinking
    return re.sub(r"[^a-z0-9]+", " ", s.replace("'", "")).strip()


def known(title, keys):
    """True if title matches a known title exactly or as a shortened form ("Cool Front" ~ "Cool Front (And A Side...)")"""
    t = norm(title)
    return t in keys or any(k.startswith(t + " ") or k.replace(" ", "") == t.replace(" ", "") for k in keys)


def slugify(s):
    return re.sub(r"[^a-z0-9]+", "-", (s or "").lower()).strip("-")


# Catalog people -> archive names. Initials Jim did not explain are kept as written.
PEOPLE = {
    "B. Kleiman": "Brad Kleiman", "J. Williams": "Jim Williams", "J. Braverman": "Joe Braverman",
    "J. Braverrman": "Joe Braverman", "G. Hillman": "Glenn Hillman", "S. McBride": "Scott McBride",
    "S. Morgan": "Sarah Morgan", "N. Magnani": "Nicole Magnani", "O’Brien family": "The O’Brien Family",
    "R. Mund": "Ronnie Mund", "d-bowie": "David Bowie", "D. Rane": "Dean Rane",
    "L. Reed": "Lou Reed", "D. Bowie": "David Bowie", "D. Johansen": "David Johansen", "R. Quivers": "Robin Quivers",
}
# Who people are, from Jim (2026-12-08)
PERSON_NOTES = {
    "Glenn Hillman": "Writer of some songs; drummer on many takes",
    "Scott McBride": "a.k.a. Clown Kong; performer, writer of some songs",
    "Ricky": "Friend; erstwhile drummer in the band",
    "Ronnie Mund": "Cast member of The Howard Stern Show",
    "E. Villegas": "Musician from Vegas; wrote riffs, one of which became Tripwire",
    "Dean Rane": "Rock n roller from NY",
    "Jim Williams": "a.k.a. Slim, Acorn Slim, Southside Slim, JW",
    "Jackie Puppet": "Core members Jim, Brad and Joe; often joined by others, so the lineup is loose",
}
GROUP_MEMBERS = {
    "Jackie Puppet": [("Jim Williams", None), ("Brad Kleiman", None), ("Joe Braverman", None)],
    "Stupid Town": [("Nicole Magnani", "keys"), ("Sarah Morgan", "vocals"), ("Robyn O'Brien", "vocals"),
                    ("Jim Williams", "guitar"), ("Amy Gerst", "bass"), ("Cesar Baez", "drums")],
}
# catalog songs Jim does not want in the archive
EXCLUDE = {"the-little-house-that-shouldn-t"}  # a ChatGPT song (Jim, 2026-12-08)
# songs.json entries whose credit list is broken; fixed from songs-old.json
CREDIT_FIX = {"interloper": [("Brad Kleiman", "lyrics"), ("Jim Williams", "music")]}
KINDS = {"Jackie Puppet": "group", "Jackie Town": "group", "Stupid Town": "group", "CoPilot": "ai"}
ROLE_FIX = {"": "author", "lyrics & music": "author", "music & lyrics": "author",
            'a.k.a. "Anita Newbarr" (lyrics': "lyrics"}


def main():
    people_json = load("people.json")
    chars_json = load("characters.json")
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn, conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM song WHERE slug IS NOT NULL OR source_ref LIKE 'jackiepuppet:%%'")
        if cur.fetchone()[0]:
            sys.exit("catalog already imported; refusing to run twice")

        def scalar(sql, *args):
            cur.execute(sql, args)
            row = cur.fetchone()
            return row[0] if row else None

        # ---- people / characters -------------------------------------------------------------
        person_by_norm = {}
        cur.execute("SELECT id, name FROM person")
        for pid, name in cur.fetchall():
            person_by_norm[norm(name)] = pid

        def person(name, kind="human", slug=None):
            name = PEOPLE.get(name, name).strip()
            key = norm(name)
            if key not in person_by_norm:
                person_by_norm[key] = scalar(
                    "INSERT INTO person (name, kind, slug) VALUES (%s, %s, %s) RETURNING id",
                    name, KINDS.get(name, kind), slug)
            elif slug:
                cur.execute("UPDATE person SET slug = %s WHERE id = %s AND slug IS NULL", (slug, person_by_norm[key]))
            return person_by_norm[key]

        char_by_slug = {}
        for c in chars_json:
            char_by_slug[c["slug"]] = person(c["name"], "character", c["slug"])
            if c["notes"]:
                cur.execute("UPDATE person SET notes = %s WHERE id = %s AND notes IS NULL", (c["notes"], char_by_slug[c["slug"]]))

        def character(ref):
            return char_by_slug.get(ref) or person(ref, "character")

        def people_from_slug(slug):
            # combined entries like "B. Kleiman/ J. Williams" become one credit per person
            name = people_json[slug]["name"] if slug in people_json else slug
            return [person(n.strip()) for n in name.split("/") if n.strip()]

        def people_from_text(text):
            """new-songs-raw credit strings: 'B. Kleiman; title: Carlos Segarra', 'J. Braverman/ B. Kleiman'"""
            out = []
            for clause in text.split(";"):
                role = "author"
                m = re.match(r"\s*(title|lyrics|music)\s*:\s*(.*)", clause)
                if m:
                    role, clause = m[1], m[2]
                out += [(person(n.strip()), role) for n in clause.split("/") if n.strip()]
            return out

        # ---- trees and settings --------------------------------------------------------------
        def load_tree(table, items):
            ids = {}
            for it in items:
                ids[it["slug"]] = scalar(f"INSERT INTO {table} (slug, name) VALUES (%s, %s) RETURNING id", it["slug"], it["name"])
                if table == "theme" and it.get("description"):
                    cur.execute("UPDATE theme SET description = %s WHERE id = %s", (it["description"], ids[it["slug"]]))
            for it in items:
                if it.get("parent") and it["parent"] in ids:
                    cur.execute(f"UPDATE {table} SET parent_id = %s WHERE id = %s", (ids[it["parent"]], ids[it["slug"]]))
            return ids

        loc_ids = load_tree("location", load("locations.json"))
        theme_ids = load_tree("theme", load("themes.json"))
        setting_ids = {}
        for st in load("settings.json"):
            setting_ids[st["slug"]] = scalar("INSERT INTO setting (slug, name, description) VALUES (%s, %s, %s) RETURNING id",
                                             st["slug"], st["name"], st["description"] or None)

        def get_or_make(table, ids, name, parent=None):
            slug = slugify(name)
            if slug not in ids:
                ids[slug] = scalar(f"INSERT INTO {table} (slug, name{', parent_id' if table != 'setting' else ''}) "
                                   f"VALUES (%s, %s{', %s' if table != 'setting' else ''}) RETURNING id",
                                   *([slug, name, parent] if table != "setting" else [slug, name]))
            return ids[slug]

        def themes_for(ref):
            """'animals (British badgers, cicadas)' -> theme animals with child themes; returns ids to link"""
            m = re.match(r"^(.*?)\s*\((.*)\)\s*$", ref)
            if not m:
                return [theme_ids.get(ref) or get_or_make("theme", theme_ids, ref)]
            parent = theme_ids.get(slugify(m[1])) or get_or_make("theme", theme_ids, m[1])
            return [get_or_make("theme", theme_ids, child.strip(), parent) for child in m[2].split(",") if child.strip()]

        # ---- song matching -------------------------------------------------------------------
        song_by_norm = {}
        cur.execute("SELECT id, title, notes FROM song")
        for sid, title, notes in cur.fetchall():
            song_by_norm.setdefault(norm(title), sid)
            if notes and notes.startswith("Also listed as: "):
                for t in notes[len("Also listed as: "):].split("; "):
                    song_by_norm.setdefault(norm(t), sid)
        stats = {"matched": 0, "created": 0, "title_only": 0}

        def free_slug(slug):
            base, n = slug, 1
            while scalar("SELECT 1 FROM song WHERE slug = %s", slug):
                n += 1
                slug = f"{base}-{n}"
            return slug

        def upsert_song(title, slug, alt_titles, notes):
            sid = next((song_by_norm[norm(t)] for t in [title, *alt_titles] if norm(t) in song_by_norm), None)
            if sid:
                stats["matched"] += 1
                if not scalar("SELECT slug FROM song WHERE id = %s", sid):
                    cur.execute("UPDATE song SET slug = %s WHERE id = %s", (free_slug(slug), sid))
                if notes:
                    cur.execute("UPDATE song SET notes = concat_ws(E'\\n', notes, %s::text) WHERE id = %s", (notes, sid))
                if norm(title) != norm(scalar("SELECT title FROM song WHERE id = %s", sid)):
                    alt_titles = [title, *alt_titles]
            else:
                stats["created"] += 1
                sid = scalar("INSERT INTO song (title, slug, notes, source_ref) VALUES (%s, %s, %s, %s) RETURNING id",
                             title, free_slug(slug), notes, f"jackiepuppet:{free_slug(slug)}")
                cur.execute("INSERT INTO version (song_id, notes) VALUES (%s, 'From the JackiePuppet catalog')", (sid,))
            song_by_norm[norm(title)] = sid
            for a in alt_titles:
                if a and norm(a) != norm(title):
                    cur.execute("INSERT INTO song_alt_title VALUES (%s, %s) ON CONFLICT DO NOTHING", (sid, a))
            return sid

        def credit(sid, pid, role, raw):
            # every version of the song; skip people already credited on that version
            cur.execute("""INSERT INTO version_credit (version_id, person_id, role, credit_as_written)
                           SELECT v.id, %s, %s, %s FROM version v WHERE v.song_id = %s
                              AND NOT EXISTS (SELECT 1 FROM version_credit vc WHERE vc.version_id = v.id AND vc.person_id = %s)
                           ON CONFLICT DO NOTHING""", (pid, role, f"catalog: {raw}", sid, pid))

        def link(sql, sid, ids):
            for i in ids:
                if i:
                    cur.execute(sql + " ON CONFLICT DO NOTHING", (sid, i))

        def flat(xs):  # one entry nests a list inside its characters list
            return [y for x in xs for y in (x if isinstance(x, list) else [x])]

        def details(sid, s, slugs):
            s = {k: flat(v) if isinstance(v, list) else v for k, v in s.items()}
            link("INSERT INTO song_character VALUES (%s, %s)", sid, [character(c) for c in s.get("characters", [])])
            locs = [loc_ids.get(l) or get_or_make("location", loc_ids, l) for l in s.get("locations", [])]
            link("INSERT INTO song_location VALUES (%s, %s)", sid, locs)
            sets = s.get("settings", []) + ([s["setting"]] if s.get("setting") else [])
            link("INSERT INTO song_setting VALUES (%s, %s)", sid,
                 [setting_ids.get(x) or get_or_make("setting", setting_ids, x) for x in sets])
            link("INSERT INTO song_theme VALUES (%s, %s)", sid, [i for t in s.get("themes", []) for i in themes_for(t)])

        # main catalog: data-files/songs.json (slug references)
        for s in load("songs.json"):
            if s["slug"] in EXCLUDE:
                continue
            alts = s.get("alternate_titles", []) + ([s["alternate_title"]] if s.get("alternate_title") else [])
            sid = upsert_song(s["title"], s["slug"], alts, s.get("notes"))
            for name, role in CREDIT_FIX.get(s["slug"], []):
                credit(sid, person(name), role, "fixed from songs-old.json")
            for c in ([] if s["slug"] in CREDIT_FIX else s["credits"]):
                role = ROLE_FIX.get(c["role"], c["role"])
                for slug in c["credits"]:
                    for pid in people_from_slug(slug):
                        credit(sid, pid, role, f"{c['role'] or 'credit'}: {slug}")
            if s.get("credit"):
                for pid, role in people_from_text(s["credit"]):
                    credit(sid, pid, role, s["credit"])
            details(sid, s, True)

        def unescape(x):
            return html.unescape(x) if isinstance(x, str) else [unescape(y) for y in x] if isinstance(x, list) else \
                {k: unescape(v) for k, v in x.items()} if isinstance(x, dict) else x

        # newer songs: new-songs-raw.json (names, not slugs). One entry lost its title: its key is "Orangina Graham".
        raw = [unescape(s) for s in load("new-songs-raw.json")]
        for s in raw:
            if "Orangina Graham" in s:
                s["title"] = "Orangina Graham"
        # new-songs.txt is a near-copy with a few songs the JSON lacks (e.g. Bar-Room Brawl, Opening Day)
        raw_keys = {norm(s["title"]) for s in raw}
        with open(os.path.join(D, "new-songs.txt")) as f:
            entry = None
            for line in f:
                line = html.unescape(line.strip())
                m = re.match(r"Song:\s*“?(.*?)”?\s*\((.*)\)\s*$", line)
                if m:
                    entry = {"title": m[1], "credits": [{"role": "", "credits": m[2]}]}
                    if not known(m[1], raw_keys):
                        raw.append(entry)
                elif entry and ":" in line:
                    key, val = line.split(":", 1)
                    entry[key.strip().lower()] = [v.strip() for v in re.split(r",\s*(?![^()]*\))", val) if v.strip()]
        for s in raw:
            title = s["title"]
            sid = upsert_song(title, slugify(title), [], None)
            for c in s["credits"]:
                role = ROLE_FIX.get(c["role"], c["role"])
                for pid, r in people_from_text(c["credits"]):
                    credit(sid, pid, role if r == "author" else r, c["credits"])
            details(sid, s, False)

        # bare title list
        with open(os.path.join(JP, "songtitles.txt")) as f:
            for title in (l.strip() for l in f):
                if title and not known(title, song_by_norm.keys()):
                    stats["title_only"] += 1
                    song_by_norm[norm(title)] = scalar(
                        "INSERT INTO song (title, slug, source_ref) VALUES (%s, %s, %s) RETURNING id",
                        title, free_slug(slugify(title)), f"jackiepuppet-title:{free_slug(slugify(title))}")

        # dates.json: written dates, only where the version has none
        for d in load("dates.json").values():
            for slug in d["songs"]:
                cur.execute("""UPDATE version SET date_written = %s
                                WHERE date_written IS NULL AND song_id = (SELECT id FROM song WHERE slug = %s)""",
                            (d["name"], slug))

        # real people who also appear as characters in songs
        cur.execute("UPDATE person SET kind = 'human' WHERE name = ANY(%s)",
                    (["Lou Reed", "David Bowie", "David Johansen", "Robin Quivers", "Dean Rane"],))
        for group, members in GROUP_MEMBERS.items():
            for m, role in members:
                person(m)
                cur.execute("""INSERT INTO group_member SELECT g.id, p.id, %s FROM person g, person p
                               WHERE g.name = %s AND p.name = %s ON CONFLICT DO NOTHING""", (role, group, m))
        for name, note in PERSON_NOTES.items():
            cur.execute("UPDATE person SET notes = %s WHERE name = %s", (note, name))
        print(stats)
        for t in ("song", "version", "person", "version_credit", "song_alt_title", "song_character",
                  "location", "song_location", "setting", "song_setting", "theme", "song_theme"):
            print(f"{t:16} {scalar(f'SELECT count(*) FROM {t}')}")


if __name__ == "__main__":
    main()
