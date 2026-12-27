"""Read-only browser for the song archive. Connects as a SELECT-only role."""
import hashlib
import os
import secrets
from urllib.parse import parse_qs, quote

import psycopg
from psycopg.rows import dict_row
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

DB = os.environ["DATABASE_URL"]
ARCHIVE_ROOT = os.path.realpath(os.environ.get("ARCHIVE_ROOT", "/archive"))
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
    # The static exporter asks for pages with X-Static-Base: the public site's path (e.g. /radio/new).
    # Pages then link with that prefix, use the public nav, and read data files instead of the live API.
    base = request.headers.get("x-static-base")
    ctx.update(static=base is not None, base=base or "")
    ctx.setdefault("user", None if base is not None else current_user(request))
    return templates.TemplateResponse(request, name, ctx)



# ---- Accounts: invite-only sign-in by emailed link (db/12-accounts.sql) ------------------------------------
# No passwords and no sign-up page: ./accounts.sh invite sends the first link. Reads go through the SELECT-only
# role as everywhere else; only sign-in itself writes, through archive_app, which can change just the account tables.

import mailer

DB_WRITE = os.environ.get("DATABASE_WRITE_URL")
BASE_URL = os.environ.get("APP_BASE_URL", "http://localhost:8090").rstrip("/")
COOKIE = "sa_session"
LOGIN_TTL, SESSION_TTL = "30 minutes", "60 days"


def w(sql, *args):
    if not DB_WRITE:
        raise HTTPException(503, "Sign-in is not set up (DATABASE_WRITE_URL).")
    with psycopg.connect(DB_WRITE, row_factory=dict_row) as conn:
        cur = conn.execute(sql, args)
        return cur.fetchall() if cur.description else []


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def current_user(request):
    if not hasattr(request.state, "user"):
        token = request.cookies.get(COOKIE)
        rows = q("""SELECT u.id, u.email, coalesce(u.display_name, p.name, u.email) AS name, u.person_id, u.is_admin
                      FROM user_session s JOIN app_user u ON u.id = s.user_id LEFT JOIN person p ON p.id = u.person_id
                     WHERE s.token_hash = %s AND s.ended_at IS NULL AND s.expires_at > now() AND u.disabled_at IS NULL""",
                 digest(token)) if token else []
        request.state.user = rows[0] if rows else None
    return request.state.user


class SignInNeeded(Exception):
    pass


@app.exception_handler(SignInNeeded)
def _sign_in(request: Request, exc):
    return RedirectResponse("/login?next=" + quote(request.url.path + ("?" + request.url.query if request.url.query else "")), 303)


def require_user(request):
    user = current_user(request)
    if not user:
        raise SignInNeeded()
    return user


async def form(request):
    return {k: v[0] for k, v in parse_qs((await request.body()).decode()).items()}


def safe_next(url):
    return url if url and url.startswith("/") and not url.startswith("//") else "/recordings"


@app.get("/login")
def login_page(request: Request, next: str = "", sent: int = 0, bad: int = 0):
    return page(request, "login.html", next=safe_next(next), sent=sent, bad=bad)


@app.post("/login")
async def login_send(request: Request):
    f = await form(request)
    email, nxt = (f.get("email") or "").strip(), safe_next(f.get("next"))
    users = q("SELECT id FROM app_user WHERE lower(email) = lower(%s) AND disabled_at IS NULL", email) if "@" in email else []
    # Same answer whether or not the address has an invitation; at most one link a minute per person.
    if users and not q("SELECT 1 FROM login_token WHERE user_id = %s AND purpose = 'login' AND created_at > now() - interval '1 minute'",
                       users[0]["id"]):
        token = secrets.token_urlsafe(32)
        w(f"INSERT INTO login_token (token_hash, user_id, purpose, expires_at) VALUES (%s, %s, 'login', now() + interval '{LOGIN_TTL}')",
          digest(token), users[0]["id"])
        link = f"{BASE_URL}/auth?token={token}&next={quote(nxt)}"
        mailer.send(email, "Your sign-in link for the song archive",
                    f"Here is your link to sign in to the song archive:\n\n{link}\n\nIt works once, for the next 30 minutes. "
                    "If you didn't ask for it, you can ignore this email.")
    return RedirectResponse(f"/login?sent=1&next={quote(nxt)}", 303)


def valid_token(token):
    rows = q("""SELECT t.token_hash, t.purpose, u.id AS user_id, u.email FROM login_token t JOIN app_user u ON u.id = t.user_id
                 WHERE t.token_hash = %s AND t.used_at IS NULL AND t.expires_at > now() AND u.disabled_at IS NULL""", digest(token or ""))
    return rows[0] if rows else None


