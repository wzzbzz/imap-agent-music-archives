"""Raw recordings: add show and rehearsal files, describe them, mark moments and ranges, note who's in them.

Run through the wrapper, from song_archive/:   ./recordings.sh <command> ...

  scan [FOLDER] [--dry-run] [--loudness]
                                   add new media files under the raw media folder (or a subfolder of it);
                                   --loudness also measures each one (slower: reads the whole file)
  list                             every recording, with its id
  show ID                          one recording: details, people, marks
  set ID [--title T] [--kind K] [--date YYYY-MM-DD] [--location L] [--source S] [--project SLUG] [--notes N]
                                   fill in details; pass "" to clear one
  mark ID TIME[-TIME] [LABEL] [--note N] [--song TITLE|ID] [--take ID]
                                   a moment (12:30) or a range (12:30-16:05); times are s, m:ss or h:mm:ss
  edit-mark MARK_ID [TIME[-TIME]] [--label L] [--note N] [--song TITLE|ID] [--take ID]
  unmark MARK_ID                   delete a mark
  appear ID NAME [--role R] [--mark MARK_ID] [--note N] [--new]
                                   someone in the recording (or in one mark). NAME is a person, or a project;
                                   --new creates the person if nobody has that name
  unappear APPEARANCE_ID
  extract MARK_ID [--song TITLE|ID | --new-song TITLE] [--version LABEL] [--title T] [--kind live|multitrack] [--dry-run]
                                   cut a range into a new MP3 and add it to the library as a take of a song
                                   (the mark's song unless you say otherwise). People in the recording and in
                                   the mark become the take's credits. The take starts private: local only.
                                   The MP3 is normalized to -16 LUFS, 320k, like the email import (--no-normalize to keep it raw).
  loudness [ID ...] [--all] [--again]
                                   measure how loud each file is (as the email import's normalizing does, EBU R128), so the
                                   player's Normalize button can bring it to -16 LUFS. --all: every file not measured yet
  publish-take TAKE_ID [--private] let a take go to jackiepuppet.com on the next publish (--private undoes it)

The raw media folder is RAW_MEDIA_DIR in docker-compose (default ../archives/raw); it is mounted at /raw.
"""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from datetime import datetime

import psycopg
from psycopg.types.json import Jsonb

RAW = os.path.realpath(os.environ.get("RAW_ROOT", "/raw"))
MEDIA = {".mp3", ".m4a", ".wav", ".aif", ".aiff", ".flac", ".ogg", ".opus", ".aac", ".caf", ".wma", ".amr",
         ".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi", ".3gp", ".mts", ".wmv"}


# ---- helpers ---------------------------------------------------------------------------------

def secs(text):
    """'75', '12:30', '1:02:10.5' -> seconds."""
    parts = text.strip().split(":")
    try:
        nums = [float(p) for p in parts]
    except ValueError:
        sys.exit(f"Not a time: {text!r} (use s, m:ss or h:mm:ss)")
    total = 0.0
    for n in nums:
        total = total * 60 + n
    return total


def span(text):
    if "-" in text.lstrip("-"):
        a, b = text.split("-", 1)
        return secs(a), secs(b)
    return secs(text), None


def clock(s):
    if s is None:
        return ""
    s = float(s)
    h, rem = divmod(int(s), 3600)
    m, sec = divmod(rem, 60)
    frac = s - int(s)
    out = f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"
    return out + (f"{frac:.1f}"[1:] if frac >= 0.05 else "")


def probe(path):
    try:
        out = subprocess.run(["ffprobe", "-v", "quiet", "-print_format", "json", "-show_format", "-show_streams", path],
                             capture_output=True, text=True, timeout=120).stdout
        return json.loads(out or "{}")
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError):
        return {}


