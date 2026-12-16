"""AEGIS/SEC core API — initial authenticated project endpoint.

Deployment prerequisites: configured OIDC issuer/audience, validated JWKS,
a trusted organization-to-subject binding, and a DB role without RLS bypass.
This service does not execute security tests.
"""
import os
import uuid
from contextlib import contextmanager

import jwt
import psycopg
from fastapi import Depends, FastAPI, Header, HTTPException, status
from pydantic import BaseModel, Field
from jwt import PyJWKClient

ISSUER = os.environ["OIDC_ISSUER"].rstrip("/")
AUDIENCE = os.environ["OIDC_AUDIENCE"]
JWKS_URL = os.environ["OIDC_JWKS_URL"]
DB_URL = os.environ["DATABASE_URL"]
jwks = PyJWKClient(JWKS_URL, cache_jwk_set=True, lifespan=300)
app = FastAPI(title="AEGIS/SEC Core API", version="0.1.0", docs_url=None, redoc_url=None, openapi_url=None)


class CreateProject(BaseModel):
    name: str = Field(min_length=1, max_length=200)


def identity(authorization: str = Header(...)) -> dict:
    if not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Bearer token required")
    token = authorization[7:]
    try:
        signing_key = jwks.get_signing_key_from_jwt(token)
        claims = jwt.decode(
            token, signing_key.key, algorithms=["RS256", "ES256"],
            issuer=ISSUER, audience=AUDIENCE,
            options={"require": ["exp", "iss", "aud", "sub"]},
            leeway=30,
        )
        return claims
    except Exception:
        raise HTTPException(status_code=401, detail="Invalid access token")


def tenant_context(claims: dict = Depends(identity)) -> tuple[str, str]:
    # This claim MUST be provided by a trusted identity provider as an explicit
    # organization binding. Never allow a caller-controlled header to set it.
    org = claims.get("aegis_org_id")
    subject = claims.get("sub")
    try:
        tenant = str(uuid.UUID(org))
    except (ValueError, TypeError, AttributeError):
        raise HTTPException(status_code=403, detail="No trusted organization binding")
    return tenant, subject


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
