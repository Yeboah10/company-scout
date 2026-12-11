ALTER TABLE users
    ADD COLUMN IF NOT EXISTS status TEXT NOT NULL DEFAULT 'active',
    ADD COLUMN IF NOT EXISTS session_version INTEGER NOT NULL DEFAULT 1,
    ADD COLUMN IF NOT EXISTS last_login_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS suspended_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS suspension_reason TEXT;

ALTER TABLE users ADD CONSTRAINT users_status_check CHECK (status IN ('active', 'suspended'));
ALTER TABLE companies ADD COLUMN IF NOT EXISTS industry TEXT;
ALTER TABLE scout_runs ADD COLUMN IF NOT EXISTS user_id BIGINT REFERENCES users(id) ON DELETE SET NULL;

CREATE INDEX IF NOT EXISTS scout_runs_user_time_idx ON scout_runs (user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS users_status_time_idx ON users (status, created_at DESC);
CREATE INDEX IF NOT EXISTS companies_country_idx ON companies (country);
CREATE INDEX IF NOT EXISTS companies_last_scouted_idx ON companies (last_scouted DESC);
