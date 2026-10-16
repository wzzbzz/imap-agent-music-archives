"""Re-pair every release's pictures with the right tracks, using where each picture sits in the original email.

Each inline picture in the email HTML is matched to the song title that comes right before it.
Pictures before any song title become the release image. Pictures that were saved over each other
(same filename, e.g. Issue 74's nine "image.png") are re-saved under unique names.

Dry run (default) prints what would change. --apply writes metadata.json (backup: metadata.json.bak-images).

  python fix_images.py [--apply] [collection/release ...]
"""
import difflib, html as htmllib, json, re, shutil, sys
from pathlib import Path

REPO = Path(__file__).parent.resolve()
ARCH = REPO / "archives"
SKIP = {"halloween_files"}  # compiled from other releases, rebuilt by build_halloween_release.py
sys.path.insert(0, str(REPO))
from imap_tools import MailBox  # noqa: E402
from config import IMAP_SERVER, EMAIL_USER, EMAIL_PASS  # noqa: E402
from utils import slugify_filename  # noqa: E402  (how the pipeline names saved files)

APPLY = "--apply" in sys.argv
ONLY = [a for a in sys.argv[1:] if not a.startswith("--")]
OVERRIDES = json.loads((REPO / "image_overrides.json").read_text())
IMG_EXT = (".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp")


def norm(t):
    t = htmllib.unescape(t).lower().replace("’", "'").replace("'", "")
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", t)).strip()


def email_stream(msg):
    """Yield ('text', str) and ('img', cid) in document order."""
    h = re.sub(r"<(style|script|head)[^>]*>.*?</\1>", " ", msg.html or "", flags=re.S | re.I)
    pos = 0
    for m in re.finditer(r"<img[^>]*?src=[\"']cid:([^\"']+)[\"'][^>]*>", h, flags=re.I):
        yield "text", re.sub(r"<[^>]+>", " ", h[pos:m.start()])
        yield "img", m.group(1)
        pos = m.end()
    yield "text", re.sub(r"<[^>]+>", " ", h[pos:])


def title_keys(title):
    """Normalized forms of a track title to look for in the email text."""
    n = norm(re.sub(r"\(.*?\)", " ", title)) or norm(title)
    keys = {norm(title), n}
    if n.startswith("the "):
        keys.add(n[4:])
    if n.startswith("case of "):
        keys.add("the " + n)
    return {k for k in keys if len(k) >= 3}


def last_title_before(text, tracks):
    """Index into tracks of the title that appears last in text (None if none)."""
    best, best_pos = None, -1
    for i, t in enumerate(tracks):
        for k in title_keys(t["title"]):
            p = text.rfind(k)
            if p > best_pos:
                best, best_pos = i, p
    if best is not None and best_pos >= 0:
        return best
    # fuzzy fallback: compare the last ~12 words before the picture to each title
    tail = " ".join(text.split()[-12:])
    scores = [(max(difflib.SequenceMatcher(None, k, tail[-len(k) - 10:]).ratio() for k in title_keys(t["title"])), i)
              for i, t in enumerate(tracks)]
    s, i = max(scores) if scores else (0, None)
    return i if s >= 0.75 else None


def same_song(a, b):
    return difflib.SequenceMatcher(None, norm(a), norm(b)).ratio() >= 0.85


