"""Turn version.credits_as_written into person rows and version/take credits.

Rerunnable: it clears person, version_credit and take_credit first, all in one transaction.
Run with --dry-run to print what each distinct credit line parses to, without writing.

Rules (from Jim, 2026-12-08):
  BK = Brad Kleiman; Slim = JW = Jim Williams; Saxy = Joe Braverman; Joaner = Joaner Garrett
  "title by" is a credit; "inspired by" is a note (left in the raw text only)
  "sung by" can be a character or a person
  Mr. Fantasy is a performer; Jackie Town is a band of Jim, Brad, Joe, Nicole Magnani and Sarah Morgan
"""
import os
import re
import sys

import psycopg

ALIASES = {
    "BK": "Brad Kleiman", "Brad Keiman": "Brad Kleiman", "BradKleiman": "Brad Kleiman",
    "Slim": "Jim Williams", "JW": "Jim Williams",
    "Saxy": "Joe Braverman", "Joe Bravernan": "Joe Braverman", "Saxophone Joe": "Joe Braverman",
    "Joaner": "Joaner Garrett",
}
# Fictional singers/namers. Anything else credited with "sung by" also counts as a character.
CHARACTERS = {"Detective Snooparoni", "Elroy Jetson", "Scuba Bob", "accomplice #1", "a neighbor",
              "Frisbee Fritz", "Scrimshaw Sneed", "the narrator", "Ridge Forrester"}
GROUPS = {"Jackie Town": ["Jim Williams", "Brad Kleiman", "Joe Braverman", "Nicole Magnani", "Sarah Morgan"]}
PERSON_NOTES = {"Mr. Fantasy": "Performer"}

# role phrase -> (role, target). target: version credit or take credit. None = note only.
ROLES = [
    (r"(all songs )?wr?itten|words & music|lyrics & music|music & lyrics|", ("author", "version")),
    (r"words|lyrics", ("lyrics", "version")),
    (r"parody( lyrics)?", ("parody lyrics", "version")),
    (r"music( written)?|music/guitar playing", ("music", "version")),
    (r"(song )?title(/song idea|/inspiration| and concept)?", ("title", "version")),
    (r"concept", ("concept", "version")),
    (r"sung", ("sung by", "take")),
    (r"performed", ("performer", "take")),
]

# Lines too irregular to parse; mapped by hand.
OVERRIDES = {
    "Brad Kleiman; also Joe Braverman, Erin Shaiko, Scott McBride (for alternate version \"Charlene Whittenburg (From Phoenicia)\")":
        [("Brad Kleiman", "author", "version")],
    "parody of 'Is It My Body' by Alice Cooper (written by Alice Cooper, Michael Bruce, Dennis Dunaway, Glenn Buxton, Neal Smith)":
        [(n, "original song", "version") for n in
         ("Alice Cooper", "Michael Bruce", "Dennis Dunaway", "Glenn Buxton", "Neal Smith")],
    "Maurice Starr/Al Lancellotti//parody lyrics by BK":
        [("Maurice Starr", "original song", "version"), ("Al Lancellotti", "original song", "version"),
         ("Brad Kleiman", "parody lyrics", "version")],
    "words by Brad Kleiman; music by Brad Kleiman//Rodgers & Hammerstein":
        [("Brad Kleiman", "lyrics", "version"), ("Brad Kleiman", "music", "version"),
         ("Rodgers & Hammerstein", "music", "version")],
}

NAME_OK = re.compile(r"^[A-Z][\w.'’\-]*( [A-Z][\w.'’\-]*){0,3}$")


def names(text, loose=False):
    text = re.sub(r"\(.*?(\)|$)", "", text)                 # parenthetical asides
    text = re.sub(r"\s+recorded\b.*", "", text)
    text = text.strip(" )*.")
    out = []
    for n in re.split(r"//|/|,|&| and ", text):
        n = n.strip(" )*.")
        if not n:
            continue
        n = ALIASES.get(n, n)
        if loose or NAME_OK.match(n):
            out.append(n)
        else:
            return []  # one bad token means this is prose, not a name list
    return out


