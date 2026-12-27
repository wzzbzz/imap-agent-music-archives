"""Normalize the audio of imported takes the way the email workflows do (workflows.py defaults):
EBU R128 loudness to -16 LUFS, re-encoded as MP3 at 320k, using normalize_audio.py.

Usage (from email_archiving/, with ffmpeg and ffmpeg-normalize + psycopg installed):
  DATABASE_URL=postgresql://archive:archive@localhost:5434/song_archive \
    python song_archive/normalize_takes.py slims_pickins/2020 [--dry-run]

Takes whose source_ref starts with the given prefix are normalized in place (a non-MP3 becomes .mp3 and its
audio_path is updated); audio_md5 and duration_seconds are refreshed. Done files are listed in
archives/<prefix>/normalized.json so a re-run skips them.
"""
import os, sys, json, hashlib, subprocess
import psycopg

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)
from normalize_audio import normalize_audio  # noqa: E402

PREFIX = sys.argv[1]
DRY = "--dry-run" in sys.argv
LUFS, BITRATE = -16.0, "320k"
done_path = os.path.join(ROOT, "archives", PREFIX, "normalized.json")
done = set(json.load(open(done_path))) if os.path.exists(done_path) else set()

with psycopg.connect(os.environ["DATABASE_URL"]) as conn, conn.cursor() as cur:
    cur.execute("SELECT id, audio_path FROM take WHERE source_ref LIKE %s AND audio_path IS NOT NULL ORDER BY id",
                (PREFIX + "/%",))
    todo = [(i, p) for i, p in cur.fetchall() if p not in done]
    print(f"{len(todo)} takes to normalize ({len(done)} already done)")
    for tid, path in todo:
        src = os.path.join(ROOT, path)
        out = os.path.splitext(path)[0] + ".mp3"
        if DRY:
            print(f"  would normalize take {tid}: {path}")
            continue
        if not normalize_audio(src, output_format="mp3", target_lufs=LUFS, bitrate=BITRATE):
            print(f"  FAILED take {tid}: {path}")
            continue
        dst = os.path.join(ROOT, out)
        md5 = hashlib.md5(open(dst, "rb").read()).hexdigest()
        dur = float(subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                                             "-of", "csv=p=0", dst]).strip())
        cur.execute("UPDATE take SET audio_path = %s, audio_md5 = %s, duration_seconds = %s WHERE id = %s",
                    (out, md5, round(dur, 2), tid))
        conn.commit()
        done.add(out)
        json.dump(sorted(done), open(done_path, "w"), indent=1)
