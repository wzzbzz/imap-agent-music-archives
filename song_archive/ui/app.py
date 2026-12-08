"""Read-only browser for the song archive. Connects as a SELECT-only role."""
import os

import psycopg
from psycopg.rows import dict_row
from fastapi import FastAPI, HTTPException, Request
from fastapi.templating import Jinja2Templates

DB = os.environ["DATABASE_URL"]
app = FastAPI(title="Song archive")
templates = Jinja2Templates(directory=os.path.join(os.path.dirname(__file__), "templates"))


def q(sql, *args):
    with psycopg.connect(DB, row_factory=dict_row) as conn:
        conn.read_only = True
        return conn.execute(sql, args).fetchall()


def one(sql, *args):
    rows = q(sql, *args)
    if not rows:
        raise HTTPException(404)
    return rows[0]


def page(request, name, **ctx):
    return templates.TemplateResponse(request, name, ctx)


# Filters for the song list: query param -> (label table, SQL matching song ids). Trees include descendants.
FILTERS = {
    "theme": ("theme", """SELECT song_id FROM song_theme WHERE theme_id IN (
                 WITH RECURSIVE t AS (SELECT id FROM theme WHERE id = %s
                                      UNION SELECT c.id FROM theme c JOIN t ON c.parent_id = t.id) SELECT id FROM t)"""),
    "location": ("location", """SELECT song_id FROM song_location WHERE location_id IN (
                 WITH RECURSIVE t AS (SELECT id FROM location WHERE id = %s
                                      UNION SELECT c.id FROM location c JOIN t ON c.parent_id = t.id) SELECT id FROM t)"""),
    "setting": ("setting", "SELECT song_id FROM song_setting WHERE setting_id = %s"),
    "character": ("person", "SELECT song_id FROM song_character WHERE person_id = %s"),
}


@app.get("/")
def songs(request: Request, search: str = "", theme: int = 0, location: int = 0, setting: int = 0, character: int = 0):
    where, args, label = ["(%s = '' OR s.title ILIKE '%%' || %s || '%%' OR EXISTS (SELECT 1 FROM song_alt_title a WHERE a.song_id = s.id AND a.title ILIKE '%%' || %s || '%%'))"], [search, search, search], None
    for key, value in (("theme", theme), ("location", location), ("setting", setting), ("character", character)):
        if value:
            table, sql = FILTERS[key]
            where.append(f"s.id IN ({sql})")
            args.append(value)
            label = f"{key}: " + one(f"SELECT name FROM {table} WHERE id = %s", value)["name"]
    rows = q(f"""
        SELECT s.id, s.title,
               (SELECT count(*) FROM version v WHERE v.song_id = s.id) AS versions,
               (SELECT count(*) FROM take t JOIN version v ON v.id = t.version_id WHERE v.song_id = s.id) AS takes,
               (SELECT string_agg(DISTINCT p.name, ', ') FROM version v
                  JOIN version_credit vc ON vc.version_id = v.id JOIN person p ON p.id = vc.person_id
                 WHERE v.song_id = s.id) AS authors
          FROM song s
         WHERE {" AND ".join(where)}
         ORDER BY lower(s.title)""", *args)
    return page(request, "songs.html", songs=rows, search=search, label=label)


@app.get("/songs/{song_id}")
def song(request: Request, song_id: int):
    s = one("SELECT * FROM song WHERE id = %s", song_id)
    versions = q("SELECT * FROM version WHERE song_id = %s ORDER BY id", song_id)
    for v in versions:
        v["credits"] = q("""SELECT vc.role, vc.credit_as_written, p.id AS person_id, p.name, p.kind
                              FROM version_credit vc JOIN person p ON p.id = vc.person_id
                             WHERE vc.version_id = %s ORDER BY vc.position NULLS LAST, p.name""", v["id"])
        v["takes"] = q("SELECT * FROM take WHERE version_id = %s ORDER BY recorded_on NULLS LAST, id", v["id"])
        for t in v["takes"]:
            t["credits"] = q("""SELECT tc.role, p.id AS person_id, p.name, p.kind
                                  FROM take_credit tc JOIN person p ON p.id = tc.person_id
                                 WHERE tc.take_id = %s ORDER BY tc.position NULLS LAST, p.name""", t["id"])
            t["releases"] = q("""SELECT r.id, c.name AS collection, r.number, r.name, rt.position
                                   FROM release_track rt JOIN release r ON r.id = rt.release_id
                                   JOIN collection c ON c.id = r.collection_id
                                  WHERE rt.take_id = %s ORDER BY r.released_on NULLS LAST""", t["id"])
    details = {
        "alt_titles": q("SELECT title FROM song_alt_title WHERE song_id = %s ORDER BY title", song_id),
        "characters": q("""SELECT p.id, p.name FROM song_character sc JOIN person p ON p.id = sc.person_id
                            WHERE sc.song_id = %s ORDER BY p.name""", song_id),
        "locations": q("""SELECT l.id, l.name, pl.name AS parent FROM song_location sl JOIN location l ON l.id = sl.location_id
                           LEFT JOIN location pl ON pl.id = l.parent_id WHERE sl.song_id = %s ORDER BY l.name""", song_id),
        "settings": q("""SELECT st.id, st.name FROM song_setting ss JOIN setting st ON st.id = ss.setting_id
                          WHERE ss.song_id = %s ORDER BY st.name""", song_id),
        "themes": q("""SELECT t.id, t.name, pt.name AS parent FROM song_theme st JOIN theme t ON t.id = st.theme_id
                        LEFT JOIN theme pt ON pt.id = t.parent_id WHERE st.song_id = %s ORDER BY t.name""", song_id),
    }
    return page(request, "song.html", song=s, versions=versions, **details)


