"""AEGIS/SEC local single-admin authentication for Stage 06 development deployment."""
import hashlib
import hmac
import os
import time
import uuid
import secrets
from datetime import datetime, timedelta, timezone
from contextlib import contextmanager

import jwt
import psycopg
from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response, status
from pydantic import BaseModel, Field

DB_URL = os.environ["DATABASE_URL"]
LOCAL_USERNAME = os.environ["LOCAL_USERNAME"]
LOCAL_PASSWORD_SALT = bytes.fromhex(os.environ["LOCAL_PASSWORD_SALT"])
LOCAL_PASSWORD_HASH = bytes.fromhex(os.environ["LOCAL_PASSWORD_HASH"])
LOCAL_ORG_ID = str(uuid.UUID(os.environ["LOCAL_ORG_ID"]))
JWT_SIGNING_KEY = os.environ["JWT_SIGNING_KEY"]
if len(JWT_SIGNING_KEY) < 43:
    raise RuntimeError("JWT_SIGNING_KEY too short")
JWT_ISSUER = "aegis-core-local"
JWT_AUDIENCE = "aegis-core"
TOKEN_MINUTES = 30
SESSION_COOKIE = "__Host-kalisec_session"
MAX_FAILURES = 5
LOCK_SECONDS = 900
_failed_attempts = 0
_locked_until = 0.0

app = FastAPI(title="AEGIS/SEC Core API", version="0.2.0", docs_url=None, redoc_url=None, openapi_url=None)


class CreateProject(BaseModel):
    name: str = Field(min_length=1, max_length=200)


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=1024)


@app.post("/v1/auth/login")
def login(payload: LoginRequest, response: Response):
    global _failed_attempts, _locked_until
    now = time.monotonic()
    if now < _locked_until:
        raise HTTPException(status_code=429, detail="Too many login attempts")
    proposed = hashlib.pbkdf2_hmac("sha256", payload.password.encode("utf-8"), LOCAL_PASSWORD_SALT, 600000)
    username_matches = hmac.compare_digest(payload.username.encode("utf-8"), LOCAL_USERNAME.encode("utf-8"))
    if not (username_matches and hmac.compare_digest(proposed, LOCAL_PASSWORD_HASH)):
        _failed_attempts += 1
        if _failed_attempts >= MAX_FAILURES:
            _locked_until = now + LOCK_SECONDS
            _failed_attempts = 0
        raise HTTPException(status_code=401, detail="Invalid credentials")
    _failed_attempts = 0
    _locked_until = 0.0
    issued = datetime.now(timezone.utc)
    token = jwt.encode({
        "iss": JWT_ISSUER,
        "aud": JWT_AUDIENCE,
        "sub": LOCAL_USERNAME,
        "aegis_org_id": LOCAL_ORG_ID,
        "iat": issued,
        "nbf": issued,
        "exp": issued + timedelta(minutes=TOKEN_MINUTES),
        "jti": str(uuid.uuid4()),
    }, JWT_SIGNING_KEY, algorithm="HS256")
    response.set_cookie(
        key=SESSION_COOKIE, value=token,
        max_age=TOKEN_MINUTES * 60, httponly=True,
        secure=True, samesite="strict", path="/",
    )
    response.headers["Cache-Control"] = "no-store"
    return {"access_token": token, "token_type": "bearer", "expires_in": TOKEN_MINUTES * 60}


def identity(request: Request, authorization: str = Header(default="")) -> dict:
    bearer = authorization[7:] if authorization.startswith("Bearer ") else None
    cookie_token = request.cookies.get(SESSION_COOKIE)
    token = bearer or cookie_token
    if not token:
        raise HTTPException(status_code=401, detail="Authentication required")
    # Cookie authentication requires a same-origin request on state changes.
    # Bearer requests are handled independently (not subject to browser CSRF).
    if not bearer and request.method not in {"GET", "HEAD", "OPTIONS"}:
        origin = request.headers.get("origin", "")
        if origin != "https://kalisec.ashalholding.com" or request.headers.get("x-kalisec-request") != "1":
            raise HTTPException(status_code=403, detail="Cross-origin or CSRF request blocked")
    try:
        claims = jwt.decode(
            token, JWT_SIGNING_KEY,
            algorithms=["HS256"], issuer=JWT_ISSUER, audience=JWT_AUDIENCE,
            options={"require": ["iss", "aud", "sub", "iat", "nbf", "exp", "jti"]},
            leeway=10,
        )
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail="Invalid or expired access token")
    if claims.get("sub") != LOCAL_USERNAME or claims.get("aegis_org_id") != LOCAL_ORG_ID:
        raise HTTPException(status_code=401, detail="Invalid token subject")
    return claims


