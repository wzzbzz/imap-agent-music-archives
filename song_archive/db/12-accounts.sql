-- Accounts (2026-12-27): invite-only sign-in by emailed link. No passwords, no public sign-up.
--
--   app_user      someone who can sign in, optionally tied to a person row (so "Me" knows who they are)
--   login_token   one-use links: an invitation (7 days) or a sign-in link (30 minutes). Only a hash is kept.
--   user_session  a signed-in browser (cookie). Only a hash is kept.
--
-- The app keeps reading as archive_reader. Sign-in writes go through archive_app, which can change only these tables.
-- Run once on the live database:
--   docker compose exec -T db psql -U archive song_archive -v app_password=app -f - < db/12-accounts.sql

BEGIN;

CREATE TABLE app_user (
    id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    email          text NOT NULL,
    display_name   text,
    person_id      bigint REFERENCES person(id) ON DELETE SET NULL,
    is_admin       boolean NOT NULL DEFAULT false,
    invited_by     bigint REFERENCES app_user(id),
    created_at     timestamptz NOT NULL DEFAULT now(),
    last_login_at  timestamptz,
    disabled_at    timestamptz
);
CREATE UNIQUE INDEX app_user_email_idx ON app_user (lower(email));

CREATE TABLE login_token (
    token_hash  text PRIMARY KEY,               -- sha256 of the token in the link
    user_id     bigint NOT NULL REFERENCES app_user(id) ON DELETE CASCADE,
    purpose     text NOT NULL CHECK (purpose IN ('invite', 'login')),
    created_at  timestamptz NOT NULL DEFAULT now(),
    expires_at  timestamptz NOT NULL,
    used_at     timestamptz
);
CREATE INDEX ON login_token (user_id, created_at);

CREATE TABLE user_session (
    token_hash    text PRIMARY KEY,             -- sha256 of the cookie value
    user_id       bigint NOT NULL REFERENCES app_user(id) ON DELETE CASCADE,
    created_at    timestamptz NOT NULL DEFAULT now(),
    expires_at    timestamptz NOT NULL,
    ended_at      timestamptz,
    user_agent    text
);
CREATE INDEX ON user_session (user_id);

GRANT SELECT ON app_user, login_token, user_session TO archive_reader;

\if :{?app_password} \else \set app_password app \endif
SELECT format('CREATE ROLE archive_app LOGIN PASSWORD %L', :'app_password')
 WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'archive_app') \gexec
GRANT CONNECT ON DATABASE song_archive TO archive_app;
GRANT USAGE ON SCHEMA public TO archive_app;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO archive_app;
GRANT INSERT, UPDATE ON app_user, login_token, user_session TO archive_app;

COMMIT;
