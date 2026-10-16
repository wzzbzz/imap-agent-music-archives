#!/usr/bin/env python3
"""Send a reply email from the Gmail account in config.py.

    .venv/bin/python send_reply.py TO SUBJECT IN_REPLY_TO BODY_FILE [ATTACHMENT ...]
"""
import smtplib
import sys
from email.message import EmailMessage
from pathlib import Path

from config import EMAIL_USER, EMAIL_PASS

to, subject, in_reply_to, body_file, *attachments = sys.argv[1:]
msg = EmailMessage()
msg["From"] = EMAIL_USER
msg["To"] = to
msg["Subject"] = subject
# Pass "-" as IN_REPLY_TO to start a new thread instead of replying.
if in_reply_to != "-":
    ref = f"<{in_reply_to.strip('<>')}>"
    msg["In-Reply-To"] = ref
    msg["References"] = ref
msg.set_content(Path(body_file).read_text())
for a in attachments:
    p = Path(a)
    msg.add_attachment(p.read_bytes(), maintype="application", subtype="pdf" if p.suffix == ".pdf" else "octet-stream", filename=p.name)
with smtplib.SMTP_SSL("smtp.gmail.com", 465) as s:
    s.login(EMAIL_USER, EMAIL_PASS)
    s.send_message(msg)
print("sent to", to, "|", subject, "|", len(attachments), "attachment(s)")
