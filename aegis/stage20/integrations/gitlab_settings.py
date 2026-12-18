"""Authenticated GitLab Settings with write-only credentials and explicit probes."""
import asyncio
from datetime import datetime, timezone
import hashlib
import hmac
import json
from pathlib import Path
import re
import socket
import subprocess
import sys
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.request import HTTPHandler, HTTPRedirectHandler, ProxyHandler, Request, build_opener

from fastapi import Depends, Request as FastAPIRequest
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from .common import (IntegrationError, MAX_BODY, canonical, connector_id, exact,
                     fail, limited_file, load_policy, parse_json, save_payload,
                     shared_key, text)
from .credential_manager import TEST_CODES


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        fail("MANAGER_UNAVAILABLE", 503)


class ManagerClient:
    PATHS = frozenset(("/v1/gitlab", "/v1/gitlab/connectors", "/v1/gitlab/origins", "/v1/gitlab/test-results"))

    def request(self, path, payload=None):
        if path not in self.PATHS:
            fail("MANAGER_UNAVAILABLE", 503)
        headers = {"X-Kalisec-Manager-Key": shared_key(), "Accept": "application/json", "Accept-Encoding": "identity"}
        if payload is not None:
            headers["Content-Type"] = "application/json"
        request = Request("http://127.0.0.1:8766" + path, data=canonical(payload) if payload is not None else None,
                          method="POST" if payload is not None else "GET", headers=headers)
        opener = build_opener(ProxyHandler({}), HTTPHandler(), NoRedirect())
        try:
            with opener.open(request, timeout=90) as response:
                raw = response.read(1024 * 1024 + 1)
                if response.status != 200 or len(raw) > 1024 * 1024:
                    fail("MANAGER_UNAVAILABLE", 503)
            result = parse_json(raw, "MANAGER_UNAVAILABLE", 503)
            if not isinstance(result, dict):
                fail("MANAGER_UNAVAILABLE", 503)
            return result
        except HTTPError as error:
            raw = error.read(2049)
            if len(raw) <= 2048:
                value = parse_json(raw, "MANAGER_UNAVAILABLE", 503)
                code = value.get("detail") if isinstance(value, dict) else None
                if isinstance(code, str) and re.fullmatch(r"INTEGRATIONS_[A-Z0-9_]+", code):
                    # Manager authorization is infrastructure state, not a portal
                    # session failure: do not trigger a browser login loop.
                    if error.code in (401, 403):
                        fail("MANAGER_UNAVAILABLE", 503)
                    raise IntegrationError(code, error.code)
            fail("MANAGER_UNAVAILABLE", 503)
        except (OSError, URLError):
            fail("MANAGER_UNAVAILABLE", 503)


class AdminAuthorization:
    def __init__(self, scoped_connection, portal_audit):
        self.scoped_connection, self.portal_audit = scoped_connection, portal_audit

    def check(self, org, subject):
        try:
            with self.scoped_connection(org) as connection:
                with connection.cursor() as cursor:
                    cursor.execute("SET LOCAL statement_timeout='10000'")
                    cursor.execute("""SELECT EXISTS(
                      SELECT 1 FROM identity.users u JOIN identity.role_assignments r
                        ON r.organization_id=u.organization_id AND r.user_id=u.id
                      WHERE u.organization_id=%s AND u.external_subject=%s
                        AND u.status='active' AND r.role_key='org_admin')""", (org, subject))
                    row = cursor.fetchone()
                    if not row or row[0] is not True:
                        fail("FORBIDDEN", 403)
        except IntegrationError:
            raise
        except Exception:
            fail("STORAGE_UNAVAILABLE", 503)

    def audit(self, org, subject, event, reference):
        try:
            with self.scoped_connection(org) as connection:
                with connection.cursor() as cursor:
                    cursor.execute("SET LOCAL statement_timeout='10000'")
                    self.portal_audit(cursor, org, subject, event, reference)
        except Exception:
            fail("STORAGE_UNAVAILABLE", 503)


def mount_ready(entry, *, config_loader=None, policy_loader=load_policy):
    from source_intake.provider import _credential, load_connectors
    config_loader = config_loader or load_connectors
    try:
        hint = entry["_private"]
        expected = hint["configuration"]
        configs = config_loader()
        policy = policy_loader()
        if not entry["credential_configured"] or not entry["editable"]:
            return False
        if not any(value["id"] == entry["origin_id"] and value["base_url"] == expected["base_url"] for value in policy["origins"]):
            return False
        if configs.get(entry["id"]) != expected:
            return False
        token = _credential(expected["token_file"])
        if not hint["token_sha256"] or not hmac.compare_digest(hashlib.sha256(token.encode()).hexdigest(), hint["token_sha256"]):
            return False
        if expected["ca_file"]:
            raw = limited_file(expected["ca_file"], 262144)
            if not hint["ca_sha256"] or not hmac.compare_digest(hashlib.sha256(raw).hexdigest(), hint["ca_sha256"]):
                return False
        if hint["revision"] is not None:
            current = limited_file("/etc/kalisec-source-secrets/" + entry["id"] + ".revision", 128).decode("ascii").strip()
            if current != hint["revision"]:
                return False
        return True
    except Exception:
        return False


