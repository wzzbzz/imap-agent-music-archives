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

### Character network

`./export_character_graph.sh` writes `character_graph.json`: every tagged character, the songs they're in,
the theme tree, and a link for each pair of characters who share a song (weight = shared songs).
The query is `ui/character_graph.sql`.

## Raw recordings (shows, rehearsals)

Raw audio and video files, mostly unexplored. One file can hold many songs, so the songs hang off **marks**:
a moment (`12:30`) or a range (`12:30-16:05`) with a label and a note, optionally linked to a song or a take.
**Appearances** say who is in a recording (or in one mark), with a free-text role. Date, location, source device
and project are optional. Schema: `db/10-recordings.sql`.

Files live in the raw media folder: `RAW_MEDIA_DIR` (default `../raw_media`, i.e. `email_archiving/raw_media`), mounted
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

Extracted takes start **private** (`take.private`, `db/11-private-takes.sql`): they play in the local app, but the static
site leaves them out, `export_static.py` never uploads their audio, the channel scripts skip them, and a song heard only
in private takes is left off the public song list.

The UI lists them at `/recordings`. A recording's page plays the file (video or audio); click a mark to jump there
(a range stops at its end), and **Copy mark command** copies a `mark` command at the current time. Song pages list
the recordings where the song is marked. Recordings are local only: nothing here goes to jackiepuppet.com.
