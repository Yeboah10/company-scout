CREATE TABLE admin_sessions (
    id BIGSERIAL PRIMARY KEY,
    token_hash TEXT UNIQUE NOT NULL,
    owner_subject TEXT NOT NULL,
    config_hash TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_seen_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    expires_at TIMESTAMPTZ NOT NULL,
    revoked_at TIMESTAMPTZ
);
CREATE INDEX admin_sessions_expiry_idx ON admin_sessions (expires_at);

CREATE TABLE admin_audit_logs (
    id BIGSERIAL PRIMARY KEY,
    actor_subject TEXT,
    action TEXT NOT NULL,
    target_type TEXT,
    target_id TEXT,
    outcome TEXT NOT NULL,
    metadata JSONB NOT NULL DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX admin_audit_time_idx ON admin_audit_logs (created_at DESC);

CREATE TABLE admin_oauth_states (
    state_hash TEXT PRIMARY KEY,
    browser_hash TEXT NOT NULL,
    config_hash TEXT NOT NULL,
    nonce TEXT NOT NULL,
    verifier TEXT NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX admin_oauth_states_expiry_idx ON admin_oauth_states (expires_at);

CREATE TABLE admin_auth_limits (
    action TEXT NOT NULL,
    client_hash TEXT NOT NULL,
    bucket BIGINT NOT NULL,
    hits INTEGER NOT NULL,
    PRIMARY KEY (action, client_hash, bucket)
);
CREATE INDEX admin_auth_limits_bucket_idx ON admin_auth_limits (bucket);
