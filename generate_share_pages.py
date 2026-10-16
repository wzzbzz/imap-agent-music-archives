#!/usr/bin/env python3
"""
Generate static share pages with Open Graph / Twitter Card tags for the player.

Link-preview crawlers (iMessage, Slack, Discord, Facebook, X) don't run
JavaScript, so player.html can't give them per-track titles or images. This
writes one small HTML page per release and per track:

    share/<collection>/<release>/index.html   -> the release
    share/<collection>/<release>/<track>.html -> one track

Each page carries the tags for that release/track and sends people on to the
matching player.html?dir=...&track=... view. The player's Share button links
to these pages.

Crawlers need absolute URLs, so set PLAYER_BASE_URL in .env to the public
address of the folder that holds player.html, e.g.
    PLAYER_BASE_URL=https://example.com/player/

Run after generate_player_index.py:
    python generate_share_pages.py [--base-url URL]
"""
import argparse
import html
import json
import os
import shutil
import struct
from pathlib import Path
from urllib.parse import quote, urlencode

from collection_display import COLLECTION_DISPLAY

try:
    from dotenv import load_dotenv
except ImportError:  # python-dotenv isn't in requirements.txt; read KEY=VALUE lines ourselves
    def load_dotenv(path):
        if Path(path).exists():
            for line in Path(path).read_text().splitlines():
                key, sep, value = line.partition("=")
                if sep and not key.strip().startswith("#"):
                    os.environ.setdefault(key.strip(), value.strip().strip("'\""))

BASE_DIR = Path(__file__).parent.resolve()
ARCHIVES_DIR = BASE_DIR / "archives"
INDEX_PATH = ARCHIVES_DIR / "index.json"
SHARE_DIR = BASE_DIR / "share"
SITE_NAME = "Jackie Puppet Band"
DESCRIPTION_LIMIT = 200


def title_case(slug):
    """Same as titleCase() in player.js."""
    words = str(slug).replace("-", " ").replace("_", " ").split()
    return " ".join(w[:1].upper() + w[1:] for w in words)


def format_duration(seconds):
    if not seconds:
        return None
    seconds = int(seconds)
    return f"{seconds // 60}:{seconds % 60:02d}"


def image_size(path):
    """(width, height) for PNG, GIF and JPEG files, or None."""
    try:
        with open(path, "rb") as f:
            head = f.read(26)
            if head[:8] == b"\x89PNG\r\n\x1a\n":
                return struct.unpack(">II", head[16:24])
            if head[:6] in (b"GIF87a", b"GIF89a"):
                return struct.unpack("<HH", head[6:10])
            if head[:2] == b"\xff\xd8":
                f.seek(2)
                while True:
                    marker = f.read(2)
                    if len(marker) < 2 or marker[0] != 0xFF:
                        return None
                    if marker[1] in (0xC0, 0xC1, 0xC2):
                        f.read(3)
                        h, w = struct.unpack(">HH", f.read(4))
                        return w, h
                    length = struct.unpack(">H", f.read(2))[0]
                    f.seek(length - 2, 1)
    except (OSError, struct.error):
        pass
    return None


def shorten(text, limit=DESCRIPTION_LIMIT):
    text = " ".join(str(text).split())
    if len(text) <= limit:
        return text
    return text[: limit - 1].rsplit(" ", 1)[0] + "…"


def url_path(*parts):
    return "/".join(quote(str(p)) for p in parts)


