#!/bin/bash
# Creates a SELECT-only role for the UI, so the UI cannot change data.
set -e
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<-EOSQL
    CREATE ROLE archive_reader LOGIN PASSWORD '${READER_PASSWORD}';
    GRANT CONNECT ON DATABASE ${POSTGRES_DB} TO archive_reader;
    GRANT USAGE ON SCHEMA public TO archive_reader;
    GRANT SELECT ON ALL TABLES IN SCHEMA public TO archive_reader;
    ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO archive_reader;
EOSQL