def fix_release(mb, rel):
    meta_p, raw_p = rel / "metadata.json", rel / "raw.json"
    meta, raw = json.loads(meta_p.read_text()), json.loads(raw_p.read_text())
    tracks = meta.get("tracks", [])
    uids = raw.get("uid") or []
    uids = [uids] if isinstance(uids, str) else uids
    mids = raw.get("message_id") or []
    mids = [mids] if isinstance(mids, str) else mids
    images_dir = rel / "images"

    # per title (in track order), the pictures found under it, in email order
    by_track = {i: [] for i in range(len(tracks))}
    release_image, notes, used_names = None, [], {}
    found_any = False
    for n, uid in enumerate(uids):
        msgs = []
        if n < len(mids):  # Message-IDs survive mailbox changes; UIDs don't
            msgs = list(mb.fetch(f'X-GM-RAW "rfc822msgid:\\"{mids[n]}\\""', mark_seen=False))
        if not msgs:
            msgs = list(mb.fetch(f"UID {uid}", mark_seen=False))
        if not msgs:
            notes.append(f"email {mids[n] if n < len(mids) else 'UID ' + uid} not found")
            continue
        found_any = True
        msg = msgs[0]
        cid_att = {}
        for a in msg.attachments:
            if a.content_id and a.filename and a.filename.lower().endswith(IMG_EXT):
                cid_att[a.content_id.strip("<>")] = a
        text = ""
        for kind, val in email_stream(msg):
            if kind == "text":
                text += " " + norm(val)
                continue
            att = cid_att.get(val)
            if not att:
                continue
            name = slugify_filename(att.filename)
            same = [n for n, b in used_names.items() if b == att.payload]
            if same:  # the same picture shown again: reuse its name
                name = same[0]
            elif name in used_names:  # a different picture with the same filename: give it its own name
                stem, ext = Path(name).stem, Path(name).suffix
                k = 2
                while f"{stem}_{k}{ext}" in used_names:
                    k += 1
                name = f"{stem}_{k}{ext}"
            used_names[name] = att.payload
            target = images_dir / name
            on_disk = target.exists() and target.read_bytes() == att.payload
            if not on_disk:
                notes.append(f"{'re-saved' if APPLY else 'would re-save'} {name}")
                if APPLY:
                    images_dir.mkdir(exist_ok=True)
                    target.write_bytes(att.payload)
            i = last_title_before(text, tracks)
            if i is None:
                release_image = release_image or name
            else:
                by_track[i].append(name)

    key = f"{rel.parent.name}/{rel.name}"
    if not found_any or not any(by_track.values()):
        if key not in OVERRIDES:
            notes.append("no pictures placed under song titles; left unchanged")
            return [], notes
        by_track = {i: [] for i in range(len(tracks))}
        keep_existing = True
    else:
        keep_existing = False

    # give each track its picture; versions of the same song share pictures in order
    new = {}
    groups = []
    for i, t in enumerate(tracks):
        for g in groups:
            if same_song(tracks[g[0]]["title"], t["title"]):
                g.append(i)
                break
        else:
            groups.append([i])
    for g in groups:
        pics = [p for i in g for p in by_track[i]]
        for n, i in enumerate(g):
            new[i] = by_track[i][0] if by_track[i] else (pics[min(n, len(pics) - 1)] if pics else None)
            if keep_existing:
                new[i] = tracks[i].get("track_image")

    # pairings checked by eye win
    ov = OVERRIDES.get(key, {})
    for i, t in enumerate(tracks):
        num = str(t.get("track_num", i + 1))
        if num in ov.get("tracks", {}):
            new[i] = ov["tracks"][num]
    if ov.get("release_image"):
        release_image = ov["release_image"]
        notes.append("applied hand-checked pairings")

    changes = []
    for i, t in enumerate(tracks):
        old = t.get("track_image")
        if (old or None) != new[i]:
            changes.append(f"  {t.get('track_num', i + 1):>2} {t['title'][:40]:40} {old} -> {new[i]}")
            t["track_image"] = new[i]
    if release_image and meta.get("release_image") != release_image:
        changes.append(f"  release image {meta.get('release_image')} -> {release_image}")
        meta["release_image"] = release_image

    if APPLY and changes:
        bak = rel / "metadata.json.bak-images"
        if not bak.exists():
            shutil.copy2(meta_p, bak)
        meta_p.write_text(json.dumps(meta, indent=2, ensure_ascii=False))
    return changes, notes


def main():
    rels = [p.parent for p in sorted(ARCH.glob("*/*/metadata.json")) if p.parent.parent.name not in SKIP]
    if ONLY:
        rels = [r for r in rels if any(str(r).endswith(o) or f"{r.parent.name}/{r.name}" == o for o in ONLY)]
    total = 0
    with MailBox(IMAP_SERVER).login(EMAIL_USER, EMAIL_PASS) as mb:
        mb.folder.set("[Gmail]/All Mail")
        for rel in rels:
            try:
                changes, notes = fix_release(mb, rel)
            except Exception as e:  # keep going; report at the end
                changes, notes = [], [f"ERROR {type(e).__name__}: {e}"]
            if changes or notes:
                print(f"\n== {rel.relative_to(ARCH)}")
                for c in changes:
                    print(c)
                for n in notes:
                    print("  note:", n)
            total += len(changes)
    print(f"\n{'Applied' if APPLY else 'Would make'} {total} changes across {len(rels)} releases.")


if __name__ == "__main__":
    main()