def render_page(*, title, description, page_url, player_url, og_type,
                image_url=None, image_size_px=None, image_alt=None,
                audio_url=None, duration=None, release_url=None):
    e = lambda s: html.escape(str(s), quote=True)  # noqa: E731
    tags = [
        ("og:site_name", SITE_NAME),
        ("og:type", og_type),
        ("og:title", title),
        ("og:description", description),
        ("og:url", page_url),
    ]
    large = False
    if image_url:
        tags.append(("og:image", image_url))
        if image_url.startswith("https://"):
            tags.append(("og:image:secure_url", image_url))
        if image_size_px:
            tags += [("og:image:width", image_size_px[0]), ("og:image:height", image_size_px[1])]
            large = image_size_px[0] >= 300 and image_size_px[1] >= 157
        tags.append(("og:image:alt", image_alt or title))
    if audio_url:
        tags += [("og:audio", audio_url), ("og:audio:type", "audio/mpeg")]
        if audio_url.startswith("https://"):
            tags.append(("og:audio:secure_url", audio_url))
    if duration:
        tags.append(("music:duration", int(duration)))
    if release_url:
        tags.append(("music:album", release_url))

    twitter = [
        ("twitter:card", "summary_large_image" if large else "summary"),
        ("twitter:title", title),
        ("twitter:description", description),
    ]
    if image_url:
        twitter += [("twitter:image", image_url), ("twitter:image:alt", image_alt or title)]

    meta = "\n".join(f'<meta property="{e(k)}" content="{e(v)}">' for k, v in tags)
    meta += "\n" + "\n".join(f'<meta name="{e(k)}" content="{e(v)}">' for k, v in twitter)
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{e(title)}</title>
<meta name="description" content="{e(description)}">
<link rel="canonical" href="{e(page_url)}">
{meta}
<script>location.replace({json.dumps(player_url)});</script>
</head>
<body>
<p><a href="{e(player_url)}">{e(title)}</a></p>
</body>
</html>
"""


def main():
    load_dotenv(BASE_DIR / ".env")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base-url", default=os.getenv("PLAYER_BASE_URL"),
                        help="Public URL of the folder holding player.html (default: PLAYER_BASE_URL)")
    parser.add_argument("--out", default=str(SHARE_DIR), help="Output folder (default: share/)")
    args = parser.parse_args()
    if not args.base_url:
        parser.error("set PLAYER_BASE_URL in .env or pass --base-url")
    base = args.base_url
    if base.rstrip("/").endswith(".html"):  # accept the player page's own URL too
        base = base.rstrip("/").rsplit("/", 1)[0]
    base = base.rstrip("/") + "/"
    out = Path(args.out)

    index = json.loads(INDEX_PATH.read_text())
    display = COLLECTION_DISPLAY

    if out.exists():
        shutil.rmtree(out)
    pages = 0

    for collection in index.get("collections", []):
        cname = collection["name"]
        cdisplay = display.get(cname, {})
        collection_name = cdisplay.get("name") or title_case(cname)
        artist = cdisplay.get("artist") or SITE_NAME

        for release in collection.get("releases", []):
            rdir = release["dir"]  # e.g. archives/sonic_twist/Issue_74
            release_dir = BASE_DIR / rdir
            meta_path = release_dir / "metadata.json"
            if not meta_path.exists():
                continue
            metadata = json.loads(meta_path.read_text())
            tracks = metadata.get("tracks", [])
            folder = release["folder"]
            release_label = release.get("title") or folder
            release_title = f"{collection_name}: {title_case(release_label)}"

            share_rel = Path(*Path(rdir).parts[1:])  # drop the leading "archives"
            page_dir = out / share_rel
            page_dir.mkdir(parents=True, exist_ok=True)
            release_page_url = base + url_path("share", *share_rel.parts) + "/"

            def image_for(name):
                if not name:
                    return None, None
                name = str(name)
                if name.startswith("/"):
                    name = name[1:]
                if name.startswith("images/"):
                    name = name[len("images/"):]
                path = release_dir / "images" / name
                if not path.exists():
                    return None, None
                return base + url_path(*Path(rdir).parts, "images", name), image_size(path)

            release_image_url, release_image_size = image_for(metadata.get("release_image"))
            if not release_image_url:  # fall back to the first track picture
                for t in tracks:
                    release_image_url, release_image_size = image_for(t.get("track_image"))
                    if release_image_url:
                        break

            total = format_duration(release.get("total_duration"))
            listing = ", ".join(t.get("title", "") for t in tracks[:6] if t.get("title"))
            release_desc = shorten(
                f"{artist} · {len(tracks)} tracks" + (f" · {total}" if total else "")
                + (f". {listing}" + ("…" if len(tracks) > 6 else "") if listing else "")
            )
            (page_dir / "index.html").write_text(render_page(
                title=release_title,
                description=release_desc,
                page_url=release_page_url,
                player_url=base + "player.html?" + urlencode({"dir": rdir}),
                og_type="music.album",
                image_url=release_image_url,
                image_size_px=release_image_size,
                image_alt=release_title,
            ))
            pages += 1

            for i, track in enumerate(tracks):
                num = track.get("track_num") or i + 1
                title = track.get("title") or f"Track {num}"
                image_url, size = image_for(track.get("track_image"))
                if not image_url:
                    image_url, size = release_image_url, release_image_size
                lyrics = (track.get("lyrics") or "").strip()
                bits = [f"{collection_name} · {title_case(release_label)}"]
                if format_duration(track.get("duration")):
                    bits.append(format_duration(track.get("duration")))
                if track.get("credits"):
                    bits.append(str(track["credits"]))
                desc = " · ".join(bits)
                if lyrics:
                    desc += " — " + " / ".join(l.strip() for l in lyrics.splitlines()[:4] if l.strip())
                audio = track.get("audio_file")
                (page_dir / f"{num}.html").write_text(render_page(
                    title=f"{title} — {artist}",
                    description=shorten(desc),
                    page_url=release_page_url + quote(f"{num}.html"),
                    player_url=base + "player.html?" + urlencode({"dir": rdir, "track": num}),
                    og_type="music.song",
                    image_url=image_url,
                    image_size_px=size,
                    image_alt=title,
                    audio_url=base + url_path(*Path(rdir).parts, "audio", audio) if audio else None,
                    duration=track.get("duration"),
                    release_url=release_page_url,
                ))
                pages += 1

    print(f"✅ Wrote {pages} share pages to {out} (base URL {base})")


if __name__ == "__main__":
    main()
