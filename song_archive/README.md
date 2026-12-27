# Song archive

Postgres 16 database for the Song > Version > Take model, plus a read-only web UI. AI-DRAFT: names are placeholders.

```bash
docker compose up -d --build   # db on localhost:5434, UI on http://localhost:8090
docker compose down            # stop (data stays in the song_archive_data volume)
```

- `db/01-schema.sql` runs once, on first start with an empty volume. To rebuild from scratch: `docker compose down -v && docker compose up -d`.
- The UI connects as `archive_reader`, which can only SELECT.
- Admin connection: `psql postgresql://archive:archive@localhost:5434/song_archive`

## Loading the draft translation

`load_translation.py` loads `~/music-social/drafts/song-translation/song-model-translation.json` into an empty database (one transaction; refuses if songs already exist). The usage line is in its docstring. Credits go into `version.credits_as_written` verbatim; no people are created yet.

## Credits and the JackiePuppet catalog

- `link_credits.py` turns `version.credits_as_written` into people and credits (aliases and rules are at the top of the file). It refuses to run once the catalog is imported, since it rebuilds the person table.
- `import_catalog.py` imports the JackiePuppet catalog (songs, credits, characters, locations, settings, themes, title list). One-shot; usage in its docstring.
- `load_new_releases.py` adds releases archived on disk (`archives/*/*/metadata.json`) that aren't in the database yet. Rerunnable; `--dry-run` shows what it would do.
- `merge_songs.py "Keep Title" "Other Title"` merges duplicate songs (versions with matching lyrics combine; takes, credits and details move; other title becomes an alternate title).

## Public site (jackiepuppet.com)

A subset (Jackie Puppet Radio, songs, releases) is published as plain files, with no database on the server:

    python3 export_static.py                      # builds static_site/ for jackiepuppet.com/radio/ (UI must be running)
    RADIO=user@host:/path/to/radio ./deploy_static.sh   # uploads the site and any MP3s the server lacks
    RADIO=user@host:/path/to/radio ./publish.sh         # both steps at once

The radio stays "live" without a server: each browser works out what's playing from the program and the channel's start time.
Audio is served from the existing /radio/archives/ folder on jackiepuppet.com. The upload replaces only
index.html, songs/, releases/, data/ and art/ in /radio/; anything it overwrites is kept in /radio/_backup/<date-time>/.

### Channels

- Channel 3, Scrambled: `db/06-scrambled.sql`; `./rescramble.sh` reshuffles it.
- Channel 4, Sterniverse: `db/07-sterniverse.sql`, built from every song tagged with the Sterniverse theme or a theme under it
  (Howard Stern Show, Jackie Martling). Re-run it after tagging more songs:
  `docker compose exec -T db psql -U archive song_archive -f - < db/07-sterniverse.sql`
- Channel 5, The Bold & The Beautiful: `db/08-bold-and-beautiful.sql`, built the same way from that theme.
- Channel 6, Covers & Parodies: `db/09-covers.sql`, built the same way from the `covers` theme (songs by other writers, straight or with new lyrics).
- Channel 7, Slim's Pickin's: `db/10-slims-pickins.sql`, one take per song (the last one sent) from the `slims_pickins` collection, Jim's own sends to Brad and Joe (loaded with `load_strays.py /archive slims_pickins/<year>`).

Imported audio must be normalized like the email workflows do (EBU R128 to -16 LUFS, MP3 320k): after `load_strays.py`, run `normalize_takes.py <source_ref prefix>` (see its docstring).

### Character network

`./export_character_graph.sh` writes `character_graph.json`: every tagged character, the songs they're in,
the theme tree, and a link for each pair of characters who share a song (weight = shared songs).
The query is `ui/character_graph.sql`.

## Raw recordings (shows, rehearsals)

Raw audio and video files, mostly unexplored. One file can hold many songs, so the songs hang off **marks**:
a moment (`12:30`) or a range (`12:30-16:05`) with a label and a note, optionally linked to a song or a take.
**Appearances** say who is in a recording (or in one mark), with a free-text role. Date, location, source device
and project are optional. Schema: `db/10-recordings.sql`.

