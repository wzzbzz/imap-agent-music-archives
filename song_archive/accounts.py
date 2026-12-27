"""Accounts for the song archive: invite-only, sign-in by emailed link.

Run through the wrapper, from song_archive/:   ./accounts.sh <command> ...

  invite EMAIL [--name N] [--person NAME] [--admin]   create the account (if new) and email an invitation link (7 days)
  list                                                every account: last sign-in, admin, disabled
  disable EMAIL / enable EMAIL                        stop or allow sign-in (disable also ends their sessions)

Email goes out the way MAIL_TRANSPORT says (ui/mailer.py): print (default: shown here, not sent), sendmail, or smtp://host:port.
The link is also printed here, so you can pass it on yourself.
"""
import argparse
import hashlib
import os
import secrets
import sys

import psycopg

sys.path.insert(0, "/app")   # the UI's mailer.py
import mailer  # noqa: E402

BASE_URL = os.environ.get("APP_BASE_URL", "http://localhost:8090").rstrip("/")


def find_person(cur, name):
    cur.execute("SELECT id FROM person WHERE lower(name) = lower(%s)", (name,))
    row = cur.fetchone()
    if not row:
        cur.execute("SELECT name FROM person WHERE name ILIKE '%%' || %s || '%%' ORDER BY name LIMIT 8", (name,))
        near = [r[0] for r in cur.fetchall()]
        sys.exit(f"Nobody named {name!r}." + (" Did you mean: " + ", ".join(near) + "?" if near else ""))
    return row[0]


def cmd_invite(cur, args):
    email = args.email.strip()
    if "@" not in email:
        sys.exit("That doesn't look like an email address.")
    person = find_person(cur, args.person) if args.person else None
    cur.execute("SELECT id, disabled_at FROM app_user WHERE lower(email) = lower(%s)", (email,))
    row = cur.fetchone()
    if row and row[1]:
        sys.exit(f"{email} is disabled. ./accounts.sh enable {email} first.")
    if row:
        uid = row[0]
        cur.execute("""UPDATE app_user SET display_name = coalesce(%s, display_name), person_id = coalesce(%s, person_id),
                              is_admin = is_admin OR %s WHERE id = %s""", (args.name, person, args.admin, uid))
    else:
        cur.execute("INSERT INTO app_user (email, display_name, person_id, is_admin) VALUES (%s, %s, %s, %s) RETURNING id",
                    (email, args.name, person, args.admin))
        uid = cur.fetchone()[0]
    token = secrets.token_urlsafe(32)
    cur.execute("""INSERT INTO login_token (token_hash, user_id, purpose, expires_at)
                   VALUES (%s, %s, 'invite', now() + interval '7 days')""", (hashlib.sha256(token.encode()).hexdigest(), uid))
    link = f"{BASE_URL}/auth?token={token}"
    hello = f"Hi {args.name},\n\n" if args.name else "Hi,\n\n"
    how = mailer.send(email, "You're invited to the song archive",
                      hello + "You've been invited to the song archive: the songs, takes, and raw show and rehearsal recordings.\n\n"
                      f"Open this link to sign in:\n\n{link}\n\nIt works once, for the next 7 days. After that, sign in any time at "
                      f"{BASE_URL}/login with this email address.")
    print(f"Invited {email} ({'sent by ' + how if how != 'print' else 'NOT emailed: MAIL_TRANSPORT=print'}).\nLink: {link}")


def cmd_list(cur, args):
    cur.execute("""SELECT u.email, coalesce(u.display_name, p.name, ''), u.is_admin, u.last_login_at, u.disabled_at
                     FROM app_user u LEFT JOIN person p ON p.id = u.person_id ORDER BY u.created_at""")
    rows = cur.fetchall()
    for email, name, admin, last, off in rows:
        print(f"{email:36} {name:22} {'admin' if admin else '':5}  {'last in ' + last.strftime('%Y-%m-%d') if last else 'never signed in':20}"
              f"{'  DISABLED' if off else ''}")
    if not rows:
        print("No accounts yet. ./accounts.sh invite EMAIL")


def cmd_disable(cur, args, on=False):
    cur.execute(f"UPDATE app_user SET disabled_at = {'NULL' if on else 'now()'} WHERE lower(email) = lower(%s) RETURNING id", (args.email,))
    row = cur.fetchone()
    if not row:
        sys.exit(f"No account for {args.email}.")
    if not on:
        cur.execute("UPDATE user_session SET ended_at = now() WHERE user_id = %s AND ended_at IS NULL", (row[0],))
    print(f"{args.email} {'can sign in again' if on else 'is disabled and signed out everywhere'}.")


def main():
    ap = argparse.ArgumentParser(description="Song archive accounts.", epilog=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("invite"); p.add_argument("email"); p.add_argument("--name"); p.add_argument("--person")
    p.add_argument("--admin", action="store_true")
    sub.add_parser("list")
    sub.add_parser("disable").add_argument("email")
    sub.add_parser("enable").add_argument("email")
    args = ap.parse_args()
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn, conn.cursor() as cur:
        if args.cmd == "enable":
            cmd_disable(cur, args, on=True)
        else:
            globals()["cmd_" + args.cmd](cur, args)


if __name__ == "__main__":
    main()