@app.get("/people")
def people(request: Request):
    rows = q("""SELECT p.*,
                       (SELECT count(*) FROM version_credit vc WHERE vc.person_id = p.id) AS version_credits,
                       (SELECT count(*) FROM take_credit tc WHERE tc.person_id = p.id) AS take_credits
                  FROM person p ORDER BY lower(p.name)""")
    return page(request, "people.html", people=rows)


@app.get("/people/{person_id}")
def person(request: Request, person_id: int):
    p = one("SELECT * FROM person WHERE id = %s", person_id)
    written = q("""SELECT s.id AS song_id, s.title, v.label, vc.role FROM version_credit vc
                     JOIN version v ON v.id = vc.version_id JOIN song s ON s.id = v.song_id
                    WHERE vc.person_id = %s ORDER BY lower(s.title)""", person_id)
    played = q("""SELECT s.id AS song_id, s.title, t.id AS take_id, t.kind, tc.role FROM take_credit tc
                    JOIN take t ON t.id = tc.take_id JOIN version v ON v.id = t.version_id
                    JOIN song s ON s.id = v.song_id
                   WHERE tc.person_id = %s ORDER BY lower(s.title)""", person_id)
    members = q("""SELECT p.id, p.name, g.role FROM group_member g JOIN person p ON p.id = g.member_id
                    WHERE g.group_id = %s ORDER BY p.name""", person_id)
    groups = q("""SELECT p.id, p.name, g.role FROM group_member g JOIN person p ON p.id = g.group_id
                   WHERE g.member_id = %s ORDER BY p.name""", person_id)
    appears = q("""SELECT s.id, s.title FROM song_character sc JOIN song s ON s.id = sc.song_id
                    WHERE sc.person_id = %s ORDER BY lower(s.title)""", person_id)
    return page(request, "person.html", person=p, written=written, played=played, members=members, groups=groups,
                appears=appears)


def tree(table, link_table, fk):
    rows = q(f"""SELECT x.id, x.name, x.parent_id, (SELECT count(*) FROM {link_table} l WHERE l.{fk} = x.id) AS songs
                   FROM {table} x ORDER BY lower(x.name)""")
    kids = {}
    for r in rows:
        kids.setdefault(r["parent_id"], []).append(r)
    for r in rows:
        r["children"] = kids.get(r["id"], [])
    return kids.get(None, [])


@app.get("/details")
def details(request: Request):
    settings = q("""SELECT x.id, x.name, (SELECT count(*) FROM song_setting l WHERE l.setting_id = x.id) AS songs
                      FROM setting x ORDER BY lower(x.name)""")
    characters = q("""SELECT p.id, p.name, count(sc.song_id) AS songs FROM person p
                        JOIN song_character sc ON sc.person_id = p.id GROUP BY p.id ORDER BY lower(p.name)""")
    return page(request, "details.html", themes=tree("theme", "song_theme", "theme_id"),
                locations=tree("location", "song_location", "location_id"), settings=settings, characters=characters)


@app.get("/releases")
def releases(request: Request):
    rows = q("""SELECT r.*, c.name AS collection,
                       (SELECT count(*) FROM release_track rt WHERE rt.release_id = r.id) AS tracks
                  FROM release r JOIN collection c ON c.id = r.collection_id
                 ORDER BY c.name, r.number NULLS LAST, r.released_on""")
    return page(request, "releases.html", releases=rows)


@app.get("/releases/{release_id}")
def release(request: Request, release_id: int):
    r = one("""SELECT r.*, c.name AS collection FROM release r
                 JOIN collection c ON c.id = r.collection_id WHERE r.id = %s""", release_id)
    tracks = q("""SELECT rt.position, rt.title_as_listed, s.id AS song_id, s.title, t.kind
                    FROM release_track rt JOIN take t ON t.id = rt.take_id
                    JOIN version v ON v.id = t.version_id JOIN song s ON s.id = v.song_id
                   WHERE rt.release_id = %s ORDER BY rt.position""", release_id)
    return page(request, "release.html", release=r, tracks=tracks)
