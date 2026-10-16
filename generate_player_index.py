#!/usr/bin/env python3
"""
Generate a static JSON index of archived releases for player.html to browse.

Scans archives/<collection>/<release>/metadata.json generically (no dependency
on workflows.py), so it picks up any collection/release shape - bound volumes,
playlists, or named releases alike. Run this after archiving new emails,
then reload player.html to see the new releases.
"""

import json
import datetime
import re
from pathlib import Path

BASE_DIR = Path(__file__).parent.resolve()
ARCHIVES_DIR = BASE_DIR / "archives"
OUTPUT_PATH = ARCHIVES_DIR / "index.json"


def number_from_folder(folder_name):
    """Pull a trailing release number out of folder names like 'Issue_74' or
    'Volume_7'. Used as a sort fallback when metadata.json lacks release_number."""
    match = re.search(r'(\d+)$', folder_name)
    return int(match.group(1)) if match else None


def build_index():
    collections = {}
    search_tracks = []

    for metadata_path in sorted(ARCHIVES_DIR.glob("*/*/metadata.json")):
        release_dir = metadata_path.parent
        collection_name = release_dir.parent.name

        try:
            with open(metadata_path, "r") as f:
                metadata = json.load(f)
        except (json.JSONDecodeError, OSError) as e:
            print(f"⚠️  Skipping {metadata_path}: {e}")
            continue

        tracks = metadata.get("tracks", [])
        raw_path = release_dir / "raw.json"
        # raw.json is written once, when the release is first archived, and never
        # touched again by metadata/duration regeneration - so its mtime is a
        # reliable "when was this added to the archive" signal (unlike the email's
        # own Date header, which reflects when the newsletter was sent/written).
        added_at_path = raw_path if raw_path.exists() else metadata_path
        release_entry = {
            "dir": str(release_dir.relative_to(BASE_DIR)),
            "folder": release_dir.name,
            "release_number": metadata.get("release_number"),
            "release_image": metadata.get("release_image"),
            "track_count": len(tracks),
            "total_duration": sum(t.get("duration") or 0 for t in tracks),
            "added_at": added_at_path.stat().st_mtime,
        }

        # Prefer the human-readable title from raw.json when present
        # (named_release collections carry this; bound volumes don't).
        if raw_path.exists():
            try:
                with open(raw_path, "r") as f:
                    raw = json.load(f)
                if raw.get("release_title"):
                    release_entry["title"] = raw["release_title"]
                if raw.get("date"):
                    release_entry["date"] = raw["date"]
            except (json.JSONDecodeError, OSError):
                pass

        collections.setdefault(collection_name, []).append(release_entry)

        for i, track in enumerate(tracks):
            title = track.get("title") or ""
            lyrics = track.get("lyrics") or ""
            if not title and not lyrics:
                continue
            search_tracks.append({
                "dir": release_entry["dir"],
                "collection": collection_name,
                "release_folder": release_dir.name,
                "release_title": release_entry.get("title"),
                "track_num": track.get("track_num") or (i + 1),
                "title": title,
                "lyrics": lyrics,
            })

    def sort_key(r):
        number = r["release_number"]
        if number is None:
            number = number_from_folder(r["folder"])
        return (number is None, number, r["folder"])

    for releases in collections.values():
        releases.sort(key=sort_key)

    index = {
        "generated_at": datetime.datetime.now().isoformat(),
        "collections": [
            {"name": name, "releases": releases}
            for name, releases in sorted(collections.items())
        ],
        "tracks": search_tracks,
    }

    with open(OUTPUT_PATH, "w") as f:
        json.dump(index, f, indent=2)

    total_releases = sum(len(c["releases"]) for c in index["collections"])
    print(f"✅ Wrote {OUTPUT_PATH} — {len(index['collections'])} collections, {total_releases} releases, {len(search_tracks)} searchable tracks")


if __name__ == "__main__":
    build_index()