def facts(path):
    """What the file itself says: duration, audio or video, when, what device, where."""
    info = probe(path)
    fmt = info.get("format", {})
    tags = {k.lower(): v for k, v in (fmt.get("tags") or {}).items()}
    streams = info.get("streams", [])
    for s in streams:   # phones put the date and device on the streams sometimes
        for k, v in (s.get("tags") or {}).items():
            tags.setdefault(k.lower(), v)
    video = any(s.get("codec_type") == "video" and not (s.get("disposition") or {}).get("attached_pic") for s in streams)
    when = tags.get("com.apple.quicktime.creationdate") or tags.get("creation_time") or tags.get("date")
    at = None
    if when:
        try:
            at = datetime.fromisoformat(when.replace("Z", "+00:00"))
        except ValueError:
            at = None
    make = tags.get("com.apple.quicktime.make") or tags.get("make")
    model = tags.get("com.apple.quicktime.model") or tags.get("model")
    source = " ".join(x for x in (make, model) if x) or None
    keep = {k: v for k, v in tags.items() if any(w in k for w in ("date", "time", "make", "model", "location", "software", "encoder", "comment", "title", "artist"))}
    keep["codecs"] = [s.get("codec_name") for s in streams]
    keep["file_mtime"] = datetime.fromtimestamp(os.path.getmtime(path)).isoformat(timespec="seconds")
    dur = fmt.get("duration")
    return {
        "media": "video" if video else "audio",
        "duration_seconds": float(dur) if dur else None,
        "recorded_at": at,
        "recorded_on": at.date() if at else None,
        "source": source or None,
        "media_info": keep,
    }



TARGET_LUFS = -16.0     # the email import's target (workflows.py audio_target_lufs)


def loudness(path, start=None, end=None):
    """EBU R128 loudness of a file (or a stretch of it), measured by ffmpeg's loudnorm. Reads, writes nothing."""
    cmd = ["ffmpeg", "-hide_banner", "-nostats"]
    if start is not None:
        cmd += ["-ss", str(start)]
    if end is not None:
        cmd += ["-to", str(end)]
    cmd += ["-i", path, "-vn", "-af", f"loudnorm=I={TARGET_LUFS}:TP=-1.5:LRA=11:print_format=json", "-f", "null", "-"]
    err = subprocess.run(cmd, capture_output=True, text=True).stderr
    m = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", err)
    if not m:
        return None
    raw = json.loads(m.group(0))
    num = lambda k: float(raw[k]) if raw.get(k) not in (None, "", "-inf", "inf") else None
    return {"integrated_lufs": num("input_i"), "true_peak_db": num("input_tp"), "range_lu": num("input_lra"),
            "threshold": num("input_thresh"), "offset": num("target_offset"), "raw": raw}

# ---- commands --------------------------------------------------------------------------------

