#!/usr/bin/env python3
"""Save emails by Message-ID: body text and attachments, read-only.

    .venv/bin/python fetch_by_message_id.py OUT_DIR MESSAGE_ID [MESSAGE_ID ...]

Writes OUT_DIR/<n>/email.txt and OUT_DIR/<n>/<attachment files> per email.
"""
import sys
from pathlib import Path

from imap_utils import fetch_emails

out = Path(sys.argv[1])
for n, mid in enumerate(sys.argv[2:], 1):
    mid = mid.strip("<>")
    for m in fetch_emails({"message_id": mid}):
        d = out / str(n)
        d.mkdir(parents=True, exist_ok=True)
        (d / "email.txt").write_text(
            f"Subject: {m.subject}\nFrom: {m.from_}\nDate: {m.date}\nMessage-ID: {mid}\n"
            f"Attachments: {[a.filename for a in m.attachments]}\n\n{m.text or m.html}"
        )
        for a in m.attachments:
            (d / Path(a.filename).name).write_bytes(a.payload)
        print(f"saved {n}: {m.subject} ({len(m.attachments)} attachments) -> {d}")