Files live in the raw media folder: `RAW_MEDIA_DIR` (default `../archives/raw`, i.e. `email_archiving/archives/raw`), mounted
read-only at `/raw`. To use a folder elsewhere, put `RAW_MEDIA_DIR=/path/to/folder` in `song_archive/.env` and run
`docker compose up -d ui`.

    ./recordings.sh scan [subfolder] [--dry-run]     # add new files; reads length, date and device from each file
    ./recordings.sh list
    ./recordings.sh set 3 --kind rehearsal --location "Jim's basement" --source "iPhone 12" --date 2019-05-04
    ./recordings.sh mark 3 12:30-16:05 "Twin Mops, take 2" --song "Twin Mops" --note "Brad drops the bridge"
    ./recordings.sh mark 3 1:02:10 "big laugh"
    ./recordings.sh appear 3 "Brad Kleiman" --role guitar            # --mark 7 for one mark only, --new to add a person
    ./recordings.sh show 3                                            # also edit-mark, unmark, unappear; --help for all

**Extract** cuts a marked range into an MP3 (`archives/raw_extracts/`) and adds it to the library as a take of a song:
the mark's song, `--song TITLE|ID`, or `--new-song TITLE`. People in the recording and in that mark become the take's credits.

    ./recordings.sh extract 7 --title "Twin Mops (basement, slow)"   # --dry-run first to see what it would do
    ./recordings.sh publish-take 1700                                 # let it go public on the next publish

**Loudness.** Raw files are as loud or quiet as they were recorded. `./recordings.sh loudness 3` (or `--all`, or
`scan --loudness`) measures a file the way the email import's normalizing does (EBU R128). The player's **Normalize**
button then plays it at -16 LUFS, the import's target, with a limiter so peaks don't clip (boost capped at +30 dB).
Only playback changes; the file stays as it is. `extract` normalizes its MP3 to -16 LUFS, 320k, like the import
(`--no-normalize` keeps it raw).

Extracted takes start **private** (`take.private`, `db/11-private-takes.sql`): they play in the local app, but the static
site leaves them out, `export_static.py` never uploads their audio, the channel scripts skip them, and a song heard only
in private takes is left off the public song list.

The UI lists them at `/recordings`. A recording's page plays the file (video or audio); click a mark to jump there
(a range stops at its end), and **Copy mark command** copies a `mark` command at the current time. Song pages list
the recordings where the song is marked. Recordings are local only: nothing here goes to jackiepuppet.com.

## Accounts (invite-only sign-in)

No public sign-up and no passwords: you invite people by email, and they sign in with a one-use link.
Schema: `db/12-accounts.sql` (`app_user`, `login_token`, `user_session`). Raw recordings need a signed-in user;
the rest of the local app stays open, and nothing about accounts reaches the static site.

    ./accounts.sh invite someone@example.com --name "Brad" --person "Brad Kleiman"   # --admin too, if wanted
    ./accounts.sh list
    ./accounts.sh disable someone@example.com                                       # and enable

- The invitation link works once, for 7 days. After that people sign in at `/login`: they enter their address and get a
  30-minute link. The link opens a page with a **Sign in** button (so mail scanners can't use it up), then a cookie keeps
  them signed in for 60 days. Signing in as someone tied to a person makes **Me** show that person.
- The app still reads as `archive_reader`. Sign-in writes go through `archive_app` (`DATABASE_WRITE_URL`), which can
  change only the three account tables.
- **Email** (`ui/mailer.py`), set in `song_archive/.env`: `MAIL_TRANSPORT=print` (default: the message and link are only
  printed, nothing is sent), `sendmail` (the local sendmail, as on playdoink.com and pickenchicken.com), or
  `smtp://host:port`. `MAIL_FROM` is the sender, `APP_BASE_URL` the address links point to. The invite command also
  prints the link, so you can pass it on yourself.