def cmd_scan(cur, args):
    top = os.path.realpath(os.path.join(RAW, args.folder or ""))
    if not (top == RAW or top.startswith(RAW + os.sep)) or not os.path.isdir(top):
        sys.exit(f"No such folder under the raw media folder: {args.folder or '.'}")
    cur.execute("SELECT file_path FROM recording")
    have = {r[0] for r in cur.fetchall()}
    added, skipped = 0, []
    for dirpath, dirnames, files in os.walk(top):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
        for name in sorted(files):
            if name.startswith(".") or os.path.splitext(name)[1].lower() not in MEDIA:
                continue
            full = os.path.join(dirpath, name)
            rel = os.path.relpath(full, RAW)
            if rel in have:
                continue
            if os.path.getsize(full) == 0:     # a Dropbox online-only placeholder (or an empty file): nothing to read yet
                skipped.append(rel)
                continue
            f = facts(full)
            if getattr(args, "loudness", False) and not args.dry_run:
                f["media_info"]["loudness"] = {k: v for k, v in (loudness(full) or {}).items() if k != "raw"} or None
            print(f"{'would add' if args.dry_run else 'add'}  {rel}  [{f['media']}, {clock(f['duration_seconds'])}"
                  f"{', ' + str(f['recorded_on']) if f['recorded_on'] else ''}{', ' + f['source'] if f['source'] else ''}]")
            added += 1
            if not args.dry_run:
                cur.execute("""INSERT INTO recording (file_path, title, media, recorded_on, recorded_at, source,
                                                      duration_seconds, size_bytes, media_info)
                               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                            (rel, os.path.splitext(name)[0], f["media"], f["recorded_on"], f["recorded_at"], f["source"],
                             f["duration_seconds"], os.path.getsize(full), Jsonb(f["media_info"])))
    print(f"{added} new file{'' if added == 1 else 's'}{' (dry run, nothing saved)' if args.dry_run else ''}.")
    if skipped:
        print(f"Skipped {len(skipped)} empty file{'' if len(skipped) == 1 else 's'}: in Dropbox these are online-only. "
              "Make the folder available offline in Finder, then scan again.")


def cmd_list(cur, args):
    cur.execute("""SELECT r.id, coalesce(r.title, r.file_path), r.kind, r.media, r.recorded_on, r.duration_seconds,
                          (SELECT count(*) FROM recording_mark m WHERE m.recording_id = r.id)
                     FROM recording r ORDER BY r.recorded_on NULLS LAST, r.file_path""")
    rows = cur.fetchall()
    for i, title, kind, media, on, dur, marks in rows:
        print(f"{i:>4}  {str(on or ''):10}  {clock(dur):>8}  {media or '':5}  {kind or '':10}  {marks:>3} marks  {title}")
    if not rows:
        print("No recordings yet. Put files in the raw media folder and run: ./recordings.sh scan")


def recording(cur, rid):
    cur.execute("SELECT id, coalesce(title, file_path), duration_seconds FROM recording WHERE id = %s", (rid,))
    row = cur.fetchone()
    if not row:
        sys.exit(f"No recording {rid}. ./recordings.sh list shows them.")
    return row


def cmd_show(cur, args):
    recording(cur, args.id)
    cur.execute("""SELECT r.*, p.name AS project FROM recording r LEFT JOIN project p ON p.id = r.project_id WHERE r.id = %s""", (args.id,))
    cols = [d.name for d in cur.description]
    r = dict(zip(cols, cur.fetchone()))
    print(f"#{r['id']}  {r['title'] or ''}\n  file: {r['file_path']}")
    for k in ("kind", "media", "recorded_on", "location", "source", "project", "notes"):
        if r[k]:
            print(f"  {k}: {r[k]}")
    print(f"  length: {clock(r['duration_seconds'])}")
    cur.execute("""SELECT a.id, coalesce(p.name, pr.name), a.role, a.mark_id, a.note FROM recording_appearance a
                     LEFT JOIN person p ON p.id = a.person_id LEFT JOIN project pr ON pr.id = a.project_id
                    WHERE a.recording_id = %s ORDER BY a.mark_id NULLS FIRST, a.id""", (args.id,))
    people = cur.fetchall()
    if people:
        print("People:")
        for i, name, role, mark, note in people:
            print(f"  [{i}] {name}{' (' + role + ')' if role else ''}{f'  in mark {mark}' if mark else ''}{'  ' + note if note else ''}")
    cur.execute("""SELECT m.id, m.start_seconds, m.end_seconds, m.label, m.note, s.title, m.take_id FROM recording_mark m
                     LEFT JOIN song s ON s.id = m.song_id WHERE m.recording_id = %s ORDER BY m.start_seconds, m.id""", (args.id,))
    marks = cur.fetchall()
    print("Marks:" if marks else "No marks yet.")
    for i, a, b, label, note, song, take in marks:
        when = clock(a) + (f"-{clock(b)}" if b is not None else "")
        print(f"  [{i}] {when:>17}  {label or ''}{'  → ' + song if song else ''}{f' (take {take})' if take else ''}{'  ' + note if note else ''}")


def find_song(cur, ref):
    if ref.isdigit():
        cur.execute("SELECT id, title FROM song WHERE id = %s", (int(ref),))
    else:
        cur.execute("""SELECT id, title FROM song WHERE lower(title) = lower(%s)
                       UNION SELECT s.id, s.title FROM song_alt_title a JOIN song s ON s.id = a.song_id WHERE lower(a.title) = lower(%s)""",
                    (ref, ref))
    rows = cur.fetchall()
    if len(rows) == 1:
        return rows[0][0]
    if not rows:
        cur.execute("SELECT id, title FROM song WHERE title ILIKE '%%' || %s || '%%' ORDER BY title LIMIT 10", (ref,))
        rows = cur.fetchall()
    sys.exit(f"Which song is {ref!r}? Pass its id:\n" + "\n".join(f"  {i}  {t}" for i, t in rows) if rows else f"No song like {ref!r}.")


def check_take(cur, take_id):
    cur.execute("SELECT 1 FROM take WHERE id = %s", (take_id,))
    if not cur.fetchone():
        sys.exit(f"No take {take_id}.")
    return take_id


def cmd_set(cur, args):
    recording(cur, args.id)
    changes = {}
    for key in ("title", "kind", "location", "source", "notes"):
        val = getattr(args, key)
        if val is not None:
            changes[key] = val or None
    if args.date is not None:
        changes["recorded_on"] = args.date or None
    if args.project is not None:
        if args.project:
            cur.execute("SELECT id FROM project WHERE slug = %s OR lower(name) = lower(%s)", (args.project, args.project))
            row = cur.fetchone()
            if not row:
                cur.execute("SELECT slug FROM project ORDER BY slug")
                sys.exit("No such project. Projects: " + ", ".join(r[0] for r in cur.fetchall()))
            changes["project_id"] = row[0]
        else:
            changes["project_id"] = None
    if not changes:
        sys.exit("Nothing to set.")
    cur.execute("UPDATE recording SET " + ", ".join(f"{k} = %s" for k in changes) + " WHERE id = %s", (*changes.values(), args.id))
    print(f"Recording {args.id}: set " + ", ".join(changes))


def cmd_mark(cur, args):
    _, _, dur = recording(cur, args.id)
    a, b = span(args.time)
    if dur and a > float(dur):
        sys.exit(f"{clock(a)} is past the end of the file ({clock(dur)}).")
    song = find_song(cur, args.song) if args.song else None
    take = check_take(cur, args.take) if args.take else None
    cur.execute("""INSERT INTO recording_mark (recording_id, start_seconds, end_seconds, label, note, song_id, take_id)
                   VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id""", (args.id, a, b, args.label, args.note, song, take))
    print(f"Mark {cur.fetchone()[0]} at {clock(a)}{'-' + clock(b) if b is not None else ''}")


def cmd_edit_mark(cur, args):
    cur.execute("SELECT 1 FROM recording_mark WHERE id = %s", (args.mark_id,))
    if not cur.fetchone():
        sys.exit(f"No mark {args.mark_id}.")
    changes = {}
    if args.time:
        changes["start_seconds"], changes["end_seconds"] = span(args.time)
    if args.label is not None:
        changes["label"] = args.label or None
    if args.note is not None:
        changes["note"] = args.note or None
    if args.song is not None:
        changes["song_id"] = find_song(cur, args.song) if args.song else None
    if args.take is not None:
        changes["take_id"] = check_take(cur, int(args.take)) if args.take else None
    if not changes:
        sys.exit("Nothing to change.")
    cur.execute("UPDATE recording_mark SET " + ", ".join(f"{k} = %s" for k in changes) + " WHERE id = %s", (*changes.values(), args.mark_id))
    print(f"Mark {args.mark_id}: changed " + ", ".join(changes))


def cmd_unmark(cur, args):
    cur.execute("DELETE FROM recording_mark WHERE id = %s RETURNING id", (args.mark_id,))
    print(f"Deleted mark {args.mark_id}." if cur.fetchone() else f"No mark {args.mark_id}.")


def cmd_appear(cur, args):
    recording(cur, args.id)
    if args.mark:
        cur.execute("SELECT 1 FROM recording_mark WHERE id = %s AND recording_id = %s", (args.mark, args.id))
        if not cur.fetchone():
            sys.exit(f"Mark {args.mark} isn't on recording {args.id}.")
    person = project = None
    cur.execute("SELECT id FROM person WHERE lower(name) = lower(%s)", (args.name,))
    row = cur.fetchone()
    if row:
        person = row[0]
    else:
        cur.execute("SELECT id FROM project WHERE lower(name) = lower(%s) OR slug = %s", (args.name, args.name))
        row = cur.fetchone()
        if row:
            project = row[0]
        elif args.new:
            cur.execute("INSERT INTO person (name) VALUES (%s) RETURNING id", (args.name,))
            person = cur.fetchone()[0]
            print(f"New person: {args.name}")
        else:
            cur.execute("SELECT name FROM person WHERE name ILIKE '%%' || %s || '%%' ORDER BY name LIMIT 10", (args.name,))
            near = [r[0] for r in cur.fetchall()]
            sys.exit(f"Nobody named {args.name!r}." + (" Did you mean: " + ", ".join(near) + "?" if near else "")
                     + " Add --new to create them.")
    cur.execute("""INSERT INTO recording_appearance (recording_id, mark_id, person_id, project_id, role, note)
                   VALUES (%s, %s, %s, %s, %s, %s) RETURNING id""", (args.id, args.mark, person, project, args.role, args.note))
    print(f"Appearance {cur.fetchone()[0]}: {args.name}{' (' + args.role + ')' if args.role else ''}")


def cmd_unappear(cur, args):
    cur.execute("DELETE FROM recording_appearance WHERE id = %s RETURNING id", (args.appearance_id,))
    print(f"Deleted appearance {args.appearance_id}." if cur.fetchone() else f"No appearance {args.appearance_id}.")


# ---- extract: a range becomes an MP3 and a take ----------------------------------------------

ARCHIVE = os.path.realpath(os.environ.get("ARCHIVE_ROOT", "/archive"))
EXTRACTS = "archives/raw_extracts"       # under the archive root, beside the other collections' audio


def slugify(text):
    return re.sub(r"[^a-z0-9]+", "_", (text or "").lower()).strip("_")[:60] or "untitled"


def cmd_extract(cur, args):
    cur.execute("""SELECT m.recording_id, m.start_seconds, m.end_seconds, m.label, m.note, m.song_id, m.take_id,
                          r.file_path, coalesce(r.title, r.file_path), r.recorded_on, r.location, r.kind
                     FROM recording_mark m JOIN recording r ON r.id = m.recording_id WHERE m.id = %s""", (args.mark_id,))
    row = cur.fetchone()
    if not row:
        sys.exit(f"No mark {args.mark_id}.")
    rid, a, b, label, note, song_id, take_id, rel, rec_title, rec_on, rec_loc, rec_kind = row
    if b is None:
        sys.exit(f"Mark {args.mark_id} is a moment, not a range. Give it an end first: ./recordings.sh edit-mark {args.mark_id} {clock(a)}-END")
    if take_id:
        sys.exit(f"Mark {args.mark_id} was already extracted as take {take_id}.")

    if args.new_song:
        song_title = args.new_song
        song_id = None
    else:
        if args.song:
            song_id = find_song(cur, args.song)
        if not song_id:
            sys.exit("Which song is it? Pass --song TITLE|ID, or --new-song TITLE for a song that isn't in the library yet.")
        cur.execute("SELECT title FROM song WHERE id = %s", (song_id,))
        song_title = cur.fetchone()[0]
    version_id = None
    if song_id:
        if args.version:
            cur.execute("SELECT id FROM version WHERE song_id = %s AND label = %s", (song_id, args.version))
        else:
            cur.execute("SELECT id FROM version WHERE song_id = %s ORDER BY id LIMIT 1", (song_id,))
        r = cur.fetchone()
        if not r and args.version:
            cur.execute("SELECT coalesce(label, '(no label)') FROM version WHERE song_id = %s ORDER BY id", (song_id,))
            sys.exit(f"No version {args.version!r}. Versions: " + ", ".join(x[0] for x in cur.fetchall()))
        version_id = r[0] if r else None

    title = args.title or label or song_title
    name = f"rec{rid}_mark{args.mark_id}_{slugify(title)}.mp3"
    audio_path = f"{EXTRACTS}/{name}"
    out = os.path.join(ARCHIVE, audio_path)
    src = os.path.join(RAW, rel)
    print(f"{clock(a)}-{clock(b)} of {rec_title}\n  -> {audio_path}\n  -> take of {song_title!r}"
          f"{' (new song)' if not song_id else ''}, private")
    if args.dry_run:
        print("Dry run: nothing cut or saved.")
        return
    os.makedirs(os.path.dirname(out), exist_ok=True)
    if args.no_normalize:
        audio = ["-c:a", "libmp3lame", "-q:a", "2"]
    else:   # two passes, as ffmpeg-normalize does on import: measure the range, then bring it to -16 LUFS
        L = loudness(src, a, b)
        if not L or L["integrated_lufs"] is None:
            sys.exit("Could not measure the range's loudness (silent?). Use --no-normalize to cut it as it is.")
        r = L["raw"]
        audio = ["-af", f"loudnorm=I={TARGET_LUFS}:TP=-1.5:LRA=11:measured_I={r['input_i']}:measured_TP={r['input_tp']}"
                        f":measured_LRA={r['input_lra']}:measured_thresh={r['input_thresh']}:offset={r['target_offset']}:linear=true",
                 "-ar", "44100", "-c:a", "libmp3lame", "-b:a", "320k"]
        print(f"  normalizing: {L['integrated_lufs']:.1f} LUFS -> {TARGET_LUFS:g}")
    cut = subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", str(a), "-to", str(b), "-i", src, "-vn",
                          *audio, "-metadata", f"title={title}",
                          "-metadata", f"comment=From {rec_title}, {clock(a)}-{clock(b)}", out], capture_output=True, text=True)
    if cut.returncode or not os.path.isfile(out):
        sys.exit("ffmpeg failed: " + cut.stderr.strip())
    md5 = hashlib.md5(open(out, "rb").read()).hexdigest()
    dur = facts(out)["duration_seconds"]

    if not song_id:
        cur.execute("INSERT INTO song (title, notes) VALUES (%s, %s) RETURNING id", (song_title, f"First heard in raw recording {rid}."))
        song_id = cur.fetchone()[0]
        cur.execute("INSERT INTO song_project (song_id, project_id) SELECT %s, project_id FROM recording WHERE id = %s AND project_id IS NOT NULL",
                    (song_id, rid))
    if not version_id:
        cur.execute("INSERT INTO version (song_id) VALUES (%s) RETURNING id", (song_id,))
        version_id = cur.fetchone()[0]
    notes = "; ".join(x for x in (f"From {rec_title}, {clock(a)}-{clock(b)}", title if title != song_title else None, note) if x)
    cur.execute("""INSERT INTO take (version_id, kind, recorded_on, location, audio_path, audio_md5, duration_seconds, notes, source_ref, private)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, true) RETURNING id""",
                (version_id, args.kind, rec_on, rec_loc, audio_path, md5, dur, notes, f"recording-{rid}-mark-{args.mark_id}"))
    take = cur.fetchone()[0]
    cur.execute("""INSERT INTO take_credit (take_id, person_id, project_id, role, position)
                   SELECT %s, person_id, project_id, coalesce(role, 'performer'), row_number() OVER (ORDER BY mark_id NULLS FIRST, id)
                     FROM (SELECT DISTINCT ON (person_id, project_id, coalesce(role, 'performer')) *
                             FROM recording_appearance WHERE recording_id = %s AND (mark_id IS NULL OR mark_id = %s)
                            ORDER BY person_id, project_id, coalesce(role, 'performer'), id) a""", (take, rid, args.mark_id))
    credits = cur.rowcount
    cur.execute("UPDATE recording_mark SET take_id = %s, song_id = %s WHERE id = %s", (take, song_id, args.mark_id))
    print(f"Take {take} on song {song_id}, {clock(dur)}, {credits} credit{'' if credits == 1 else 's'}. Private: ./recordings.sh publish-take {take} to share it.")


def cmd_publish_take(cur, args):
    cur.execute("UPDATE take SET private = %s WHERE id = %s RETURNING id", (args.private, args.take_id))
    if not cur.fetchone():
        sys.exit(f"No take {args.take_id}.")
    print(f"Take {args.take_id} is now {'private (local only)' if args.private else 'public: it goes to jackiepuppet.com on the next publish'}.")



def cmd_loudness(cur, args):
    if args.all:
        cur.execute(f"""SELECT id, file_path FROM recording {'' if args.again else "WHERE media_info->'loudness' IS NULL"} ORDER BY id""")
    elif args.ids:
        cur.execute("SELECT id, file_path FROM recording WHERE id = ANY(%s) ORDER BY id", (args.ids,))
    else:
        sys.exit("Give recording ids, or --all.")
    rows = cur.fetchall()
    for rid, rel in rows:
        L = loudness(os.path.join(RAW, rel))
        if not L or L["integrated_lufs"] is None:
            print(f"{rid:>4}  could not measure (silent, or no audio)  {rel}")
            continue
        L = {k: v for k, v in L.items() if k != "raw"}
        cur.execute("UPDATE recording SET media_info = coalesce(media_info, '{}'::jsonb) || jsonb_build_object('loudness', %s::jsonb) WHERE id = %s",
                    (json.dumps(L), rid))
        conn_commit = getattr(cur, "connection", None)
        if conn_commit:
            conn_commit.commit()      # keep each result even if a later file fails
        gain = TARGET_LUFS - L["integrated_lufs"]
        print(f"{rid:>4}  {L['integrated_lufs']:6.1f} LUFS  peak {L['true_peak_db']:5.1f} dB  -> {gain:+5.1f} dB to reach {TARGET_LUFS:g}  {rel}")
    if not rows:
        print("Nothing to measure.")

def main():
    ap = argparse.ArgumentParser(description="Raw show and rehearsal recordings.", epilog=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("scan"); p.add_argument("folder", nargs="?"); p.add_argument("--dry-run", action="store_true")
    p.add_argument("--loudness", action="store_true")
    p = sub.add_parser("loudness"); p.add_argument("ids", nargs="*", type=int); p.add_argument("--all", action="store_true")
    p.add_argument("--again", action="store_true")
    sub.add_parser("list")
    p = sub.add_parser("show"); p.add_argument("id", type=int)
    p = sub.add_parser("set"); p.add_argument("id", type=int)
    for k in ("title", "kind", "date", "location", "source", "project", "notes"):
        p.add_argument(f"--{k}")
    p = sub.add_parser("mark"); p.add_argument("id", type=int); p.add_argument("time"); p.add_argument("label", nargs="?")
    p.add_argument("--note"); p.add_argument("--song"); p.add_argument("--take", type=int)
    p = sub.add_parser("edit-mark"); p.add_argument("mark_id", type=int); p.add_argument("time", nargs="?")
    for k in ("label", "note", "song", "take"):
        p.add_argument(f"--{k}")
    p = sub.add_parser("unmark"); p.add_argument("mark_id", type=int)
    p = sub.add_parser("appear"); p.add_argument("id", type=int); p.add_argument("name")
    p.add_argument("--role"); p.add_argument("--mark", type=int); p.add_argument("--note"); p.add_argument("--new", action="store_true")
    p = sub.add_parser("unappear"); p.add_argument("appearance_id", type=int)
    p = sub.add_parser("extract"); p.add_argument("mark_id", type=int)
    for k in ("song", "new-song", "version", "title"):
        p.add_argument(f"--{k}")
    p.add_argument("--kind", default="live", choices=["live", "multitrack"]); p.add_argument("--dry-run", action="store_true")
    p.add_argument("--no-normalize", action="store_true")
    p = sub.add_parser("publish-take"); p.add_argument("take_id", type=int); p.add_argument("--private", action="store_true")
    args = ap.parse_args()
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn, conn.cursor() as cur:
        globals()["cmd_" + args.cmd.replace("-", "_")](cur, args)


if __name__ == "__main__":
    main()
