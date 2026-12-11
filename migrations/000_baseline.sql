-- Snapshot of the existing service schemas. Preserve existing tables and rows.
CREATE TABLE IF NOT EXISTS users (
    id              BIGSERIAL PRIMARY KEY,
    email           TEXT UNIQUE NOT NULL,
    password_hash   TEXT NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS companies (
    id              BIGSERIAL PRIMARY KEY,
    slug            TEXT UNIQUE NOT NULL,
    name            TEXT NOT NULL,
    country         TEXT,
    website         TEXT,
    first_seen      TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_scouted    TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS scout_runs (
    id              BIGSERIAL PRIMARY KEY,
    company_id      BIGINT REFERENCES companies(id) ON DELETE CASCADE,
    owner           TEXT,
    query           TEXT NOT NULL,
    share_key       TEXT NOT NULL,
    company_name    TEXT,
    company_country TEXT,
    interest_score      NUMERIC(4,2),
    reachability_score  NUMERIC(4,2),
    verdict             TEXT,
    coverage_covered    INTEGER,
    coverage_total      INTEGER,
    claims_count        INTEGER,
    sources_count       INTEGER,
    duration_seconds    NUMERIC(8,2),
    brief           JSONB NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS scout_runs_share_key_idx ON scout_runs (share_key);
CREATE INDEX IF NOT EXISTS scout_runs_company_time_idx
    ON scout_runs (company_id, created_at DESC);
CREATE INDEX IF NOT EXISTS scout_runs_time_idx ON scout_runs (created_at DESC);

CREATE TABLE IF NOT EXISTS notes (
    id          BIGSERIAL PRIMARY KEY,
    share_key   TEXT NOT NULL,
    user_email  TEXT NOT NULL,
    body        TEXT NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS notes_key_idx ON notes (share_key, created_at DESC);

CREATE TABLE IF NOT EXISTS outreach_drafts (
    id              BIGSERIAL PRIMARY KEY,
    share_key       TEXT NOT NULL,
    person_name     TEXT NOT NULL,
    person_email    TEXT NOT NULL,
    contact_tier    TEXT NOT NULL,
    subject         TEXT NOT NULL,
    body            TEXT NOT NULL,
    evidence        JSONB NOT NULL,
    status          TEXT NOT NULL DEFAULT 'draft',
    owner           TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    sent_at         TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS outreach_drafts_share_key_idx
    ON outreach_drafts (share_key);
