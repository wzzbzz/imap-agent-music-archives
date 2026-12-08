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
