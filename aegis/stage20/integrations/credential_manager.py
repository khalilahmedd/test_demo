"""Loopback-only manager for three pre-existing named Kubernetes resources.

The projected Kubernetes token is mounted only in this sidecar. There is no
create/list/delete operation, arbitrary resource path, redirect or proxy support.
"""
import base64
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import re
import socket
import ssl
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, HTTPSHandler, ProxyHandler, Request, build_opener
import uuid

from .common import (IntegrationError, MAX_BODY, MAX_CONFIG, binding, canonical,
                     connector_id, exact, fail, limited_file, load_policy,
                     origin, parse_json, save_payload, shared_key, text, token_value, validate_policy)

CONFIG_NAME = "kalisec-source-connectors"
SECRET_NAME = "kalisec-source-credentials"
POLICY_NAME = "kalisec-integrations-policy"
NAMESPACE = "kalisec-core"
SA_PATH = "/var/run/secrets/kalisec-integrations/"
TESTS_KEY = "integration-tests.json"
MAX_KUBE_BYTES = 2 * 1024 * 1024
TEST_CODES = frozenset("INTEGRATIONS_" + code for code in (
    "READ_ACCESS_VERIFIED", "GITLAB_AUTH", "GITLAB_NOT_FOUND", "GITLAB_TLS",
    "GITLAB_TIMEOUT", "GITLAB_REDIRECT", "GITLAB_INVALID", "GITLAB_BUSY", "GITLAB_UNAVAILABLE", "GITLAB_ADDRESS_BLOCKED"))


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        fail("STORAGE_UNAVAILABLE", 503)


def read_response(response, maximum, seconds=15):
    deadline = time.monotonic() + seconds
    parts, size = [], 0
    while True:
        if time.monotonic() >= deadline:
            fail("STORAGE_UNAVAILABLE", 503)
        part = getattr(response, "read1", response.read)(min(65536, maximum + 1 - size))
        if time.monotonic() >= deadline:
            fail("STORAGE_UNAVAILABLE", 503)
        if not part:
            return b"".join(parts)
        parts.append(part); size += len(part)
        if size > maximum:
            fail("CAPACITY", 413)


class KubernetesStore:
    RESOURCES = {"configmap": ("configmaps", CONFIG_NAME), "secret": ("secrets", SECRET_NAME),
                 "policy": ("configmaps", POLICY_NAME)}

    def request(self, kind, method="GET", body=None):
        if kind not in self.RESOURCES or method not in ("GET", "PATCH"):
            fail("STORAGE_UNAVAILABLE", 503)
        resource, name = self.RESOURCES[kind]
        url = "https://kubernetes.default.svc/api/v1/namespaces/" + NAMESPACE + "/" + resource + "/" + name
        try:
            # Read the short-lived projected token anew after each rotation.
            token = limited_file(SA_PATH + "token", 16384, "STORAGE_UNAVAILABLE").decode("ascii").strip()
            if not token or any(ord(ch) < 33 or ord(ch) > 126 for ch in token):
                fail("STORAGE_UNAVAILABLE", 503)
            tls = ssl.create_default_context(cafile=SA_PATH + "ca.crt")
            opener = build_opener(ProxyHandler({}), HTTPSHandler(context=tls), NoRedirect())
            headers = {"Authorization": "Bearer " + token, "Accept": "application/json", "Accept-Encoding": "identity"}
            if body is not None:
                headers["Content-Type"] = "application/json-patch+json"
            request = Request(url, data=canonical(body) if body is not None else None, headers=headers, method=method)
            with opener.open(request, timeout=10) as response:
                if response.status != 200:
                    fail("STORAGE_UNAVAILABLE", 503)
                raw = read_response(response, MAX_KUBE_BYTES)
            value = parse_json(raw, "STORAGE_UNAVAILABLE", 503)
            if not isinstance(value, dict):
                fail("STORAGE_UNAVAILABLE", 503)
            metadata(value)
            return value
        except HTTPError as error:
            if error.code in (409, 422):
                fail("CONFLICT", 409)
            if error.code in (401, 403):
                fail("STORAGE_FORBIDDEN", 503)
            fail("STORAGE_UNAVAILABLE", 503)
        except (OSError, UnicodeError, ValueError, URLError):
            fail("STORAGE_UNAVAILABLE", 503)

    def get(self, kind):
        return self.request(kind)

    def patch(self, kind, current, values):
        meta = metadata(current)
        return self.request(kind, "PATCH", [
            {"op": "test", "path": "/metadata/uid", "value": meta["uid"]},
            {"op": "test", "path": "/metadata/resourceVersion", "value": meta["resourceVersion"]},
            {"op": "add", "path": "/data", "value": values},
        ])