def parse_line(line):
    if line in OVERRIDES:
        return OVERRIDES[line], []
    credits, skipped = [], []
    body = line.strip()
    # "Brad Kleiman (title by X; lyrics written 2014)": pick "title by" out of the aside, keep the rest as notes
    m = re.match(r"^([^()]+?)\s*\((.*)\)\s*$", body)
    if m and not body.startswith("("):
        for clause in m[2].split(";"):
            t = re.match(r"\s*title by (.+)", clause.strip(), re.I)
            if t:
                credits += [(n, "title", "version") for n in names(t[1])]
        body = m[1]
    if body.startswith("(") and body.endswith(")"):
        body = body[1:-1]
    clauses = re.split(r";|\n|/\s*(?=(?:music|lyrics|words)\b)|,\s*(?=(?:music|performed|sung)\b)", body, flags=re.I)
    for clause in filter(None, (c.strip() for c in clauses if c)):
        m = re.match(r"^(?P<role>.*?)\s*(?:\bby\b|:)\s*(?P<names>.+)$", clause, re.I)
        if m and not (re.search(r"inspir|amplified|spoken|from", m["role"], re.I) and "title/" not in m["role"]):
            for pat, (role, target) in ROLES:
                if re.fullmatch(pat, m["role"].strip(), re.I):
                    found = names(m["names"], loose=(role == "sung by"))
                    credits += [(n, role, target) for n in found]
                    if not found:
                        skipped.append(clause)
                    break
            else:
                skipped.append(clause)
        elif not m and names(clause):          # bare name list: "Brad Kleiman/Jim Williams"
            credits += [(n, "author", "version") for n in names(clause)]
        else:
            skipped.append(clause)
    return credits, skipped


def main():
    dry = "--dry-run" in sys.argv
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn, conn.cursor() as cur:
        cur.execute("SELECT id, credits_as_written FROM version WHERE credits_as_written IS NOT NULL")
        versions = cur.fetchall()
        if dry:
            seen = set()
            for _, raw in versions:
                for line in raw.split("\n") if raw not in OVERRIDES else [raw]:
                    if line not in seen:
                        seen.add(line)
                        c, s = parse_line(line)
                        print(repr(line), "->", c, "| note:" if s else "", s if s else "")
            return
        cur.execute("SELECT count(*) FROM song WHERE slug IS NOT NULL")
        if cur.fetchone()[0]:
            sys.exit("the JackiePuppet catalog is loaded; rerunning would wipe its credits and characters")
        cur.execute("TRUNCATE version_credit, take_credit, group_member, person RESTART IDENTITY")
        people = {}

        def person(name, role):
            if name not in people:
                kind = ("group" if name in GROUPS else
                        "character" if name in CHARACTERS or (role == "sung by" and name not in ALIASES.values()) else "human")
                cur.execute("INSERT INTO person (name, kind, notes) VALUES (%s, %s, %s) RETURNING id",
                            (name, kind, PERSON_NOTES.get(name)))
                people[name] = cur.fetchone()[0]
            return people[name]

        for vid, raw in versions:
            # credits_as_written holds one credit line per row of the source; an override may span the whole text
            lines = [raw] if raw in OVERRIDES else raw.split("\n")
            pos = 0
            for line in lines:
                for name, role, target in parse_line(line)[0]:
                    pid = person(name, role)
                    pos += 1
                    if target == "version":
                        cur.execute("""INSERT INTO version_credit (version_id, person_id, role, credit_as_written, position)
                                       VALUES (%s, %s, %s, %s, %s) ON CONFLICT DO NOTHING""", (vid, pid, role, line, pos))
                    else:
                        cur.execute("""INSERT INTO take_credit (take_id, person_id, role, credit_as_written, position)
                                       SELECT id, %s, %s, %s, %s FROM take WHERE version_id = %s ON CONFLICT DO NOTHING""",
                                    (pid, role, line, pos, vid))
        for group, members in GROUPS.items():
            gid = person(group, None)
            for m in members:
                cur.execute("INSERT INTO group_member (group_id, member_id) VALUES (%s, %s)", (gid, person(m, None)))
        for t in ("person", "group_member", "version_credit", "take_credit"):
            cur.execute(f"SELECT count(*) FROM {t}")
            print(f"{t:15} {cur.fetchone()[0]}")


if __name__ == "__main__":
    main()