def public_settings(raw, readiness=mount_ready):
    if (raw.get("schema_version") != "kalisec.gitlab-settings.v1"
            or not isinstance(raw.get("connectors"), list) or len(raw["connectors"]) > 50):
        fail("MANAGER_UNAVAILABLE", 503)
    result = {key: raw[key] for key in ("schema_version", "can_manage", "version", "origins", "limits")}
    result["connectors"] = []
    for entry in raw["connectors"]:
        item = {key: entry[key] for key in ("id", "label", "origin_id", "project_id", "generation",
                "credential_configured", "ca_mode", "editable", "last_test")}
        ready = readiness(entry)
        item["mount_state"] = "ready" if ready else "pending"
        item["source_ready"] = ready
        result["connectors"].append(item)
    return result


def run_probe(configuration, ref):
    try:
        result = subprocess.run([sys.executable, "-m", "integrations.gitlab_probe"],
            input=canonical({"configuration": configuration, "ref": ref}),
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=45, check=False,
            cwd=str(Path(__file__).resolve().parents[1]),
            env={"LANG": "C.UTF-8", "PYTHONIOENCODING": "utf-8"})
        if result.returncode != 0 or len(result.stdout) > 16384:
            fail("GITLAB_UNAVAILABLE", 503)
        response = parse_json(result.stdout, "GITLAB_INVALID", 502)
        if isinstance(response, dict) and set(response) == {"revision"} and isinstance(response["revision"], str) and re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", response["revision"]):
            return response["revision"]
        if isinstance(response, dict) and set(response) == {"error"} and response["error"] in TEST_CODES:
            raise IntegrationError(response["error"], 502)
        fail("GITLAB_INVALID", 502)
    except subprocess.TimeoutExpired:
        fail("GITLAB_TIMEOUT", 504)
    except OSError:
        fail("GITLAB_UNAVAILABLE", 503)


class GitLabSettings:
    def __init__(self, authorization, manager=None, readiness=mount_ready, probe=run_probe):
        self.authorization = authorization
        self.manager = manager or ManagerClient()
        self.readiness, self.probe = readiness, probe
        self.test_slot = threading.BoundedSemaphore(1)

    def completion_audit(self, org, subject, event, reference):
        try:
            self.authorization.audit(org, subject, event, reference)
            return True
        except Exception:
            # The request audit precedes the manager mutation. An unavailable
            # completion audit cannot turn an already committed save into an
            # apparent failure or hide the completed connectivity result.
            return False

    def settings(self, org, subject):
        self.authorization.check(org, subject)
        return public_settings(self.manager.request("/v1/gitlab"), self.readiness)

    def add_origin(self, org, subject, payload):
        self.authorization.check(org, subject)
        exact(payload, ("version", "label", "base_url"))
        # The manager validates policy and origin again before its named CAS.
        self.authorization.audit(org, subject, "integration.gitlab.server_add_requested", "gitlab")
        result = self.manager.request("/v1/gitlab/origins", payload)
        recorded = self.completion_audit(org, subject, "integration.gitlab.server_added", result["id"])
        return {"id": result["id"], "status": "saved", "audit_recorded": recorded}

    def save(self, org, subject, payload):
        self.authorization.check(org, subject)
        save_payload(payload)
        identifier = payload["id"]
        self.authorization.audit(org, subject, "integration.gitlab.save_requested", identifier)
        result = self.manager.request("/v1/gitlab/connectors", payload)
        recorded = self.completion_audit(org, subject, "integration.gitlab.saved", identifier)
        # Mount projection is asynchronous; a failed refresh must not turn a
        # successful credential save into an ambiguous repeat-save request.
        ready = False
        try:
            settings = self.manager.request("/v1/gitlab")
            entry = next((value for value in settings["connectors"] if value["id"] == identifier), None)
            ready = entry is not None and entry["generation"] == result["generation"] and self.readiness(entry)
        except Exception:
            pass
        return {"id": identifier, "status": "saved", "mount_state": "ready" if ready else "pending", "audit_recorded": recorded}

    def test(self, org, subject, identifier, payload):
        from source_intake.provider import SourceError, safe_ref
        self.authorization.check(org, subject)
        connector_id(identifier)
        exact(payload, ("generation", "ref"))
        text(payload["generation"], 128)
        try:
            safe_ref(payload["ref"])
        except SourceError:
            fail("REQUEST_INVALID")
        if not self.test_slot.acquire(blocking=False):
            fail("TEST_IN_PROGRESS", 429)
        try:
            settings = self.manager.request("/v1/gitlab")
            entry = next((value for value in settings["connectors"] if value["id"] == identifier), None)
            if entry is None:
                fail("CONNECTOR_NOT_FOUND", 404)
            if entry["generation"] != payload["generation"]:
                fail("CONFLICT", 409)
            if not self.readiness(entry):
                fail("MOUNT_PENDING", 409)
            self.authorization.audit(org, subject, "integration.gitlab.test_requested", identifier)
            start = time.monotonic()
            try:
                revision = self.probe(entry["_private"]["configuration"], payload["ref"])
                code, status = "INTEGRATIONS_READ_ACCESS_VERIFIED", "read_access_verified"
            except IntegrationError as error:
                revision = None
                code = error.code if error.code in TEST_CODES else "INTEGRATIONS_GITLAB_UNAVAILABLE"
                status = "failed"
            result = {"status": status, "code": code,
                      "checked_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
                      "ref": payload["ref"], "revision": revision,
                      "elapsed_ms": min(120000, max(0, int((time.monotonic()-start)*1000)))}
            saved = False
            try:
                saved = self.manager.request("/v1/gitlab/test-results", {"id": identifier,
                    "generation": entry["generation"], "version": entry["_private"]["version"], "result": result}).get("saved") is True
            except IntegrationError:
                pass
            recorded = self.completion_audit(org, subject, "integration.gitlab.test_verified" if status == "read_access_verified" else "integration.gitlab.test_failed", identifier)
            return {"id": identifier, **result, "last_test_saved": saved, "audit_recorded": recorded}
        finally:
            self.test_slot.release()


