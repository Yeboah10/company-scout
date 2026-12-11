"""Routing for the private owner dashboard."""

import hmac
from datetime import datetime
from pathlib import Path
from typing import Annotated

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse, Response
from pydantic import BaseModel

from backend.services import admin_auth

router = APIRouter(prefix="/admin", include_in_schema=False)
api = APIRouter(prefix="/api/v1")
FRONTEND = Path(__file__).resolve().parents[2] / "admin_frontend"
SESSION_COOKIE = "scout_admin_session"
BROWSER_COOKIE = "scout_admin_oauth"
COOKIE_OPTIONS = {"secure": True, "httponly": True, "samesite": "lax", "path": "/admin"}


def require_config() -> admin_auth.OwnerConfig:
    config = admin_auth.configuration()
    if config is None:
        raise HTTPException(404, "Not found")
    return config


Config = Annotated[admin_auth.OwnerConfig, Depends(require_config)]


def _session(request: Request, config: admin_auth.OwnerConfig) -> admin_auth.Session | None:
    try:
        return admin_auth.load_session(config, request.cookies.get(SESSION_COOKIE, ""))
    except psycopg.Error:
        raise HTTPException(503, "Owner sign-in is temporarily unavailable") from None


def require_owner(request: Request, config: Config) -> admin_auth.Session:
    session = _session(request, config)
    if session is None:
        raise HTTPException(401, "Owner sign-in required")
    return session


Owner = Annotated[admin_auth.Session, Depends(require_owner)]


def _allowed_attempt(request: Request, config: admin_auth.OwnerConfig, phase: str) -> None:
    client = request.client.host if request.client else "unknown"
    if not admin_auth.allow_attempt(config, phase, client):
        raise HTTPException(429, "Try again in a minute", headers={"Retry-After": "60"})


@router.get("")
def dashboard(request: Request, config: Config):
    if _session(request, config) is None:
        return RedirectResponse("/admin/login", status_code=303)
    return FileResponse(FRONTEND / "index.html")


@router.get("/login")
def login(config: Config):
    return FileResponse(FRONTEND / "login.html")


@router.get("/assets/admin.css")
def stylesheet(config: Config):
    return FileResponse(FRONTEND / "admin.css")


@router.get("/assets/session.js", dependencies=[Depends(require_owner)])
def session_script():
    return FileResponse(FRONTEND / "session.js")


@router.get("/auth/google")
def start_login(request: Request, config: Config):
    try:
        _allowed_attempt(request, config, "start")
        destination, browser_token = admin_auth.begin_login(config)
    except psycopg.Error:
        raise HTTPException(503, "Owner sign-in is temporarily unavailable") from None
    response = RedirectResponse(destination, status_code=303)
    response.set_cookie(BROWSER_COOKIE, browser_token, max_age=admin_auth.STATE_SECONDS, **COOKIE_OPTIONS)
    return response


@router.get("/auth/google/callback")
def callback(request: Request, config: Config):
    query = request.state.admin_callback_query
    try:
        _allowed_attempt(request, config, "callback")
        oauth = admin_auth.consume_login(
            config, query.get("state", ""), request.cookies.get(BROWSER_COOKIE, ""),
        )
        code = query.get("code")
        if not oauth or not code or len(query.getlist("state")) != 1 or len(query.getlist("code")) != 1:
            admin_auth.audit_denial("invalid_state_or_code")
            raise HTTPException(403, "Unable to sign in. Start again at /admin/login.")
        nonce, verifier = oauth
        if not admin_auth.verify_callback(config, code, nonce, verifier):
            admin_auth.audit_denial("identity_rejected")
            raise HTTPException(403, "Unable to sign in. Start again at /admin/login.")
        token = admin_auth.issue_session(config, request.cookies.get(SESSION_COOKIE, ""))
    except psycopg.Error:
        raise HTTPException(503, "Owner sign-in is temporarily unavailable") from None
    response = RedirectResponse("/admin", status_code=303)
    response.set_cookie(SESSION_COOKIE, token, max_age=config.ttl * 60, **COOKIE_OPTIONS)
    response.delete_cookie(BROWSER_COOKIE, **COOKIE_OPTIONS)
    return response


class SessionDetails(BaseModel):
    email: str
    csrf_token: str
    expires_at: datetime


@api.get("/session")
def session_details(config: Config, session: Owner) -> SessionDetails:
    return SessionDetails(
        email=config.email, csrf_token=config.sign("csrf", session.token_hash),
        expires_at=session.expires_at,
    )


def require_csrf(request: Request, config: Config, session: Owner) -> None:
    expected = config.sign("csrf", session.token_hash).encode()
    supplied = request.headers.get("X-CSRF-Token", "").encode()
    if request.headers.get("Origin") != config.origin or not hmac.compare_digest(expected, supplied):
        raise HTTPException(403, "Invalid request origin or security token")


@api.post("/logout", status_code=204, dependencies=[Depends(require_csrf)])
def logout(config: Config, session: Owner):
    try:
        admin_auth.revoke_session(config, session)
    except psycopg.Error:
        raise HTTPException(503, "Could not sign out. Try again.") from None
    response = Response(status_code=204)
    response.delete_cookie(SESSION_COOKIE, **COOKIE_OPTIONS)
    return response


router.include_router(api)
