"""Sends the app's email (invitations, sign-in links).

MAIL_TRANSPORT picks how:
  print            (default) write the message to the log instead of sending it: for trying things locally
  sendmail         hand it to the local sendmail, as playdoink.com and pickenchicken.com do (SENDMAIL_PATH, default /usr/sbin/sendmail)
  smtp://HOST:PORT a plain SMTP relay, e.g. smtp://host.docker.internal:25 for the Mac's own postfix, or a Mailpit
MAIL_FROM is the sender (default "Song archive <noreply@jackiepuppet.com>").
"""
import os
import smtplib
import subprocess
import sys
from email.message import EmailMessage
from email.utils import make_msgid
from urllib.parse import urlparse

FROM = os.environ.get("MAIL_FROM", "Song archive <noreply@jackiepuppet.com>")


def send(to, subject, text, html=None):
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = FROM, to, subject
    msg["Message-ID"] = make_msgid(domain=FROM.rsplit("@", 1)[-1].strip("> "))
    msg.set_content(text)
    if html:
        msg.add_alternative(html, subtype="html")
    how = os.environ.get("MAIL_TRANSPORT", "print")
    if how == "sendmail":
        path = os.environ.get("SENDMAIL_PATH", "/usr/sbin/sendmail")
        subprocess.run([path, "-t", "-i"], input=msg.as_bytes(), check=True, timeout=30)
    elif how.startswith("smtp://"):
        u = urlparse(how)
        with smtplib.SMTP(u.hostname, u.port or 25, timeout=30) as s:
            s.send_message(msg)
    else:
        print(f"---- email (MAIL_TRANSPORT=print, not sent) ----\nTo: {to}\nSubject: {subject}\n\n{text}\n----", file=sys.stderr, flush=True)
    return how