async def read_body(request, maximum=MAX_BODY):
    if (request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json"
            or request.headers.get("content-encoding", "identity") != "identity"):
        fail("REQUEST_INVALID")
    length = request.headers.get("content-length")
    if length is not None:
        if not length.isdecimal():
            fail("REQUEST_INVALID")
        if int(length) > maximum:
            fail("BODY_LIMIT", 413)
    async def collect():
        pieces, size = [], 0
        async for piece in request.stream():
            size += len(piece)
            if size > maximum:
                fail("BODY_LIMIT", 413)
            pieces.append(piece)
        return parse_json(b"".join(pieces))
    try:
        return await asyncio.wait_for(collect(), timeout=30)
    except asyncio.TimeoutError:
        fail("REQUEST_TIMEOUT", 408)


def private_json(value, status=200):
    return JSONResponse(value, status_code=status,
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


def install_gitlab_settings(app):
    from app import scoped_connection, tenant_context, portal_audit
    service = GitLabSettings(AdminAuthorization(scoped_connection, portal_audit))
    app.state.gitlab_settings = service

    @app.exception_handler(IntegrationError)
    async def integration_error(_request, error):
        return private_json({"detail": error.code}, error.status)

    @app.middleware("http")
    async def integration_headers(request, call_next):
        response = await call_next(request)
        if request.url.path.startswith("/api/integrations/"):
            response.headers["Cache-Control"] = "no-store"
            response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.get("/api/integrations/gitlab")
    def settings(ctx=Depends(tenant_context)):
        return private_json(service.settings(*ctx))

    @app.post("/api/integrations/gitlab/origins")
    async def add_origin(request: FastAPIRequest, ctx=Depends(tenant_context)):
        await run_in_threadpool(service.authorization.check, *ctx)
        payload = await read_body(request, 8192)
        return private_json(await run_in_threadpool(service.add_origin, *ctx, payload))

    @app.post("/api/integrations/gitlab/connectors")
    async def save(request: FastAPIRequest, ctx=Depends(tenant_context)):
        await run_in_threadpool(service.authorization.check, *ctx)
        payload = await read_body(request)
        return private_json(await run_in_threadpool(service.save, *ctx, payload))

    @app.post("/api/integrations/gitlab/connectors/{identifier}/test")
    async def test(identifier: str, request: FastAPIRequest, ctx=Depends(tenant_context)):
        await run_in_threadpool(service.authorization.check, *ctx)
        payload = await read_body(request, 8192)
        return private_json(await run_in_threadpool(service.test, *ctx, identifier, payload))
    return service