def metadata(value):
    result = value.get("metadata") if isinstance(value, dict) else None
    if not isinstance(result, dict) or any(not isinstance(result.get(key), str) or not result[key] or len(result[key]) > 128
                                          for key in ("uid", "resourceVersion")):
        fail("STORAGE_UNAVAILABLE", 503)
    return {"uid": result["uid"], "resourceVersion": result["resourceVersion"]}


def data(value):
    result = value.get("data", {})
    if not isinstance(result, dict) or any(not isinstance(k, str) or not isinstance(v, str) for k, v in result.items()):
        fail("CONFIG_INVALID", 503)
    return dict(result)


def secret_bytes(values, name, maximum=262144):
    if name not in values:
        return None
    try:
        raw = base64.b64decode(values[name], validate=True)
        if len(raw) > maximum:
            fail("CONFIG_INVALID", 503)
        return raw
    except (ValueError, TypeError):
        fail("CONFIG_INVALID", 503)


def secret_text(values, name, maximum=4096):
    raw = secret_bytes(values, name, maximum)
    if raw is None:
        return None
    try:
        return raw.decode("ascii").rstrip("\r\n")
    except UnicodeError:
        fail("CONFIG_INVALID", 503)


def set_secret(values, name, content):
    values[name] = base64.b64encode(content if isinstance(content, bytes) else content.encode("ascii")).decode("ascii")


def config_document(values):
    from source_intake.provider import SourceError, _validate_connector
    raw = values.get("connectors.json", "")
    if not raw.strip():
        return {"schema_version": "kalisec.sources.v1", "connectors": []}
    if len(raw.encode("utf-8")) > MAX_CONFIG:
        fail("CONFIG_INVALID", 503)
    value = parse_json(raw.encode("utf-8"), "CONFIG_INVALID", 503)
    if (not isinstance(value, dict) or set(value) != {"schema_version", "connectors"}
            or value["schema_version"] != "kalisec.sources.v1"
            or not isinstance(value["connectors"], list) or len(value["connectors"]) > 50):
        fail("CONFIG_INVALID", 503)
    seen, configs = set(), []
    for item in value["connectors"]:
        try:
            item = _validate_connector(item)
        except SourceError:
            fail("CONFIG_INVALID", 503)
        if item["id"] in seen:
            fail("CONFIG_INVALID", 503)
        seen.add(item["id"]); configs.append(item)
    return {"schema_version": "kalisec.sources.v1", "connectors": configs}


def tests_document(values):
    raw = values.get(TESTS_KEY, "")
    if not raw:
        return {"schema_version": "kalisec.gitlab-tests.v1", "results": {}}
    if len(raw.encode()) > 128 * 1024:
        fail("CONFIG_INVALID", 503)
    value = parse_json(raw.encode(), "CONFIG_INVALID", 503)
    if (not isinstance(value, dict) or set(value) != {"schema_version", "results"}
            or value["schema_version"] != "kalisec.gitlab-tests.v1"
            or not isinstance(value["results"], dict) or len(value["results"]) > 50):
        fail("CONFIG_INVALID", 503)
    return value


