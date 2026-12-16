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

app = FastAPI(title="KALIL/SEC Core API", version="0.2.0", docs_url=None, redoc_url=None, openapi_url=None)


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
    name = " ".join(payload.name.split())
    if not name:
        raise HTTPException(status_code=422, detail="Project name is required")
    if len(name) > 200:
        raise HTTPException(status_code=422, detail="Project name is too long")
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
            # Serialize project creation per tenant, preventing concurrent
            # requests from inserting the same normalized project name.
            cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s), hashtext(%s))",
                        ("aegis-project-name", org_id))
            cur.execute("""
                SELECT id FROM assessment.projects
                WHERE organization_id=%s AND lower(regexp_replace(btrim(name),'[[:space:]]+',' ','g'))=lower(%s)
                LIMIT 1
            """, (org_id, name))
            if cur.fetchone():
                raise HTTPException(status_code=409, detail="A project with this name already exists")
            cur.execute("""
                INSERT INTO assessment.projects(organization_id,name,owner_user_id)
                VALUES (%s,%s,%s) RETURNING id::text
            """, (org_id, name, owner[0]))
            new_id = cur.fetchone()[0]
            cur.execute("""
                INSERT INTO audit.events(organization_id,actor_subject,event_type,resource_reference)
                VALUES (%s,%s,'project.created',%s)
            """, (org_id, sub, new_id))
            return {"id": new_id, "status": "draft"}


@app.delete("/v1/projects/{project_id}")
def delete_project(project_id: uuid.UUID, ctx: tuple[str, str] = Depends(tenant_context)):
    org_id, sub = ctx
    with scoped_connection(org_id) as conn:
        with conn.cursor() as cur:
            # Destructive actions are reserved for organization administrators.
            cur.execute("""
                SELECT EXISTS(
                    SELECT 1 FROM identity.users u
                    JOIN identity.role_assignments r
                      ON r.organization_id=u.organization_id AND r.user_id=u.id
                    WHERE u.organization_id=%s AND u.external_subject=%s
                      AND u.status='active' AND r.role_key='org_admin'
                )
            """, (org_id, sub))
            if not cur.fetchone()[0]:
                raise HTTPException(status_code=403, detail="Only organization admins can delete projects")
            # Lock the specific project to prevent concurrent delete/create races.
            cur.execute("""
                SELECT name FROM assessment.projects
                WHERE organization_id=%s AND id=%s FOR UPDATE
            """, (org_id, project_id))
            project = cur.fetchone()
            if not project:
                raise HTTPException(status_code=404, detail="Project not found")
            cur.execute("""
                SELECT EXISTS(
                    SELECT 1 FROM assessment.applications
                    WHERE organization_id=%s AND project_id=%s
                )
            """, (org_id, project_id))
            if cur.fetchone()[0]:
                raise HTTPException(status_code=409, detail="Cannot delete a project with registered applications")
            # Keep the audited deletion transactional. Any other FK references
            # are deliberately protected by PostgreSQL and prevent deletion.
            try:
                # Nested transaction creates a savepoint so a foreign-key
                # violation can be converted to 409 without aborting the
                # surrounding tenant-scoped transaction.
                with conn.transaction():
                    cur.execute("""
                        DELETE FROM assessment.projects
                        WHERE organization_id=%s AND id=%s
                        RETURNING id
                    """, (org_id, project_id))
            except psycopg.errors.ForeignKeyViolation:
                raise HTTPException(status_code=409, detail="Project is referenced by other records and cannot be deleted")
            cur.execute("""
                INSERT INTO audit.events(organization_id,actor_subject,event_type,resource_reference)
                VALUES (%s,%s,'project.deleted',%s)
            """, (org_id, sub, str(project_id)))
            return {"deleted": True, "id": str(project_id)}


# STAGE 09 ADVANCED PORTAL — PostgreSQL-backed inventory.
# Each request is authenticated, role-authorized and tenant-scoped by RLS.
from typing import Literal
from psycopg.errors import ForeignKeyViolation

class CreateApplication(BaseModel):
    project_id: uuid.UUID
    name: str = Field(min_length=1, max_length=200)
    surface: Literal["web", "rest", "soap"]
    environment: str = Field(default="UAT", min_length=1, max_length=40)
    target_reference: str = Field(min_length=1, max_length=512)

class CreateOperation(BaseModel):
    application_id: uuid.UUID
    method: str = Field(min_length=1, max_length=32)
    path: str = Field(min_length=1, max_length=1024)
    operation_name: str = Field(min_length=1, max_length=200)

def require_portal_role(conn, org_id: str, subject: str, write: bool = False):
    allowed = ("org_admin", "assessor") if write else ("org_admin", "assessor", "viewer")
    with conn.cursor() as cur:
        cur.execute("""
            SELECT EXISTS(
                SELECT 1 FROM identity.users u JOIN identity.role_assignments ra
                  ON ra.organization_id = u.organization_id AND ra.user_id = u.id
                WHERE u.organization_id=%s AND u.external_subject=%s
                  AND u.status='active' AND ra.role_key = ANY(%s)
            )
        """, (org_id, subject, list(allowed)))
        if not cur.fetchone()[0]:
            raise HTTPException(status_code=403, detail="Insufficient permissions")

def portal_audit(cur, org_id: str, subject: str, event: str, ref: str):
    cur.execute("""
        INSERT INTO audit.events(organization_id,actor_subject,event_type,resource_reference)
        VALUES (%s,%s,%s,%s)
    """, (org_id,subject,event,ref))

