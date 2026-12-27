#!/usr/bin/env python3
"""Export the public subset of the song archive as a static site for jackiepuppet.com.

Reads the running UI (localhost:8090) with the X-Static-Base header, so pages come out with public
links, and writes plain files: no database or server code is needed where they are hosted.

    python3 export_static.py                      # -> static_site/, for jackiepuppet.com/radio/
    python3 export_static.py --base /radio/new --out static_site   # or somewhere else

What it writes (all under --out):
    index.html                    Jackie Puppet Radio (both channels, worked out "live" in the browser)
    songs/index.html, songs/<id>/index.html
    releases/index.html, releases/<id>/index.html
    data/channels.json, data/channels/<slug>.json, data/releases/<id>.json
    art/<hash>.jpg|png|svg        artwork, one copy per distinct image, shrunk to 600px
    audio_files.txt               every MP3 the site plays, as paths under the site's /radio/ folder

Audio is not copied: pages point at /radio/archives/..., where jackiepuppet.com already keeps the MP3s.
upload_audio.sh sends the ones that are missing.
"""
import argparse, hashlib, json, os, re, shutil, subprocess, sys, urllib.parse, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)          # email_archiving/, which holds archives/

ap = argparse.ArgumentParser()
ap.add_argument("--base", default="/radio", help="the site's path on jackiepuppet.com")
ap.add_argument("--audio-root", default="/radio/", help="URL folder that holds archives/... on jackiepuppet.com")
ap.add_argument("--ui", default="http://localhost:8090")
ap.add_argument("--out", default=os.path.join(HERE, "static_site"))
ap.add_argument("--verbose", "-v", action="store_true", help="show progress while building")
args = ap.parse_args()
BASE = args.base.rstrip("/")


def get(path):
    req = urllib.request.Request(args.ui + path, headers={"X-Static-Base": BASE})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read(), r.headers.get("content-type", "")


def text(path):
    return get(path)[0].decode()


def psql(sql):
    out = subprocess.run(["docker", "compose", "exec", "-T", "db", "psql", "-U", "archive", "song_archive", "-tAF", "\t", "-c", sql],
                         cwd=HERE, check=True, capture_output=True, text=True).stdout
    return [line.split("\t") for line in out.splitlines() if line]


# ---- Collect pages and data, still with the app's /audio/<take> and /art/take/<take> URLs ----
files = {}                                   # path under --out -> text
files["index.html"] = text("/radio")
songs_html = text("/")
files["songs/index.html"] = songs_html
files["releases/index.html"] = text("/releases")
files["collections/index.html"] = text("/collections")
for slug in sorted(set(re.findall(r'href="/collections/([a-z0-9_]+)"', files["collections/index.html"]))):
    files[f"collections/{slug}/index.html"] = text(f"/collections/{slug}")

channels = [c["channel"]["slug"] for c in json.loads(text("/api/channels"))]
files["data/channels.json"] = json.dumps(channels)
files["data/search.json"] = text("/api/search-index")
files["characters/index.html"] = text("/characters")
files["data/characters.json"] = text("/api/character-graph")
for slug in channels:
    files[f"data/channels/{slug}.json"] = text(f"/api/channels/{slug}/program")

release_ids = [r["id"] for r in json.loads(text("/api/releases"))]
for rid in release_ids:
    files[f"releases/{rid}/index.html"] = text(f"/releases/{rid}")
    r = json.loads(text(f"/api/releases/{rid}"))
    for t in r["tracks"]:
        t["image_url"] = f"/art/take/{t['take_id']}"
    files[f"data/releases/{rid}.json"] = json.dumps(r, default=str)

song_ids = sorted({int(i) for i in re.findall(r'href="/songs/(\d+)"', songs_html)})
for n, sid in enumerate(song_ids, 1):
    files[f"songs/{sid}/index.html"] = text(f"/songs/{sid}")
    if args.verbose and n % 200 == 0:
        print(f"  songs {n}/{len(song_ids)}", file=sys.stderr)
log = (lambda *a, **k: print(*a, **k)) if args.verbose else (lambda *a, **k: None)
log(f"pages: {len(song_ids)} songs, {len(release_ids)} releases, {len(channels)} channels", file=sys.stderr)