def validate_test(value):
    exact(value, ("status", "code", "checked_at", "ref", "revision", "elapsed_ms"))
    from source_intake.provider import SourceError, safe_ref
    try:
        safe_ref(value["ref"])
    except SourceError:
        fail("REQUEST_INVALID")
    if value["status"] not in ("read_access_verified", "failed") or value["code"] not in TEST_CODES:
        fail("REQUEST_INVALID")
    verified = value["status"] == "read_access_verified"
    if verified != (value["code"] == "INTEGRATIONS_READ_ACCESS_VERIFIED"):
        fail("REQUEST_INVALID")
    if verified:
        if not isinstance(value["revision"], str) or re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", value["revision"]) is None:
            fail("REQUEST_INVALID")
    elif value["revision"] is not None:
        fail("REQUEST_INVALID")
    if (type(value["elapsed_ms"]) is not int or not 0 <= value["elapsed_ms"] <= 120000
            or not isinstance(value["checked_at"], str)
            or re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?Z", value["checked_at"]) is None):
        fail("REQUEST_INVALID")
    return value


class Manager:
    def __init__(self, store=None):
        self.store = store or KubernetesStore()
        self.lock = threading.RLock()

    @contextmanager
    def guarded(self):
        if not self.lock.acquire(timeout=1):
            fail("MANAGER_BUSY", 503)
        try:
            yield
        finally:
            self.lock.release()

    def _state(self):
        policy_object = self.store.get("policy")
        policy_data = data(policy_object)
        raw_policy = policy_data.get("policy.json", "")
        if len(raw_policy.encode()) > MAX_CONFIG:
            fail("POLICY_INVALID", 503)
        policy = validate_policy(parse_json(raw_policy.encode(), "POLICY_INVALID", 503))
        cm, secret = self.store.get("configmap"), self.store.get("secret")
        cmdata, secretdata = data(cm), data(secret)
        config, tests = config_document(cmdata), tests_document(cmdata)
        # This version contains Kubernetes identity/version metadata, never credentials.
        version = hashlib.sha256(canonical({"policy": metadata(policy_object), "config": metadata(cm), "secret": metadata(secret)})).hexdigest()
        return {"policy": policy, "policy_object": policy_object, "policy_data": policy_data,
                "cm": cm, "secret": secret, "cmdata": cmdata,
                "secretdata": secretdata, "config": config, "tests": tests, "version": version}

    def _entry(self, state, config):
        identifier = config["id"]
        sd = state["secretdata"]
        expected_token = "/etc/kalisec-source-secrets/" + identifier + ".token"
        expected_ca = "/etc/kalisec-source-secrets/" + identifier + ".ca.pem"
        managed_paths = config["token_file"] == expected_token and config["ca_file"] in (None, expected_ca)
        origins = [value for value in state["policy"]["origins"] if value["base_url"] == config["base_url"]]
        token = secret_text(sd, identifier + ".token") if managed_paths else None
        try:
            token_value(token)
            credential = True
        except IntegrationError:
            credential = False
        revision = secret_text(sd, identifier + ".revision", 128)
        if revision is not None and re.fullmatch(r"[0-9a-f]{32}", revision) is None:
            fail("CONFIG_INVALID", 503)
        generation = revision or "legacy-" + hashlib.sha256(canonical({"uid": metadata(state["secret"])["uid"], "rv": metadata(state["secret"])["resourceVersion"], "config": config})).hexdigest()
        record = state["tests"]["results"].get(identifier)
        last_test = None
        if (isinstance(record, dict) and record.get("generation") == generation
                and record.get("secret_version") == metadata(state["secret"])["resourceVersion"]
                and record.get("configuration") == config and origins):
            try:
                last_test = dict(validate_test(record.get("result")))
            except IntegrationError:
                fail("CONFIG_INVALID", 503)
        ca = secret_bytes(sd, identifier + ".ca.pem") if config["ca_file"] else None
        return {
            "id": identifier, "label": config["label"], "origin_id": origins[0]["id"] if origins else None,
            "project_id": config["project_id"], "generation": generation, "credential_configured": credential,
            "ca_mode": "custom" if config["ca_file"] else "system", "editable": bool(origins) and managed_paths,
            "last_test": last_test,
            "_private": {"configuration": config, "version": state["version"],
                         "token_sha256": hashlib.sha256(token.encode()).hexdigest() if credential else None,
                         "ca_sha256": hashlib.sha256(ca).hexdigest() if ca is not None else None,
                         "revision": revision},
        }

    def describe(self):
        with self.guarded():
            state = self._state()
            return {"schema_version": "kalisec.gitlab-settings.v1", "can_manage": True,
                    "version": state["version"], "origins": state["policy"]["origins"],
                    "connectors": [self._entry(state, value) for value in state["config"]["connectors"]],
                    "limits": {"max_connectors": 50, "max_origins": 20, "max_token_chars": 4096, "max_ca_bytes": 262144}}

    def add_origin(self, payload):
        exact(payload, ("version", "label", "base_url"))
        text(payload["version"], 64); label = text(payload["label"], 160)
        try:
            base = origin(payload["base_url"])
        except IntegrationError:
            fail("ORIGIN_INVALID")
        with self.guarded():
            state = self._state()
            if payload["version"] != state["version"]:
                fail("CONFLICT", 409)
            if any(item["base_url"] == base for item in state["policy"]["origins"]):
                fail("ORIGIN_EXISTS", 409)
            if len(state["policy"]["origins"]) >= 20:
                fail("CAPACITY", 413)
            identifier = "gitlab-" + hashlib.sha256(base.encode()).hexdigest()[:12]
            if any(item["id"] == identifier for item in state["policy"]["origins"]):
                fail("CONFLICT", 409)
            value = {"id": identifier, "label": label, "base_url": base}
            policy = {"schema_version": "kalisec.integrations-policy.v1", "origins": state["policy"]["origins"] + [value]}
            values = dict(state["policy_data"])
            values["policy.json"] = canonical(policy).decode()
            if len(values["policy.json"].encode()) > MAX_CONFIG:
                fail("CAPACITY", 413)
            self.store.patch("policy", state["policy_object"], values)
            return {"id": identifier, "status": "saved"}

    def save(self, payload):
        payload = save_payload(payload)
        with self.guarded():
            state = self._state()
            if not hmac.compare_digest(payload["version"], state["version"]):
                fail("CONFLICT", 409)
            origins = [item for item in state["policy"]["origins"] if item["id"] == payload["origin_id"]]
            if len(origins) != 1:
                fail("ORIGIN_NOT_ALLOWED")
            identifier = payload["id"]
            existing = next((item for item in state["config"]["connectors"] if item["id"] == identifier), None)
            if not existing and len(state["config"]["connectors"]) >= 50:
                fail("CAPACITY", 413)
            token_path = "/etc/kalisec-source-secrets/" + identifier + ".token"
            ca_path = "/etc/kalisec-source-secrets/" + identifier + ".ca.pem"
            config = {"id": identifier, "label": payload["label"], "base_url": origins[0]["base_url"],
                      "project_id": payload["project_id"], "token_file": token_path, "ca_file": None}
            if existing:
                if binding(existing) != binding(config):
                    fail("BINDING_IMMUTABLE", 409)
                if existing["token_file"] != token_path or existing["ca_file"] not in (None, ca_path):
                    fail("CONFIG_INVALID", 409)
            sd = dict(state["secretdata"])
            saved_binding = secret_text(sd, identifier + ".binding", 128)
            if saved_binding is not None and saved_binding != binding(config):
                fail("BINDING_IMMUTABLE", 409)
            token = payload["token"]
            if not token:
                token = secret_text(sd, identifier + ".token")
                if not existing or not token:
                    fail("TOKEN_REQUIRED")
                token_value(token)
            if payload["ca_action"] == "keep":
                if existing:
                    config["ca_file"] = existing["ca_file"]
                    if config["ca_file"] and secret_bytes(sd, identifier + ".ca.pem") is None:
                        fail("CA_INVALID")
            elif payload["ca_action"] == "replace":
                config["ca_file"] = ca_path
                set_secret(sd, identifier + ".ca.pem", payload["ca_pem"])
            if config["ca_file"] is None:
                sd.pop(identifier + ".ca.pem", None)
            generation = uuid.uuid4().hex
            set_secret(sd, identifier + ".token", token)
            set_secret(sd, identifier + ".binding", binding(config))
            set_secret(sd, identifier + ".revision", generation)
            configs = [value for value in state["config"]["connectors"] if value["id"] != identifier] + [config]
            cmdata = dict(state["cmdata"])
            cmdata["connectors.json"] = canonical({"schema_version": "kalisec.sources.v1", "connectors": configs}).decode()
            tests = state["tests"]
            tests["results"].pop(identifier, None)
            cmdata[TESTS_KEY] = canonical(tests).decode()
            if len(cmdata["connectors.json"].encode()) > MAX_CONFIG or len(canonical(cmdata)) > 850000 or len(canonical(sd)) > 850000:
                fail("CAPACITY", 413)
            # Secret first. A binding marker prevents orphaned credentials being
            # reused for another endpoint if the following metadata CAS conflicts.
            self.store.patch("secret", state["secret"], sd)
            try:
                self.store.patch("configmap", state["cm"], cmdata)
            except IntegrationError:
                fail("SAVE_PARTIAL", 409)
            return {"id": identifier, "status": "saved", "generation": generation}

    def record_test(self, payload):
        exact(payload, ("id", "generation", "version", "result"))
        identifier = connector_id(payload["id"])
        text(payload["generation"], 128); text(payload["version"], 64)
        result = dict(validate_test(payload["result"]))
        with self.guarded():
            state = self._state()
            config = next((item for item in state["config"]["connectors"] if item["id"] == identifier), None)
            if not config:
                fail("CONNECTOR_NOT_FOUND", 404)
            entry = self._entry(state, config)
            if (payload["version"] != state["version"] or payload["generation"] != entry["generation"]
                    or not entry["editable"]):
                fail("CONFLICT", 409)
            tests = state["tests"]
            tests["results"][identifier] = {"generation": entry["generation"],
                "secret_version": metadata(state["secret"])["resourceVersion"],
                "configuration": config, "result": result}
            cmdata = dict(state["cmdata"])
            cmdata[TESTS_KEY] = canonical(tests).decode()
            if len(cmdata[TESTS_KEY].encode()) > 128 * 1024 or len(canonical(cmdata)) > 850000:
                fail("CAPACITY", 413)
            self.store.patch("configmap", state["cm"], cmdata)
            return {"saved": True}


def make_handler(manager, key_reader=shared_key):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *_args):
            pass

        def _send(self, status, value):
            body = canonical(value)
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)
            self.close_connection = True

        def _auth(self):
            provided = self.headers.get("X-Kalisec-Manager-Key", "")
            if len(provided) > 256 or not hmac.compare_digest(provided, key_reader()):
                fail("FORBIDDEN", 403)

        def _body(self):
            if self.headers.get("Transfer-Encoding") or self.headers.get("Content-Encoding", "identity") != "identity":
                fail("REQUEST_INVALID")
            if self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower() != "application/json":
                fail("REQUEST_INVALID")
            try:
                length = int(self.headers.get("Content-Length", ""))
            except ValueError:
                fail("REQUEST_INVALID")
            if not 1 <= length <= MAX_BODY:
                fail("BODY_LIMIT", 413)
            parts, size, deadline = [], 0, time.monotonic() + 15
            while size < length:
                self.connection.settimeout(min(5, max(.01, deadline - time.monotonic())))
                chunk = self.rfile.read1(min(65536, length-size))
                if time.monotonic() >= deadline or not chunk:
                    fail("REQUEST_TIMEOUT", 408)
                parts.append(chunk); size += len(chunk)
            return parse_json(b"".join(parts))

        def _run(self, method):
            try:
                if method == "GET" and self.path == "/health/live":
                    return self._send(200, {"status": "ok"})
                self._auth()
                if method == "GET" and self.path == "/v1/gitlab":
                    return self._send(200, manager.describe())
                if method == "POST" and self.path == "/v1/gitlab/connectors":
                    return self._send(200, manager.save(self._body()))
                if method == "POST" and self.path == "/v1/gitlab/origins":
                    return self._send(200, manager.add_origin(self._body()))
                if method == "POST" and self.path == "/v1/gitlab/test-results":
                    return self._send(200, manager.record_test(self._body()))
                fail("REQUEST_INVALID", 404)
            except IntegrationError as error:
                self._send(error.status, {"detail": error.code})
            except (TimeoutError, socket.timeout):
                self._send(408, {"detail": "INTEGRATIONS_REQUEST_TIMEOUT"})
            except Exception:
                # Do not expose a rejected Kubernetes object, URL or credential.
                try:
                    self._send(503, {"detail": "INTEGRATIONS_MANAGER_UNAVAILABLE"})
                except (OSError, ValueError):
                    pass

        def do_GET(self):
            self._run("GET")

        def do_POST(self):
            self._run("POST")
    return Handler


class BoundedServer(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 8

    def __init__(self, *args, **kwargs):
        self.slots = threading.BoundedSemaphore(8)
        super().__init__(*args, **kwargs)

    def get_request(self):
        connection, address = super().get_request()
        connection.settimeout(5)
        return connection, address

    def process_request(self, request, address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, address)
        except Exception:
            self.slots.release()
            raise

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self.slots.release()

    def handle_error(self, request, client_address):
        pass


def main():
    shared_key(); load_policy()
    server = BoundedServer(("127.0.0.1", 8766), make_handler(Manager()))
    print("Private integration manager listening on loopback.", flush=True)
    server.serve_forever(poll_interval=.5)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        raise SystemExit("Private integration manager could not start.")
