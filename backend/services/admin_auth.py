"""Owner-only Google sign-in and database-backed sessions."""

import base64
import hashlib
import hmac
import json
import re
import secrets
from dataclasses import dataclass, field
from datetime import datetime
from functools import partial
from urllib.parse import urlencode, urlsplit

import httpx
import psycopg
import requests
from google.auth import exceptions as google_errors
from google.auth.transport.requests import Request as GoogleRequest
from google.oauth2 import id_token

from backend.config import settings
from backend.services import db, users

CALLBACK_PATH = "/admin/auth/google/callback"
GOOGLE_AUTHORIZE = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN = "https://oauth2.googleapis.com/token"
STATE_SECONDS = 300
TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]{43}")


@dataclass(frozen=True)
class OwnerConfig:
    email: str
    subject: str
    client_id: str
    client_secret: str = field(repr=False)
    secret: bytes = field(repr=False)
    origin: str
    redirect_uri: str
    ttl: int
    idle: int

    @property
    def fingerprint(self) -> str:
        config = json.dumps([
            self.email, self.subject, self.client_id, self.client_secret,
            self.origin, self.redirect_uri, self.ttl, self.idle,
        ])
        return self.sign("configuration", config)

    def sign(self, purpose: str, value: str) -> str:
        return hmac.new(self.secret, f"{purpose}:{value}".encode(), hashlib.sha256).hexdigest()


@dataclass(frozen=True)
class Session:
    token_hash: str
    expires_at: datetime


def configuration() -> OwnerConfig | None:
    email = users.normalise_email(settings.admin_owner_email)
    origin = settings.admin_allowed_origin
    ttl = settings.admin_session_ttl_minutes
    idle = settings.admin_session_idle_minutes
    if not (
        settings.admin_enabled and db.is_configured() and users.valid_email(email)
        and settings.admin_owner_google_sub and settings.google_client_id and settings.google_client_secret
        and len(settings.admin_session_secret.encode()) >= 32
        and 0 < idle <= ttl <= 480
    ):
        return None
    try:
        parsed = urlsplit(origin)
        if (
            parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
            or parsed.path or parsed.query or parsed.fragment
            or origin != f"https://{parsed.netloc}"
            or settings.admin_google_redirect_uri != origin + CALLBACK_PATH
        ):
            return None
    except ValueError:
        return None
    return OwnerConfig(
        email, settings.admin_owner_google_sub, settings.google_client_id,
        settings.google_client_secret, settings.admin_session_secret.encode(), origin,
        settings.admin_google_redirect_uri, ttl, idle,
    )


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def valid_token(token: str) -> bool:
    return TOKEN_PATTERN.fullmatch(token) is not None


def _audit(conn: psycopg.Connection, action: str, outcome: str, subject: str | None) -> None:
    conn.execute(
        "INSERT INTO admin_audit_logs (action, outcome, actor_subject) VALUES (%s, %s, %s)",
        (action, outcome, subject),
    )


def audit_denial(outcome: str) -> None:
    with db.connect() as conn:
        _audit(conn, "login", outcome, None)


def allow_attempt(config: OwnerConfig, phase: str, client: str) -> bool:
    with db.connect() as conn:
        row = conn.execute("""
            INSERT INTO admin_auth_limits (action, client_hash, bucket, hits)
            VALUES (%s, %s, floor(extract(epoch FROM now()) / 60)::bigint, 1)
            ON CONFLICT (action, client_hash, bucket) DO UPDATE
            SET hits = admin_auth_limits.hits + 1
            WHERE admin_auth_limits.hits < 10
            RETURNING hits
        """, (phase, config.sign("rate-limit", client))).fetchone()
        return row is not None