# ---- Audio: /audio/<take> -> the MP3's place on jackiepuppet.com ----
audio = {int(i): p for i, p in psql("SELECT id, audio_path FROM take WHERE audio_path IS NOT NULL AND NOT private")   # private takes never upload}
used_audio = set()


def audio_url(m):
    p = audio.get(int(m.group(1)))
    if not p:
        return ""
    used_audio.add(p)
    return args.audio_root + urllib.parse.quote(p)


# ---- Art: fetch each take's artwork once, keep one copy per distinct image ----
art_dir = os.path.join(args.out, "art")
if os.path.isdir(args.out):
    shutil.rmtree(args.out)
os.makedirs(art_dir)
with open(os.path.join(art_dir, "default.svg"), "wb") as f:   # for pages that show the default card directly
    f.write(get("/art/default")[0])
art = {}
by_hash = {}
takes_with_art = sorted({int(i) for body in files.values() for i in re.findall(r"/art/take/(\d+)", body)})
for tid in takes_with_art:
    try:
        data, ctype = get(f"/art/take/{tid}")
    except urllib.error.HTTPError:          # e.g. a song with no takes at all: use the default card
        data, ctype = get("/art/default")
    h = hashlib.sha1(data).hexdigest()[:12]
    if h not in by_hash:
        ext = {"image/png": "png", "image/jpeg": "jpg", "image/gif": "gif", "image/webp": "webp", "image/svg+xml": "svg"}.get(ctype.split(";")[0], "jpg")
        name = f"{h}.{ext}"
        path = os.path.join(art_dir, name)
        with open(path, "wb") as f:
            f.write(data)
        if ext in ("png", "jpg") and shutil.which("sips"):   # shrink to a 600px JPEG (macOS sips)
            jpg = os.path.join(art_dir, f"{h}.jpg")
            subprocess.run(["sips", "-Z", "600", "-s", "format", "jpeg", "-s", "formatOptions", "80", path, "--out", jpg], capture_output=True)
            if os.path.isfile(jpg):
                if jpg != path:
                    os.remove(path)
                name = f"{h}.jpg"
        by_hash[h] = name
    art[tid] = f"{BASE}/art/{by_hash[h]}"
log(f"art: {len(by_hash)} images for {len(art)} takes", file=sys.stderr)

# ---- Rewrite links and write everything out ----
def rewrite(body):
    body = re.sub(r"/audio/(\d+)", audio_url, body)
    body = re.sub(r"/art/take/(\d+)", lambda m: art.get(int(m.group(1)), ""), body)
    body = re.sub(r'href="/(songs|releases)/(\d+)"', lambda m: f'href="{BASE}/{m.group(1)}/{m.group(2)}/"', body)
    body = re.sub(r'href="/collections(/[a-z0-9_]+)?"', lambda m: f'href="{BASE}/collections{m.group(1) or ""}/"', body)
    body = body.replace('href="/characters"', f'href="{BASE}/characters/"')
    body = body.replace('src="/art/default"', f'src="{BASE}/art/default.svg"')
    # Link previews can't show SVG: songs with only the default card use the radio's own preview picture.
    body = re.sub(r'<meta property="og:image" content="[^"]*\.svg">',
                  '<meta property="og:image" content="https://www.jackiepuppet.com/radio/images/sonic-twist-radio-og-letterbox.png">', body)
    return body


for rel, body in files.items():
    path = os.path.join(args.out, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(rewrite(body))

# Tell browsers to re-check the site's data and pages on each visit (cheap: Apache answers "not modified"),
# so a publish shows up at once instead of after the browser's own guess at how long to keep old copies.
for d in ("data", "songs", "releases", "collections", "characters"):
    with open(os.path.join(args.out, d, ".htaccess"), "w") as f:
        f.write('<IfModule mod_headers.c>\n  <FilesMatch "\\.(json|html)$">\n    Header set Cache-Control "no-cache"\n  </FilesMatch>\n</IfModule>\n')

with open(os.path.join(args.out, "audio_files.txt"), "w") as f:
    f.write("\n".join(sorted(used_audio)) + "\n")
missing = [p for p in sorted(used_audio) if not os.path.isfile(os.path.join(REPO, p))]
size = sum(os.path.getsize(os.path.join(dp, n)) for dp, _, ns in os.walk(args.out) for n in ns)
print(f"wrote {args.out}: {size / 1e6:.1f} MB, {len(used_audio)} audio files referenced"
      + (f", {len(missing)} not found locally" if missing else ""), file=sys.stderr)