@app.get("/v1/portal/overview")
def portal_overview(ctx: tuple[str,str] = Depends(tenant_context)):
    org_id, subject = ctx
    with scoped_connection(org_id) as conn:
        require_portal_role(conn,org_id,subject)
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM assessment.projects")
            projects = cur.fetchone()[0]
            cur.execute("SELECT count(*) FROM assessment.applications")
            applications = cur.fetchone()[0]
            cur.execute("SELECT surface, count(*) FROM assessment.applications GROUP BY surface")
            surfaces = dict(cur.fetchall())
            cur.execute("SELECT count(*) FROM assessment.operations")
            operations = cur.fetchone()[0]
            cur.execute("SELECT count(*) FROM assessment.test_cases")
            tests = cur.fetchone()[0]
            return {
                "projects": projects, "applications": applications,
                "web": surfaces.get("web",0), "rest":surfaces.get("rest",0),
                "soap":surfaces.get("soap",0), "operations":operations,
                "test_cases":tests,
            }

@app.get("/v1/applications")
def list_applications(surface: Literal["web","rest","soap"] | None = None, ctx: tuple[str,str] = Depends(tenant_context)):
    org_id, subject = ctx
    with scoped_connection(org_id) as conn:
        require_portal_role(conn,org_id,subject)
        with conn.cursor() as cur:
            cur.execute("""
                SELECT a.id::text, a.project_id::text, a.name, a.surface,
                       a.environment, a.target_reference, a.status, p.name,
                       a.created_at
                FROM assessment.applications a
                JOIN assessment.projects p ON p.organization_id=a.organization_id
                    AND p.id=a.project_id
                WHERE (%s::text IS NULL OR a.surface=%s)
                ORDER BY a.created_at DESC LIMIT 200
            """, (surface,surface))
            return {"applications":[{
                "id":r[0],"project_id":r[1],"name":r[2],"surface":r[3],
                "environment":r[4],"target_reference":r[5],"status":r[6],
                "project_name":r[7],"created_at":r[8].isoformat()
            } for r in cur.fetchall()]}

@app.post("/v1/applications", status_code=201)
def create_application(payload: CreateApplication, ctx: tuple[str,str] = Depends(tenant_context)):
    org_id, subject = ctx
    with scoped_connection(org_id) as conn:
        require_portal_role(conn,org_id,subject,write=True)
        with conn.cursor() as cur:
            cur.execute("""
                SELECT EXISTS(SELECT 1 FROM assessment.projects WHERE id=%s AND organization_id=%s)
            """,(payload.project_id, org_id))
            if not cur.fetchone()[0]:
                raise HTTPException(status_code=404,detail="Project not found")
            cur.execute("""
                INSERT INTO assessment.applications(
                    organization_id,project_id,name,surface,environment,target_reference
                ) VALUES (%s,%s,%s,%s,%s,%s) RETURNING id::text
            """,(org_id,payload.project_id,payload.name.strip(),payload.surface,
                 payload.environment.strip(),payload.target_reference.strip()))
            new_id=cur.fetchone()[0]
            portal_audit(cur,org_id,subject,"application.created",new_id)
            return {"id":new_id,"status":"draft"}

@app.get("/v1/inventory")
def list_inventory(ctx: tuple[str,str] = Depends(tenant_context)):
    org_id, subject = ctx
    with scoped_connection(org_id) as conn:
        require_portal_role(conn,org_id,subject)
        with conn.cursor() as cur:
            cur.execute("""
                SELECT o.id::text,o.application_id::text,a.name,o.surface,
                       o.method,o.path,o.operation_name,o.imported_from,o.created_at
                FROM assessment.operations o JOIN assessment.applications a
                ON a.organization_id=o.organization_id AND a.id=o.application_id
                ORDER BY o.created_at DESC LIMIT 200
            """)
            return {"operations":[{"id":r[0],"application_id":r[1],
                "application_name":r[2],"surface":r[3],"method":r[4],
                "path":r[5],"operation_name":r[6],"imported_from":r[7],
                "created_at":r[8].isoformat()} for r in cur.fetchall()]}

@app.post("/v1/inventory", status_code=201)
def create_operation(payload: CreateOperation, ctx: tuple[str,str] = Depends(tenant_context)):
    org_id, subject = ctx
    with scoped_connection(org_id) as conn:
        require_portal_role(conn,org_id,subject,write=True)
        with conn.cursor() as cur:
            cur.execute("""
                SELECT surface FROM assessment.applications
                WHERE id=%s AND organization_id=%s
            """,(payload.application_id,org_id))
            row=cur.fetchone()
            if not row:
                raise HTTPException(status_code=404,detail="Application not found")
            cur.execute("""
                INSERT INTO assessment.operations(
                   organization_id,application_id,surface,method,path,operation_name
                ) VALUES (%s,%s,%s,%s,%s,%s) RETURNING id::text
            """,(org_id,payload.application_id,row[0],payload.method.strip().upper(),
                 payload.path.strip(),payload.operation_name.strip()))
            new_id=cur.fetchone()[0]
            portal_audit(cur,org_id,subject,"operation.created",new_id)
            return {"id":new_id}

@app.get("/v1/knowledge/sources")
def list_knowledge_sources(ctx: tuple[str,str] = Depends(tenant_context)):
    org_id, subject=ctx
    with scoped_connection(org_id) as conn:
        require_portal_role(conn,org_id,subject)
        with conn.cursor() as cur:
            cur.execute("""
                SELECT s.source_key, s.version, s.last_success_at, count(r.id)
                FROM knowledge.sources s
                LEFT JOIN knowledge.records r ON r.source_id=s.id AND r.approved=true
                GROUP BY s.id ORDER BY s.source_key LIMIT 100
            """)
            return {"sources":[{
                "key":r[0],"version":r[1],
                "last_success_at":r[2].isoformat() if r[2] else None,
                "approved_records":r[3]
            } for r in cur.fetchall()]}
