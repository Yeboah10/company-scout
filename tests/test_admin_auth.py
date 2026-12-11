import json
import time
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import httpx
import psycopg
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from google.auth import crypt, jwt

from backend import admin_identity
from backend.config import settings
from backend.main import app
from backend.migrate import apply_migrations
from backend.services import admin_auth, db, monitoring
from backend.services.auth import issue

ORIGIN = "https://scout.example.test"
CALLBACK = "/admin/auth/google/callback"


@pytest.fixture
def owner_config(monkeypatch):
    for name, value in {
        "admin_enabled": True,
        "database_url": settings.database_url or "postgresql://test.invalid/test",
        "admin_owner_email": "owner@example.test",
        "admin_owner_google_sub": "test-owner-001",
        "admin_session_secret": "test-only-signing-key-not-for-production",
        "admin_allowed_origin": ORIGIN,
        "admin_google_redirect_uri": ORIGIN + CALLBACK,
        "google_client_id": "test-google-client",
        "google_client_secret": "test-google-secret",
    }.items():
        monkeypatch.setattr(settings, name, value)
    return admin_auth.configuration()


@pytest.fixture
def owner_client(admin_db, owner_config):
    apply_migrations()
    return TestClient(app, base_url=ORIGIN)


def test_admin_disabled_hides_routes_and_assets(client):
    for path in ("/admin", "/admin/login", "/admin/api/v1/session", "/admin/assets/admin.css"):
        response = client.get(path, follow_redirects=False)
        assert response.status_code == 404
        assert response.headers["cache-control"] == "no-store"
    assert client.get("/static/admin_frontend/index.html").status_code == 404


@pytest.mark.parametrize("field,value", [
    ("admin_owner_google_sub", ""),
    ("admin_session_secret", "short"),
    ("admin_google_redirect_uri", ORIGIN + "/auth/google/callback"),
    ("admin_allowed_origin", "http://scout.example.test"),
    ("database_url", ""),
])
def test_incomplete_owner_configuration_hides_login(owner_config, client, monkeypatch, field, value):
    monkeypatch.setattr(settings, field, value)
    assert client.get("/admin/login").status_code == 404


def test_ordinary_session_has_no_owner_access(owner_config):
    client = TestClient(app, base_url=ORIGIN)
    client.cookies.set("scout_session", issue(owner_config.email))
    assert client.get("/admin", follow_redirects=False).headers["location"] == "/admin/login"
    assert client.get("/admin/api/v1/session").status_code == 401
    assert client.get("/admin/assets/session.js").status_code == 401
    assert client.get("/admin/login").status_code == 200
    assert client.get("/static/usage.html").status_code == 200


def test_admin_fails_closed_when_database_is_unavailable(owner_config, monkeypatch):
    def unavailable():
        raise psycopg.OperationalError("private connection settings")

    monkeypatch.setattr(db, "connect", unavailable)
    client = TestClient(app, base_url=ORIGIN)
    client.cookies.set("scout_admin_session", "a" * 43)
    response = client.get("/admin/api/v1/session")
    assert response.status_code == 503
    assert "private connection settings" not in response.text
    assert client.get("/admin/auth/google", follow_redirects=False).status_code == 503


def test_admin_monitoring_omits_callback_and_session_data(owner_config):
    payload = {
        "request": {
            "url": ORIGIN + CALLBACK + "?code=private-code",
            "query_string": "code=private-code",
            "cookies": {"session": "private-session"},
        },
        "exception": {"values": [{
            "stacktrace": {"frames": [{"vars": {"token": "private-session"}}]},
            "value": settings.admin_session_secret,
        }]},
        "breadcrumbs": {"values": [{"message": "private-code"}]},
    }

    event = monitoring._scrub(payload, None)

    assert event["request"] == {"url": ORIGIN + CALLBACK}
    assert "private" not in json.dumps(event)
    assert "[redacted]" in json.dumps(event)


@pytest.mark.parametrize("verified", [True, False])
def test_owner_provisioning_outputs_only_a_verified_subject(monkeypatch, capsys, verified):
    inputs = iter(["test-client", "owner@example.test"])
    monkeypatch.setattr("builtins.input", lambda _: next(inputs))
    monkeypatch.setattr(admin_identity, "getpass", lambda _: "id-token-fixture")
    monkeypatch.setattr(admin_identity, "verified_claims", lambda *_: {
        "sub": "test-owner", "email": "owner@example.test", "email_verified": verified,
    })
    if verified:
        admin_identity.main()
        assert capsys.readouterr().out == "ADMIN_OWNER_GOOGLE_SUB=test-owner\n"
    else:
        with pytest.raises(SystemExit, match="did not match"):
            admin_identity.main()
        assert not capsys.readouterr().out