def begin_login(config: OwnerConfig) -> tuple[str, str]:
    state, browser, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(4))
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    with db.connect() as conn:
        conn.execute("""
            DELETE FROM admin_oauth_states WHERE state_hash IN (
                SELECT state_hash FROM admin_oauth_states WHERE expires_at <= now()
                ORDER BY expires_at LIMIT 100
            )
        """)
        conn.execute("""
            DELETE FROM admin_auth_limits WHERE (action, client_hash, bucket) IN (
                SELECT action, client_hash, bucket FROM admin_auth_limits
                WHERE bucket < floor(extract(epoch FROM now()) / 60)::bigint - 60
                ORDER BY bucket LIMIT 100
            )
        """)
        conn.execute("""
            INSERT INTO admin_oauth_states (state_hash, browser_hash, config_hash, nonce, verifier, expires_at)
            VALUES (%s, %s, %s, %s, %s, now() + %s * interval '1 second')
        """, (token_hash(state), token_hash(browser), config.fingerprint, nonce, verifier, STATE_SECONDS))
    query = urlencode({
        "client_id": config.client_id, "redirect_uri": config.redirect_uri,
        "response_type": "code", "scope": "openid email", "state": state,
        "nonce": nonce, "code_challenge": challenge, "code_challenge_method": "S256",
        "prompt": "select_account",
    })
    return f"{GOOGLE_AUTHORIZE}?{query}", browser


def consume_login(config: OwnerConfig, state: str, browser: str) -> tuple[str, str] | None:
    if not valid_token(state) or not valid_token(browser):
        return None
    with db.connect() as conn:
        return conn.execute("""
            DELETE FROM admin_oauth_states
            WHERE state_hash = %s AND browser_hash = %s AND config_hash = %s AND expires_at > now()
            RETURNING nonce, verifier
        """, (token_hash(state), token_hash(browser), config.fingerprint)).fetchone()


def verified_claims(token: str, client_id: str) -> dict:
    with requests.Session() as session:
        key_request = partial(GoogleRequest(session), timeout=8)
        return id_token.verify_oauth2_token(token, key_request, audience=client_id)


def verify_callback(config: OwnerConfig, code: str, nonce: str, verifier: str) -> bool:
    try:
        response = httpx.post(GOOGLE_TOKEN, data={
            "code": code, "client_id": config.client_id, "client_secret": config.client_secret,
            "redirect_uri": config.redirect_uri, "grant_type": "authorization_code",
            "code_verifier": verifier,
        }, timeout=8, follow_redirects=False)
        response.raise_for_status()
        token = response.json()["id_token"]
        if not isinstance(token, str):
            return False
        claims = verified_claims(token, config.client_id)
    except (httpx.HTTPError, google_errors.GoogleAuthError, ValueError, KeyError, TypeError):
        return False
    email = claims.get("email")
    return (
        claims.get("sub") == config.subject
        and claims.get("email_verified") is True
        and isinstance(email, str) and users.normalise_email(email) == config.email
        and claims.get("nonce") == nonce
        and claims.get("azp", config.client_id) == config.client_id
    )


def issue_session(config: OwnerConfig, previous_token: str) -> str:
    token = secrets.token_urlsafe(32)
    with db.connect() as conn:
        conn.execute("""
            UPDATE admin_sessions SET revoked_at = now() WHERE revoked_at IS NULL
              AND (config_hash <> %s OR token_hash = %s)
        """, (config.fingerprint, token_hash(previous_token)))
        conn.execute("""
            INSERT INTO admin_sessions (token_hash, owner_subject, config_hash, expires_at)
            VALUES (%s, %s, %s, now() + %s * interval '1 minute')
        """, (token_hash(token), config.subject, config.fingerprint, config.ttl))
        _audit(conn, "login", "success", config.subject)
    return token


def load_session(config: OwnerConfig, token: str) -> Session | None:
    if not valid_token(token):
        return None
    digest = token_hash(token)
    with db.connect() as conn:
        row = conn.execute("""
            UPDATE admin_sessions SET last_seen_at = now()
            WHERE token_hash = %s AND owner_subject = %s AND config_hash = %s AND revoked_at IS NULL
              AND expires_at > now() AND last_seen_at > now() - %s * interval '1 minute'
            RETURNING expires_at
        """, (digest, config.subject, config.fingerprint, config.idle)).fetchone()
        if row is None:
            conn.execute("""
                UPDATE admin_sessions SET revoked_at = now()
                WHERE token_hash = %s AND config_hash <> %s AND revoked_at IS NULL
            """, (digest, config.fingerprint))
            return None
    return Session(digest, row[0])


def revoke_session(config: OwnerConfig, session: Session) -> None:
    with db.connect() as conn:
        row = conn.execute("""
            UPDATE admin_sessions SET revoked_at = now()
            WHERE token_hash = %s AND revoked_at IS NULL
            RETURNING id
        """, (session.token_hash,)).fetchone()
        if row is not None:
            _audit(conn, "logout", "success", config.subject)