@app.get("/auth")
def auth_page(request: Request, token: str = "", next: str = ""):
    # A button, not an instant sign-in: mail scanners that open links would otherwise use up the token.
    t = valid_token(token)
    if not t:
        return RedirectResponse("/login?bad=1", 303)
    return page(request, "auth.html", token=token, purpose=t["purpose"], email=t["email"], next=safe_next(next))


@app.post("/auth")
async def auth_use(request: Request):
    f = await form(request)
    used = w("""UPDATE login_token t SET used_at = now() FROM app_user u
                 WHERE t.token_hash = %s AND u.id = t.user_id AND t.used_at IS NULL AND t.expires_at > now() AND u.disabled_at IS NULL
             RETURNING t.user_id""", digest(f.get("token") or ""))
    if not used:
        return RedirectResponse("/login?bad=1", 303)
    session = secrets.token_urlsafe(32)
    w(f"INSERT INTO user_session (token_hash, user_id, expires_at, user_agent) VALUES (%s, %s, now() + interval '{SESSION_TTL}', %s)",
      digest(session), used[0]["user_id"], request.headers.get("user-agent", "")[:300])
    w("UPDATE app_user SET last_login_at = now() WHERE id = %s", used[0]["user_id"])
    r = RedirectResponse(safe_next(f.get("next")), 303)
    r.set_cookie(COOKIE, session, max_age=60 * 86400, httponly=True, samesite="lax", secure=BASE_URL.startswith("https"))
    return r