@app.get("/v1/auth/session")
def session_info(response: Response, claims: dict = Depends(identity)):
    response.headers["Cache-Control"] = "no-store"
    return {"authenticated": True, "username": claims["sub"], "expires_at": claims["exp"]}


@app.post("/v1/auth/logout")
def logout(response: Response):
    response.delete_cookie(SESSION_COOKIE, path="/", secure=True, httponly=True, samesite="strict")
    response.headers["Cache-Control"] = "no-store"
    return {"signed_out": True}


def tenant_context(claims: dict = Depends(identity)) -> tuple[str, str]:
    return LOCAL_ORG_ID, LOCAL_USERNAME


@contextmanager
def scoped_connection(org_id: str):
    with psycopg.connect(DB_URL, connect_timeout=5) as conn:
        with conn.transaction():
            with conn.cursor() as cursor:
                cursor.execute("SELECT set_config('aegis.organization_id', %s, true)", (org_id,))
            yield conn


@app.get("/health/live")
def live():
    return {"status": "alive"}


@app.get("/v1/projects")
def list_projects(ctx: tuple[str, str] = Depends(tenant_context)):
    org_id, sub = ctx
    with scoped_connection(org_id) as conn:
        # Authorization is intentionally denied until a role assignment exists.
        with conn.cursor() as cur:
            cur.execute("""
                SELECT EXISTS(
                    SELECT 1 FROM identity.users u
                    JOIN identity.role_assignments r
                      ON r.organization_id=u.organization_id AND r.user_id=u.id
                    WHERE u.organization_id=%s AND u.external_subject=%s
                      AND u.status='active'
                      AND r.role_key IN ('org_admin','assessor','viewer')
                )
            """, (org_id, sub))
            if not cur.fetchone()[0]:
                raise HTTPException(status_code=403, detail="Insufficient permissions")
            cur.execute("""
                SELECT id::text, name, status, created_at
                FROM assessment.projects ORDER BY created_at DESC LIMIT 100
            """)
            rows = cur.fetchall()
            return {"projects": [
                {"id": r[0], "name": r[1], "status": r[2], "created_at": r[3].isoformat()}
                for r in rows
            ]}


@app.post("/v1/projects", status_code=status.HTTP_201_CREATED)
def create_project(payload: CreateProject, ctx: tuple[str, str] = Depends(tenant_context)):
    org_id, sub = ctx
    with scoped_connection(org_id) as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT u.id FROM identity.users u
                JOIN identity.role_assignments r
                  ON r.organization_id=u.organization_id AND r.user_id=u.id
                WHERE u.organization_id=%s AND u.external_subject=%s
                  AND u.status='active'
                  AND r.role_key IN ('org_admin','assessor')
                LIMIT 1
            """, (org_id, sub))
            owner = cur.fetchone()
            if not owner:
                raise HTTPException(status_code=403, detail="Insufficient permissions")
            cur.execute("""
                INSERT INTO assessment.projects(organization_id,name,owner_user_id)
                VALUES (%s,%s,%s) RETURNING id::text
            """, (org_id, payload.name, owner[0]))
            new_id = cur.fetchone()[0]
            cur.execute("""
                INSERT INTO audit.events(organization_id,actor_subject,event_type,resource_reference)
                VALUES (%s,%s,'project.created',%s)
            """, (org_id, sub, new_id))
            return {"id": new_id, "status": "draft"}