@pytest.fixture(scope="module")
def signing_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.mark.parametrize("overrides, accepted", [
    ({}, True),
    ({"sub": "different"}, False),
    ({"email": "different@example.test"}, False),
    ({"email_verified": False}, False),
    ({"nonce": "other"}, False),
    ({"aud": "wrong-client"}, False),
    ({"azp": "wrong-client"}, False),
    ({"iss": "https://wrong.example.test"}, False),
    ({"exp": 1}, False),
])
def test_google_identity_checks(owner_config, signing_key, monkeypatch, overrides, accepted):
    private_key = signing_key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption(),
    )
    signer = crypt.RSASigner.from_string(private_key, key_id="test")
    public = signing_key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    now = int(time.time())
    claims = {
        "sub": owner_config.subject, "email": owner_config.email, "email_verified": True,
        "aud": owner_config.client_id, "iss": "https://accounts.google.com",
        "nonce": "nonce", "iat": now, "exp": now + 300,
    } | overrides
    token = jwt.encode(signer, claims).decode()

    def post(url, **kwargs):
        assert kwargs["data"]["code_verifier"] == "verifier"
        assert kwargs["data"]["redirect_uri"] == ORIGIN + CALLBACK
        return httpx.Response(200, json={"id_token": token}, request=httpx.Request("POST", url))

    def fetch_keys(*args, **kwargs):
        return SimpleNamespace(status=200, data=json.dumps({"test": public.decode()}).encode())

    monkeypatch.setattr(admin_auth.httpx, "post", post)
    monkeypatch.setattr(admin_auth, "GoogleRequest", lambda session: fetch_keys)
    assert admin_auth.verify_callback(owner_config, "mock-code", "nonce", "verifier") is accepted


def test_browser_binding_one_time_callback_and_logout(owner_client, owner_config, monkeypatch):
    monkeypatch.setattr(admin_auth, "verify_callback", lambda *args: True)
    start = owner_client.get("/admin/auth/google", follow_redirects=False)
    assert start.status_code == 303
    assert "HttpOnly" in start.headers["set-cookie"]
    assert "Secure" in start.headers["set-cookie"]
    google_query = parse_qs(urlsplit(start.headers["location"]).query)
    assert google_query["code_challenge_method"] == ["S256"]
    params = {"code": "synthetic-authorization-code", "state": google_query["state"][0]}

    other_browser = TestClient(app, base_url=ORIGIN)
    assert other_browser.get(CALLBACK, params=params).status_code == 403
    result = owner_client.get(CALLBACK, params=params, follow_redirects=False)
    assert result.status_code == 303
    assert result.headers["location"] == "/admin"
    assert owner_client.get(CALLBACK, params=params, follow_redirects=False).status_code == 403
    cookie = owner_client.cookies.get("scout_admin_session")

    page = owner_client.get("/admin")
    assert "Owner dashboard" in page.text
    assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
    session = owner_client.get("/admin/api/v1/session").json()
    assert session["email"] == owner_config.email
    assert cookie not in str(session)
    assert owner_client.post("/admin/api/v1/logout", headers={"Origin": ORIGIN}).status_code == 403
    csrf = {"X-CSRF-Token": session["csrf_token"]}
    assert owner_client.post(
        "/admin/api/v1/logout", headers=csrf | {"Origin": "https://other.example.test"},
    ).status_code == 403
    assert owner_client.post("/admin/api/v1/logout", headers=csrf | {"Origin": ORIGIN}).status_code == 204
    other_browser.cookies.set("scout_admin_session", cookie)
    assert other_browser.get("/admin/api/v1/session").status_code == 401

    with db.connect() as conn:
        assert conn.execute("SELECT token_hash FROM admin_sessions").fetchone()[0] == admin_auth.token_hash(cookie)
        assert conn.execute("SELECT action, outcome FROM admin_audit_logs ORDER BY id").fetchall() == [
            ("login", "invalid_state_or_code"), ("login", "success"),
            ("login", "invalid_state_or_code"), ("logout", "success"),
        ]


@pytest.mark.parametrize("change", ["idle", "expired", "rotated", "different-owner"])
def test_stale_owner_sessions_are_rejected(owner_client, owner_config, monkeypatch, change):
    token = admin_auth.issue_session(owner_config, "")
    owner_client.cookies.set("scout_admin_session", token)
    assert owner_client.get("/admin/api/v1/session").status_code == 200
    if change == "rotated":
        admin_auth.issue_session(owner_config, token)
    elif change == "different-owner":
        monkeypatch.setattr(settings, "admin_owner_google_sub", "different-owner")
    else:
        with db.connect() as conn:
            if change == "idle":
                conn.execute("UPDATE admin_sessions SET last_seen_at = now() - interval '1 hour'")
            else:
                conn.execute("UPDATE admin_sessions SET expires_at = now() - interval '1 second'")
    assert owner_client.get("/admin/api/v1/session").status_code == 401


def test_admin_login_attempts_are_rate_limited(owner_client, owner_config):
    assert owner_client.get("/admin/auth/google", follow_redirects=False).status_code == 303
    with db.connect() as conn:
        conn.execute("""
            INSERT INTO admin_auth_limits (action, client_hash, bucket, hits)
            SELECT action, client_hash, bucket + step, 10
            FROM admin_auth_limits CROSS JOIN generate_series(0, 1) AS step
            ON CONFLICT (action, client_hash, bucket) DO UPDATE SET hits = 10
        """)
    assert owner_client.get("/admin/auth/google", follow_redirects=False).status_code == 429