@app.post("/logout")
def logout(request: Request):
    token = request.cookies.get(COOKIE)
    if token:
        w("UPDATE user_session SET ended_at = now() WHERE token_hash = %s AND ended_at IS NULL", digest(token))
    r = RedirectResponse("/login", 303)
    r.delete_cookie(COOKIE)
    return r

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
    if request.headers.get("x-static-base") is not None:   # public site: leave out songs heard only in private takes
        where.append("""NOT (EXISTS (SELECT 1 FROM take t JOIN version v ON v.id = t.version_id WHERE v.song_id = s.id)
                         AND NOT EXISTS (SELECT 1 FROM take t JOIN version v ON v.id = t.version_id WHERE v.song_id = s.id AND NOT t.private))""")
    rows = q(f"""
        SELECT s.id, s.title,
               (SELECT count(*) FROM version v WHERE v.song_id = s.id) AS versions,
               (SELECT count(*) FROM take t JOIN version v ON v.id = t.version_id WHERE v.song_id = s.id) AS takes,
               (SELECT string_agg(DISTINCT p.name, ', ') FROM version v
                  JOIN version_credit vc ON vc.version_id = v.id
                  JOIN person p ON p.id = vc.person_id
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
        v["credits"] = q("""SELECT vc.role, vc.credit_as_written, p.id AS person_id, pr.id AS project_id,
                                     coalesce(p.name, pr.name) AS name, coalesce(p.kind, 'project') AS kind
                              FROM version_credit vc LEFT JOIN person p ON p.id = vc.person_id
                              LEFT JOIN project pr ON pr.id = vc.project_id
                             WHERE vc.version_id = %s ORDER BY vc.position NULLS LAST, 4""", v["id"])
        # Private takes (cut from raw recordings) stay off the public site.
        v["takes"] = q("SELECT * FROM take WHERE version_id = %s AND NOT (private AND %s) ORDER BY recorded_on NULLS LAST, id",
                       v["id"], request.headers.get("x-static-base") is not None)
        for t in v["takes"]:
            t["credits"] = q("""SELECT tc.role, p.id AS person_id, pr.id AS project_id,
                                         coalesce(p.name, pr.name) AS name, coalesce(p.kind, 'project') AS kind
                                  FROM take_credit tc LEFT JOIN person p ON p.id = tc.person_id
                                  LEFT JOIN project pr ON pr.id = tc.project_id
                                 WHERE tc.take_id = %s ORDER BY tc.position NULLS LAST, 4""", t["id"])
            t["releases"] = q("""SELECT r.id, c.name AS collection, r.number, r.name, rt.position, r.released_on
                                   FROM release_track rt JOIN release r ON r.id = rt.release_id
                                   JOIN collection c ON c.id = r.collection_id
                                  WHERE rt.take_id = %s ORDER BY r.released_on NULLS LAST""", t["id"])
    details = {
        "alt_titles": q("SELECT title FROM song_alt_title WHERE song_id = %s ORDER BY title", song_id),
        "characters": q("""SELECT p.id, p.name FROM song_character sc JOIN person p ON p.id = sc.person_id
                            WHERE sc.song_id = %s ORDER BY p.name""", song_id),
        "locations": q("""SELECT l.id, l.name, pl.id AS parent_id, pl.name AS parent FROM song_location sl JOIN location l ON l.id = sl.location_id
                           LEFT JOIN location pl ON pl.id = l.parent_id WHERE sl.song_id = %s ORDER BY l.name""", song_id),
        "settings": q("""SELECT st.id, st.name FROM song_setting ss JOIN setting st ON st.id = ss.setting_id
                          WHERE ss.song_id = %s ORDER BY st.name""", song_id),
        "themes": q("""SELECT t.id, t.name, pt.id AS parent_id, pt.name AS parent FROM song_theme st JOIN theme t ON t.id = st.theme_id
                        LEFT JOIN theme pt ON pt.id = t.parent_id WHERE st.song_id = %s ORDER BY t.name""", song_id),
    }
    # For the header and the shared player.
    writers = []
    for v in versions:
        for c in v["credits"]:
            if c["name"] not in writers:
                writers.append(c["name"])
    takes = [t for v in versions for t in v["takes"]]
    playable = [t for t in takes if t["audio_path"]]
    first_rel = q("""SELECT r.id, r.released_on, c.name || coalesce(' #' || r.number, '') AS label
                         FROM release_track rt JOIN release r ON r.id = rt.release_id JOIN collection c ON c.id = r.collection_id
                         JOIN take t ON t.id = rt.take_id JOIN version v ON v.id = t.version_id
                        WHERE v.song_id = %s AND r.released_on IS NOT NULL ORDER BY r.released_on LIMIT 1""", song_id)
    first_rel = first_rel[0] if first_rel else None   # songs never on a dated release have none
    player = [{"take_id": t["id"], "song_id": song_id, "title": s["title"] + (f" ({t['kind']})" if t["kind"] else ""),
               "duration": float(t["duration_seconds"] or 0), "writers": ", ".join(writers),
               "image_url": f"/art/take/{t['id']}", "audio_url": f"/audio/{t['id']}",
               "released_on": str(t["releases"][0]["released_on"]) if t["releases"] and t["releases"][0].get("released_on") else None,
               "released_in": f"{t['releases'][0]['collection']} #{t['releases'][0]['number'] or t['releases'][0]['name']}" if t["releases"] else None,
               "release_id": t["releases"][0]["id"] if t["releases"] else None} for t in playable]
    heard = q("""SELECT m.id, m.recording_id, m.start_seconds, m.end_seconds, m.label,
                        coalesce(r.title, r.file_path) AS recording, r.recorded_on, r.kind
                   FROM recording_mark m JOIN recording r ON r.id = m.recording_id
                  WHERE m.song_id = %s ORDER BY r.recorded_on NULLS LAST, m.start_seconds""", song_id)
    return page(request, "song.html", song=s, heard=heard, versions=versions, writers=writers, first_release=first_rel,
                art_take=(playable or takes or [{"id": 0}])[0]["id"], player=player, **details)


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
    projects = q("""SELECT pr.id, pr.name, m.relation, m.role FROM project_member m JOIN project pr ON pr.id = m.project_id
                      WHERE m.person_id = %s ORDER BY pr.name""", person_id)
    appears = q("""SELECT s.id, s.title FROM song_character sc JOIN song s ON s.id = sc.song_id
                    WHERE sc.person_id = %s ORDER BY lower(s.title)""", person_id)
    return page(request, "person.html", person=p, written=written, played=played, projects=projects,
                appears=appears)


ME = int(os.environ.get("ME_PERSON_ID", "4"))   # no sign-in yet: the user screen defaults to this person


@app.get("/me")
def me(request: Request, person: int = 0):
    user = current_user(request)
    pid = person or (user and user["person_id"]) or ME
    p = one("SELECT * FROM person WHERE id = %s", pid)
    bands = q("""SELECT pr.id, pr.name, pr.kind, string_agg(DISTINCT coalesce(m.role, m.relation), ', ') AS role,
                        (SELECT string_agg(o.name, ', ' ORDER BY o.name) FROM project_member om JOIN person o ON o.id = om.person_id
                          WHERE om.project_id = pr.id AND om.person_id <> %s) AS others,
                        (SELECT count(*) FROM song_project sp WHERE sp.project_id = pr.id) AS songs
                   FROM project_member m JOIN project pr ON pr.id = m.project_id
                  WHERE m.person_id = %s GROUP BY pr.id ORDER BY pr.name""", pid, pid)
    songs = q("""WITH mine AS (
                     SELECT v.song_id, 'wrote' AS how, vc.role FROM version_credit vc JOIN version v ON v.id = vc.version_id WHERE vc.person_id = %s
                     UNION SELECT v.song_id, 'played', tc.role FROM take_credit tc JOIN take t ON t.id = tc.take_id
                            JOIN version v ON v.id = t.version_id WHERE tc.person_id = %s)
                 SELECT s.id, s.title,
                        string_agg(DISTINCT mine.how, ', ') AS how,
                        string_agg(DISTINCT nullif(mine.role, 'author'), ', ') AS roles,
                        (SELECT count(*) FROM version v WHERE v.song_id = s.id) AS versions,
                        (SELECT count(*) FROM take t JOIN version v ON v.id = t.version_id WHERE v.song_id = s.id) AS takes,
                        (SELECT t.id FROM take t JOIN version v ON v.id = t.version_id WHERE v.song_id = s.id AND t.audio_path IS NOT NULL
                          ORDER BY t.recorded_on DESC NULLS LAST, t.id DESC LIMIT 1) AS latest_take,
                        (SELECT max(t.recorded_on) FROM take t JOIN version v ON v.id = t.version_id WHERE v.song_id = s.id) AS last_recorded
                   FROM mine JOIN song s ON s.id = mine.song_id
                  GROUP BY s.id ORDER BY lower(s.title)""", pid, pid)
    return page(request, "me.html", person=p, bands=bands, songs=songs)


@app.get("/projects")
def projects(request: Request):
    rows = q("""SELECT pr.*, (SELECT count(*) FROM song_project sp WHERE sp.project_id = pr.id) AS songs,
                       (SELECT count(*) FROM project_member m WHERE m.project_id = pr.id) AS people
                  FROM project pr ORDER BY lower(pr.name)""")
    return page(request, "projects.html", projects=rows)


@app.get("/projects/{project_id}")
def project(request: Request, project_id: int):
    pr = one("SELECT * FROM project WHERE id = %s", project_id)
    people = q("""SELECT p.id, p.name, m.relation, m.role FROM project_member m JOIN person p ON p.id = m.person_id
                   WHERE m.project_id = %s ORDER BY m.relation, p.name""", project_id)
    songs = q("""SELECT s.id, s.title,
                        (SELECT count(*) FROM take t JOIN version v ON v.id = t.version_id WHERE v.song_id = s.id) AS takes
                   FROM song_project sp JOIN song s ON s.id = sp.song_id
                  WHERE sp.project_id = %s ORDER BY lower(s.title)""", project_id)
    return page(request, "project.html", project=pr, people=people, songs=songs)



# ---- Raw recordings: show and rehearsal files, with marked moments and ranges (db/10-recordings.sql) ----------

RAW_ROOT = os.path.realpath(os.environ.get("RAW_ROOT", "/raw"))
# The slim image's mimetypes doesn't know some of these (m4a came back as text/plain); browsers need the real type.
MEDIA_TYPES = {".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".aac": "audio/aac", ".wav": "audio/wav", ".flac": "audio/flac",
               ".ogg": "audio/ogg", ".opus": "audio/ogg", ".caf": "audio/x-caf", ".aif": "audio/aiff", ".aiff": "audio/aiff",
               ".mp4": "video/mp4", ".m4v": "video/mp4", ".mov": "video/quicktime", ".webm": "video/webm", ".mkv": "video/x-matroska"}


def clock(s):
    if s is None:
        return ""
    h, rem = divmod(int(float(s)), 3600)
    m, sec = divmod(rem, 60)
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


templates.env.filters["clock"] = clock


@app.get("/recordings")
def recordings(request: Request):
    require_user(request)
    rows = q("""SELECT r.*, pr.name AS project,
                       (SELECT count(*) FROM recording_mark m WHERE m.recording_id = r.id) AS marks,
                       (SELECT string_agg(DISTINCT s.title, ', ') FROM recording_mark m JOIN song s ON s.id = m.song_id
                         WHERE m.recording_id = r.id) AS songs
                  FROM recording r LEFT JOIN project pr ON pr.id = r.project_id
                 ORDER BY r.recorded_on DESC NULLS LAST, r.file_path""")
    return page(request, "recordings.html", recordings=rows)


@app.get("/recordings/{recording_id}")
def recording(request: Request, recording_id: int):
    require_user(request)
    r = one("""SELECT r.*, pr.name AS project FROM recording r LEFT JOIN project pr ON pr.id = r.project_id
                WHERE r.id = %s""", recording_id)
    marks = q("""SELECT m.*, s.title AS song FROM recording_mark m LEFT JOIN song s ON s.id = m.song_id
                  WHERE m.recording_id = %s ORDER BY m.start_seconds, m.id""", recording_id)
    people = q("""SELECT a.*, coalesce(p.name, pr.name) AS name, coalesce(p.kind, 'project') AS kind
                    FROM recording_appearance a LEFT JOIN person p ON p.id = a.person_id
                    LEFT JOIN project pr ON pr.id = a.project_id
                   WHERE a.recording_id = %s ORDER BY a.mark_id NULLS FIRST, a.id""", recording_id)
    return page(request, "recording.html", rec=r, marks=marks,
                people=[a for a in people if not a["mark_id"]],
                mark_people={m["id"]: [a for a in people if a["mark_id"] == m["id"]] for m in marks})


@app.get("/media/recording/{recording_id}")
def recording_media(request: Request, recording_id: int):
    """A raw recording's file, from the raw media folder mounted read-only. Range requests let video seek."""
    if not current_user(request):
        raise HTTPException(401)
    row = one("SELECT file_path FROM recording WHERE id = %s", recording_id)
    path = os.path.realpath(os.path.join(RAW_ROOT, row["file_path"]))
    if not path.startswith(RAW_ROOT + os.sep) or not os.path.isfile(path):
        raise HTTPException(404)
    return FileResponse(path, media_type=MEDIA_TYPES.get(os.path.splitext(path)[1].lower()))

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
    rows = q("""SELECT r.*, c.name AS collection, c.slug AS collection_slug,
                       (SELECT count(*) FROM release_track rt WHERE rt.release_id = r.id) AS tracks
                  FROM release r JOIN collection c ON c.id = r.collection_id
                 ORDER BY c.name, r.number NULLS LAST, r.released_on""")
    return page(request, "releases.html", releases=rows)


COLLECTION_ISSUES = """
    SELECT r.id, r.number, r.name, r.released_on, n.tracks, n.minutes, n.playable, art.take_id AS art_take, n.titles
      FROM release r
      JOIN LATERAL (SELECT count(*) AS tracks, round(sum(t.duration_seconds) / 60)::int AS minutes,
                           count(t.audio_path) AS playable,
                           (array_agg(s.title ORDER BY rt.position))[1:4] AS titles
                      FROM release_track rt JOIN take t ON t.id = rt.take_id
                      JOIN version v ON v.id = t.version_id JOIN song s ON s.id = v.song_id
                     WHERE rt.release_id = r.id) n ON true
      LEFT JOIN LATERAL (SELECT rt.take_id FROM release_track rt WHERE rt.release_id = r.id
                          ORDER BY rt.position LIMIT 1) art ON true
     WHERE r.collection_id = %s
     ORDER BY r.number DESC NULLS LAST, r.released_on DESC NULLS LAST"""


CHARACTER_GRAPH = open(os.path.join(os.path.dirname(__file__), "character_graph.sql")).read().replace("jsonb_pretty(", "(", 1)


@app.get("/api/character-graph")
def character_graph():
    return q(CHARACTER_GRAPH)[0]["jsonb_build_object"]


@app.get("/characters")
def characters(request: Request):
    return page(request, "characters.html")


@app.get("/collections")
def collections(request: Request):
    rows = q("""SELECT c.slug, c.name, count(r.id) AS issues, max(r.number) AS latest_number,
                       min(r.released_on) AS first_on, max(r.released_on) AS last_on,
                       (SELECT rt.take_id FROM release r2 JOIN release_track rt ON rt.release_id = r2.id
                         WHERE r2.collection_id = c.id ORDER BY r2.number DESC NULLS LAST, r2.released_on DESC NULLS LAST, rt.position LIMIT 1) AS art_take
                  FROM collection c JOIN release r ON r.collection_id = c.id
                 GROUP BY c.id ORDER BY count(r.id) DESC, c.name""")
    return page(request, "collections.html", collections=rows)


@app.get("/collections/{slug}")
def collection(request: Request, slug: str):
    c = one("SELECT * FROM collection WHERE slug = %s", slug)
    return page(request, "collection.html", collection=c, issues=q(COLLECTION_ISSUES, c["id"]))


@app.get("/releases/{release_id}")
def release(request: Request, release_id: int):
    r = one("""SELECT r.*, c.name AS collection, c.slug AS collection_slug FROM release r
                 JOIN collection c ON c.id = r.collection_id WHERE r.id = %s""", release_id)
    tracks = q("""SELECT rt.position, rt.title_as_listed, s.id AS song_id, s.title, t.kind, t.id AS take_id,
                         t.duration_seconds::float AS duration, t.audio_path IS NOT NULL AS playable
                    FROM release_track rt JOIN take t ON t.id = rt.take_id
                    JOIN version v ON v.id = t.version_id JOIN song s ON s.id = v.song_id
                   WHERE rt.release_id = %s ORDER BY rt.position""", release_id)
    return page(request, "release.html", release=r, tracks=tracks)


@app.get("/audio/{take_id}")
def audio(take_id: int):
    """A take's audio file, from the archive folder mounted read-only."""
    row = one("SELECT audio_path FROM take WHERE id = %s", take_id)
    if not row or not row["audio_path"]:
        raise HTTPException(404)
    path = os.path.realpath(os.path.join(ARCHIVE_ROOT, row["audio_path"]))
    if not path.startswith(ARCHIVE_ROOT + os.sep) or not os.path.isfile(path):
        raise HTTPException(404)
    return FileResponse(path)


# ---- JSON API (read-only) --------------------------------------------------------------------
# The start of a song-server API on this database: releases with playable tracks, and songs.

@app.get("/api/search-index")
def api_search_index():
    """Everything the search box needs, in one file: titles, other titles, where each song first came out, lyrics,
    and one playable take. The browser searches it (title first, then lyrics), like the old player.html."""
    return q("""
        SELECT s.id, s.title,
               (SELECT string_agg(a.title, ' / ') FROM song_alt_title a WHERE a.song_id = s.id) AS alt,
               (SELECT string_agg(v.lyrics, E'\n\n' ORDER BY v.id) FROM version v WHERE v.song_id = s.id AND v.lyrics <> '') AS lyrics,
               rel.label AS released_in,
               take.id AS take_id, take.duration_seconds::float AS duration,
               CASE WHEN take.id IS NOT NULL THEN '/audio/' || take.id END AS audio_url,
               CASE WHEN take.id IS NOT NULL THEN '/art/take/' || take.id END AS image_url
          FROM song s
          LEFT JOIN LATERAL (SELECT c.name || coalesce(' #' || r.number, ' ' || r.name, '') AS label
                               FROM version v JOIN take t ON t.version_id = v.id JOIN release_track rt ON rt.take_id = t.id
                               JOIN release r ON r.id = rt.release_id JOIN collection c ON c.id = r.collection_id
                              WHERE v.song_id = s.id ORDER BY r.released_on NULLS LAST LIMIT 1) rel ON true
          LEFT JOIN LATERAL (SELECT t.id, t.duration_seconds FROM version v JOIN take t ON t.version_id = v.id
                              WHERE v.song_id = s.id AND t.audio_path IS NOT NULL AND NOT t.private
                              ORDER BY t.recorded_on DESC NULLS LAST, t.id DESC LIMIT 1) take ON true
         ORDER BY lower(s.title)""")


@app.get("/api/releases")
def api_releases():
    return q("""SELECT r.id, c.slug AS collection_slug, c.name AS collection, r.number, r.name, r.released_on,
                       (SELECT count(*) FROM release_track rt WHERE rt.release_id = r.id) AS track_count
                  FROM release r JOIN collection c ON c.id = r.collection_id
                 ORDER BY c.name, r.number NULLS LAST, r.released_on""")


@app.get("/api/releases/{release_id}")
def api_release(release_id: int):
    r = one("""SELECT r.id, c.slug AS collection_slug, c.name AS collection, r.number, r.name, r.released_on, r.notes
                 FROM release r JOIN collection c ON c.id = r.collection_id WHERE r.id = %s""", release_id)
    r["tracks"] = q("""SELECT rt.position, coalesce(rt.title_as_listed, s.title) AS title, rt.notes,
                              s.id AS song_id, s.title AS song_title, t.id AS take_id, t.duration_seconds,
                              t.recorded_on, '/audio/' || t.id AS audio_url,
                              (SELECT string_agg(coalesce(p.name, pr.name), ', ' ORDER BY vc.position) FROM version_credit vc
                                 LEFT JOIN person p ON p.id = vc.person_id LEFT JOIN project pr ON pr.id = vc.project_id
                                 WHERE vc.version_id = v.id) AS writers,
                              v.lyrics
                         FROM release_track rt JOIN take t ON t.id = rt.take_id
                         JOIN version v ON v.id = t.version_id JOIN song s ON s.id = v.song_id
                        WHERE rt.release_id = %s ORDER BY rt.position""", release_id)
    return r


@app.get("/api/songs/{song_id}")
def api_song(song_id: int):
    s = one("SELECT id, title, notes FROM song WHERE id = %s", song_id)
    s["alt_titles"] = [a["title"] for a in q("SELECT title FROM song_alt_title WHERE song_id = %s ORDER BY title", song_id)]
    s["versions"] = q("SELECT id, lyrics, credits_as_written, notes FROM version WHERE song_id = %s ORDER BY id", song_id)
    for v in s["versions"]:
        v["takes"] = q("""SELECT t.id, t.duration_seconds, t.recorded_on, t.notes, '/audio/' || t.id AS audio_url,
                                 (SELECT json_agg(json_build_object('release_id', r.id, 'release', c.name || ' ' ||
                                         coalesce(r.number::text, r.name), 'position', rt.position))
                                    FROM release_track rt JOIN release r ON r.id = rt.release_id
                                    JOIN collection c ON c.id = r.collection_id WHERE rt.take_id = t.id) AS releases
                            FROM take t WHERE t.version_id = %s ORDER BY t.recorded_on NULLS LAST, t.id""", v["id"])
    for k, sql in (("characters", "SELECT p.id, p.name FROM song_character x JOIN person p ON p.id = x.person_id WHERE x.song_id = %s"),
                   ("locations", "SELECT l.id, l.name FROM song_location x JOIN location l ON l.id = x.location_id WHERE x.song_id = %s"),
                   ("settings", "SELECT st.id, st.name FROM song_setting x JOIN setting st ON st.id = x.setting_id WHERE x.song_id = %s"),
                   ("themes", "SELECT t.id, t.name FROM song_theme x JOIN theme t ON t.id = x.theme_id WHERE x.song_id = %s")):
        s[k] = q(sql + " ORDER BY 2", song_id)
    return s


@app.get("/releases/{release_id}/play")
def play(request: Request, release_id: int):
    r = one("""SELECT r.id, c.name AS collection, r.number, r.name FROM release r
                 JOIN collection c ON c.id = r.collection_id WHERE r.id = %s""", release_id)
    return page(request, "play.html", release=r)


# ---- Radio: channels that play as if live ------------------------------------------------------
# Every listener hears the same moment: position in the loop = (now - epoch) mod program length.

from datetime import datetime, timezone


def channel_program(slug):
    ch = one("""SELECT c.id, c.slug, c.name, c.epoch, c.program_id, p.slug AS program_slug, p.name AS program,
                       p.description FROM channel c LEFT JOIN program p ON p.id = c.program_id WHERE c.slug = %s""", slug)
    items = q("""SELECT i.position, t.id AS take_id, t.duration_seconds::float AS duration,
                        coalesce(rt.title_as_listed, s.title) AS title, s.id AS song_id,
                        coalesce(rel.released_on, em.sent_on, t.recorded_on)::text AS released_on,
                        rel.release_id,
                        CASE WHEN rel.released_on IS NOT NULL THEN rel.label
                             WHEN em.sent_on IS NOT NULL THEN 'emailed' END AS released_in,
                        (SELECT string_agg(DISTINCT coalesce(p.name, pr.name), ', ') FROM version_credit vc
                           LEFT JOIN person p ON p.id = vc.person_id LEFT JOIN project pr ON pr.id = vc.project_id
                          WHERE vc.version_id = v.id) AS writers
                   FROM program_item i JOIN take t ON t.id = i.take_id
                   JOIN version v ON v.id = t.version_id JOIN song s ON s.id = v.song_id
                   LEFT JOIN LATERAL (SELECT title_as_listed FROM release_track WHERE take_id = t.id
                                       AND title_as_listed IS NOT NULL LIMIT 1) rt ON true
                   -- First real release (not a compilation of older sends), else the email it came in, else the recording date.
                   LEFT JOIN LATERAL (SELECT r.id AS release_id, r.released_on, c.name || coalesce(' #' || r.number, '') ||
                                             coalesce(': ' || nullif(r.name, c.name), '') AS label
                                        FROM release_track x JOIN release r ON r.id = x.release_id
                                        JOIN collection c ON c.id = r.collection_id
                                       WHERE x.take_id = t.id AND c.slug <> ALL(%s) AND r.released_on IS NOT NULL
                                       ORDER BY r.released_on LIMIT 1) rel ON true
                   LEFT JOIN LATERAL (SELECT substring(x.notes FROM 'Sent (\d{4}-\d{2}-\d{2})')::date AS sent_on
                                        FROM release_track x WHERE x.take_id = t.id AND x.notes ~ 'Sent \d{4}-\d{2}-\d{2}'
                                       ORDER BY 1 LIMIT 1) em ON true
                  WHERE i.program_id = %s AND t.duration_seconds > 0 ORDER BY i.position""", list(COMPILATIONS), ch["program_id"])
    return ch, items


def on_air(slug, upcoming=5):
    ch, items = channel_program(slug)
    if not items:
        raise HTTPException(404, "channel has no playable tracks")
    total = sum(i["duration"] for i in items)
    now = datetime.now(timezone.utc)
    into = (now - ch["epoch"]).total_seconds() % total
    start = 0.0
    for n, item in enumerate(items):
        if into < start + item["duration"]:
            break
        start += item["duration"]
    track = lambda i: {k: items[i % len(items)][k] for k in ("position", "title", "writers", "song_id", "take_id", "duration", "released_on", "released_in", "release_id")} \
        | {"audio_url": f"/audio/{items[i % len(items)]['take_id']}",
           "image_url": f"/art/take/{items[i % len(items)]['take_id']}"}
    return {"channel": {k: ch[k] for k in ("slug", "name", "program_slug", "program", "description")},
            "server_time": now.isoformat(), "program_seconds": round(total), "tracks": len(items),
            "now": track(n) | {"offset": round(into - start, 2), "remaining": round(start + items[n]["duration"] - into, 2)},
            "next": [track(n + k) for k in range(1, upcoming + 1)],
            "previous": [track(n - k) for k in range(1, 4)]}


# ---- Artwork: track image, else its release's, else its email's, else its collection's, else a default card ----

import glob
from fastapi.responses import Response

COMPILATIONS = ("jp_songbook", "loose_sends", "strays", "brad_kleiman_2026")


def archive_file(src, name):
    if not src or not name:
        return None
    for rel in (f"archives/{src}/{name}", f"archives/{src}/images/{os.path.basename(name)}"):
        path = os.path.realpath(os.path.join(ARCHIVE_ROOT, rel))
        if path.startswith(ARCHIVE_ROOT + os.sep) and os.path.isfile(path):
            return path
    return None


def take_art(take_id):
    rows = q("""SELECT r.source_ref, rt.extra->>'track_image' AS track_image, r.image_path, r.collection_id
                  FROM release_track rt JOIN release r ON r.id = rt.release_id JOIN collection c ON c.id = r.collection_id
                 WHERE rt.take_id = %s
                 ORDER BY c.slug = ANY(%s), r.released_on NULLS LAST""", take_id, list(COMPILATIONS))
    for r in rows:                                   # the track's own image, then its release's
        for name in (r["track_image"], r["image_path"]):
            if (path := archive_file(r["source_ref"], name)):
                return path
    src = (one("SELECT source_ref FROM take WHERE id = %s", take_id)["source_ref"] or "")
    if src.startswith("strays/"):                    # an image sent in the same email
        year, uid = src.split("/")[1], src.split("/")[2].split("#")[0]
        hits = sorted(glob.glob(os.path.join(ARCHIVE_ROOT, "archives/strays", year, "images", f"{uid}_*")))
        if hits:
            return hits[0]
    for r in rows:                                   # any image from the same collection, newest first
        for c in q("""SELECT source_ref, image_path FROM release WHERE collection_id = %s AND coalesce(image_path, '') <> ''
                       ORDER BY released_on DESC NULLS LAST""", r["collection_id"]):
            if (path := archive_file(c["source_ref"], c["image_path"])):
                return path
    return None


DEFAULT_ART = """<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 400 400'><rect width='400' height='400' fill='#1d1b18'/>
<circle cx='200' cy='200' r='150' fill='none' stroke='#f6f1e7' stroke-width='3' opacity='.25'/><circle cx='200' cy='200' r='110' fill='none' stroke='#f6f1e7' stroke-width='3' opacity='.18'/>
<circle cx='200' cy='200' r='34' fill='#c01c28'/><text x='200' y='352' text-anchor='middle' font-family='Georgia,serif' font-size='26' fill='#f6f1e7'>Jackie Puppet</text></svg>"""


@app.get("/art/default")
def art_default():
    return Response(DEFAULT_ART, media_type="image/svg+xml", headers={"Cache-Control": "public, max-age=3600"})


@app.get("/art/take/{take_id}")
def art_take(take_id: int):
    path = take_art(take_id)
    if path:
        return FileResponse(path, headers={"Cache-Control": "public, max-age=3600"})
    return Response(DEFAULT_ART, media_type="image/svg+xml", headers={"Cache-Control": "public, max-age=3600"})


@app.get("/api/channels")
def api_channels():
    chans = q("SELECT slug FROM channel ORDER BY position, name")
    return [on_air(c["slug"], upcoming=1) for c in chans]


@app.get("/api/channels/{slug}/program")
def api_channel_program(slug: str):
    """A channel's whole program and its start time, so a static site can work out 'now' in the browser."""
    ch, items = channel_program(slug)
    keys = ("position", "title", "writers", "song_id", "take_id", "duration", "released_on", "released_in", "release_id")
    return {"channel": {k: ch[k] for k in ("slug", "name", "program_slug", "program", "description")},
            "epoch": ch["epoch"].isoformat(),
            "tracks": [{k: i[k] for k in keys} | {"audio_url": f"/audio/{i['take_id']}", "image_url": f"/art/take/{i['take_id']}"}
                       for i in items]}


@app.get("/api/channels/{slug}/now")
def api_channel_now(slug: str):
    return on_air(slug)


@app.get("/radio")
def radio(request: Request):
    chans = q("""SELECT c.slug, c.name, p.name AS program, p.description, count(i.*) AS tracks
                   FROM channel c LEFT JOIN program p ON p.id = c.program_id
                   LEFT JOIN program_item i ON i.program_id = p.id
                  GROUP BY c.id, p.id ORDER BY c.position, c.name""")
    return page(request, "radio.html", channels=chans)
