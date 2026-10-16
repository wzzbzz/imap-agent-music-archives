#!/usr/bin/env python3
"""Send a new email (not a reply) from the Gmail account in config.py.

    .venv/bin/python send_email.py TO SUBJECT BODY_FILE [ATTACHMENT ...]

For replies to an existing thread, use send_reply.py.
"""
import smtplib
import sys
from email.message import EmailMessage
from pathlib import Path

from config import EMAIL_USER, EMAIL_PASS

to, subject, body_file, *attachments = sys.argv[1:]
msg = EmailMessage()
msg["From"] = EMAIL_USER
msg["To"] = to
msg["Subject"] = subject
msg.set_content(Path(body_file).read_text())
for a in attachments:
    p = Path(a)
    msg.add_attachment(p.read_bytes(), maintype="application", subtype="pdf" if p.suffix == ".pdf" else "octet-stream", filename=p.name)
with smtplib.SMTP_SSL("smtp.gmail.com", 465) as s:
    s.login(EMAIL_USER, EMAIL_PASS)
    s.send_message(msg)
print("sent to", to, "|", subject, "|", len(attachments), "attachment(s)")
