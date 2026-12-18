"""Synthetic integration tests; no GitLab, Kubernetes or model is contacted."""
import asyncio
import base64
import copy
from contextlib import contextmanager
import hashlib
from http.client import HTTPException
import importlib
import io
import json
from pathlib import Path
import ssl
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import MagicMock, Mock, patch
from urllib.error import HTTPError, URLError

from integrations import common, credential_manager as cm, gitlab_probe as probe, gitlab_settings as api
from source_intake import provider


def encoded(value):
    return base64.b64encode(value.encode()).decode()


def policy():
    return {"schema_version": "kalisec.integrations-policy.v1", "origins": [
        {"id": "internal", "label": "Internal", "base_url": "https://gitlab.example.internal"}]}


class MemoryStore:
    def __init__(self):
        self.objects = {
            "configmap": {"metadata": {"uid": "cm-uid", "resourceVersion": "1"}, "data": {"unrelated": "retain"}},
            "secret": {"metadata": {"uid": "secret-uid", "resourceVersion": "1"}, "data": {"unrelated": encoded("retain")}},
            "policy": {"metadata": {"uid": "policy-uid", "resourceVersion": "1"}, "data": {"policy.json": json.dumps(policy()), "unrelated": "retain"}},
        }
        self.writes = []
        self.fail_kind = None

    def get(self, kind):
        return copy.deepcopy(self.objects[kind])

    def patch(self, kind, current, values):
        if kind == self.fail_kind:
            common.fail("CONFLICT", 409)
        actual = self.objects[kind]
        if cm.metadata(current) != cm.metadata(actual):
            common.fail("CONFLICT", 409)
        self.writes.append((kind, copy.deepcopy(values)))
        actual["data"] = copy.deepcopy(values)
        actual["metadata"]["resourceVersion"] = str(int(actual["metadata"]["resourceVersion"])+1)
        return copy.deepcopy(actual)


def payload(manager, **changes):
    result = {"version": manager.describe()["version"], "id": "portal", "label": "Portal",
              "origin_id": "internal", "project_id": 123, "token": "fictional-token-for-tests",
              "ca_action": "system", "ca_pem": ""}
    result.update(changes)
    return result


def test_result(**changes):
    result = {"status": "read_access_verified", "code": "INTEGRATIONS_READ_ACCESS_VERIFIED",
              "checked_at": "2026-12-18T20:00:00Z", "ref": "main", "revision": "a"*40, "elapsed_ms": 20}
    result.update(changes)
    return result


class ManagerTests(unittest.TestCase):
    def setUp(self):
        self.store = MemoryStore()
        self.manager = cm.Manager(self.store)

    def test_save_uses_secret_first_and_preserves_unrelated_keys(self):
        result = self.manager.save(payload(self.manager))
        self.assertEqual([kind for kind, _ in self.store.writes], ["secret", "configmap"])
        self.assertEqual(result["status"], "saved")
        self.assertEqual(self.store.objects["configmap"]["data"]["unrelated"], "retain")
        self.assertEqual(self.store.objects["secret"]["data"]["unrelated"], encoded("retain"))
        self.assertNotIn("fictional-token", json.dumps(self.store.objects["configmap"]))
        sd = self.store.objects["secret"]["data"]
        self.assertEqual(cm.secret_text(sd, "portal.revision"), result["generation"])
        self.assertEqual(len(cm.secret_text(sd, "portal.binding")), 64)

    def test_empty_origins_is_valid_and_has_no_preconfigured_host(self):
        self.store.objects["policy"]["data"]["policy.json"] = json.dumps({"schema_version": "kalisec.integrations-policy.v1", "origins": []})
        self.assertEqual(self.manager.describe()["origins"], [])
        with self.assertRaisesRegex(common.IntegrationError, "ORIGIN_NOT_ALLOWED"):
            self.manager.save(payload(self.manager))
        self.assertEqual(self.store.writes, [])

    def test_origin_added_via_policy_cas_without_credential_or_network_use(self):
        result = self.manager.add_origin({"version": self.manager.describe()["version"], "label": "Another GitLab", "base_url": "https://gitlab.second.internal/"})
        self.assertEqual(result["status"], "saved")
        self.assertTrue(result["id"].startswith("gitlab-"))
        self.assertEqual([kind for kind, _ in self.store.writes], ["policy"])
        self.assertEqual(self.store.objects["policy"]["data"]["unrelated"], "retain")
        self.assertEqual(len(self.manager.describe()["origins"]), 2)

    def test_origin_duplicate_and_stale_version_do_not_write(self):
        version = self.manager.describe()["version"]
        with self.assertRaisesRegex(common.IntegrationError, "ORIGIN_EXISTS"):
            self.manager.add_origin({"version": version, "label": "Duplicate", "base_url": "https://gitlab.example.internal"})
        with self.assertRaisesRegex(common.IntegrationError, "CONFLICT"):
            self.manager.add_origin({"version": "0"*64, "label": "Later", "base_url": "https://later.internal"})
        self.assertEqual(self.store.writes, [])

    def test_token_required_for_new_connection_and_retained_for_existing(self):
        with self.assertRaisesRegex(common.IntegrationError, "TOKEN_REQUIRED"):
            self.manager.save(payload(self.manager, token=""))
        first = self.manager.save(payload(self.manager))
        second = self.manager.save(payload(self.manager, token="", label="Renamed", ca_action="keep"))
        self.assertNotEqual(first["generation"], second["generation"])
        self.assertEqual(cm.secret_text(self.store.objects["secret"]["data"], "portal.token"), "fictional-token-for-tests")

    def test_existing_binding_cannot_change_before_secret_write(self):
        self.manager.save(payload(self.manager))
        count = len(self.store.writes)
        with self.assertRaisesRegex(common.IntegrationError, "BINDING_IMMUTABLE"):
            self.manager.save(payload(self.manager, project_id=456))
        self.assertEqual(len(self.store.writes), count)

    def test_stale_save_has_no_mutation(self):
        request = payload(self.manager)
        self.manager.save(request)
        count = len(self.store.writes)
        with self.assertRaisesRegex(common.IntegrationError, "CONFLICT"):
            self.manager.save(request)
        self.assertEqual(len(self.store.writes), count)

    def test_partial_save_keeps_binding_and_prevents_repointing_orphan(self):
        self.store.fail_kind = "configmap"
        with self.assertRaisesRegex(common.IntegrationError, "SAVE_PARTIAL"):
            self.manager.save(payload(self.manager))
        self.assertEqual(len(self.manager.describe()["connectors"]), 0)
        self.store.fail_kind = None
        count = len(self.store.writes)
        with self.assertRaisesRegex(common.IntegrationError, "BINDING_IMMUTABLE"):
            self.manager.save(payload(self.manager, project_id=456))
        self.assertEqual(len(self.store.writes), count)
        self.manager.save(payload(self.manager))
        self.assertEqual(len(self.manager.describe()["connectors"]), 1)

    def test_legacy_cli_connection_can_be_adopted_without_reentering_token(self):
        self.manager.save(payload(self.manager))
        sd = self.store.objects["secret"]["data"]
        sd.pop("portal.revision"); sd.pop("portal.binding")
        legacy = self.manager.describe()["connectors"][0]
        self.assertTrue(legacy["generation"].startswith("legacy-"))
        self.manager.save(payload(self.manager, token="", ca_action="keep"))
        self.assertFalse(self.manager.describe()["connectors"][0]["generation"].startswith("legacy-"))

    def test_custom_ca_can_be_kept_then_switched_to_system(self):
        certificates = ssl.create_default_context().get_ca_certs(binary_form=True)
        self.assertTrue(certificates)
        pem = ssl.DER_cert_to_PEM_cert(certificates[0])
        self.manager.save(payload(self.manager, ca_action="replace", ca_pem=pem))
        self.assertEqual(self.manager.describe()["connectors"][0]["ca_mode"], "custom")
        self.manager.save(payload(self.manager, token="", ca_action="keep"))
        self.assertEqual(cm.secret_bytes(self.store.objects["secret"]["data"], "portal.ca.pem"), pem.encode())
        self.manager.save(payload(self.manager, token="", ca_action="system"))
        self.assertNotIn("portal.ca.pem", self.store.objects["secret"]["data"])

    def test_bad_ca_and_secret_values_are_fixed_errors_without_echo(self):
        for changes, code in (({"ca_action": "replace", "ca_pem": "private-invalid-certificate"}, "CA_INVALID"), ({"token": "secret\nprivate"}, "TOKEN_INVALID")):
            with self.assertRaises(common.IntegrationError) as caught:
                self.manager.save(payload(self.manager, **changes))
            self.assertEqual(str(caught.exception), "INTEGRATIONS_"+code)
        self.assertEqual(self.store.writes, [])

    def test_saved_configuration_is_compatible_with_unchanged_source_provider(self):
        self.manager.save(payload(self.manager))
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)/"connectors.json"
            path.write_text(self.store.objects["configmap"]["data"]["connectors.json"])
            loaded = provider.load_connectors(str(path))
        self.assertEqual(loaded["portal"]["project_id"], 123)
        self.assertEqual(loaded["portal"]["token_file"], "/etc/kalisec-source-secrets/portal.token")

    def test_last_test_persists_and_is_invalidated_by_save(self):
        self.manager.save(payload(self.manager))
        entry = self.manager.describe()["connectors"][0]
        self.manager.record_test({"id": "portal", "generation": entry["generation"], "version": entry["_private"]["version"], "result": test_result()})
        self.assertEqual(self.manager.describe()["connectors"][0]["last_test"]["revision"], "a"*40)
        self.manager.save(payload(self.manager, token="rotated-test-token"))
        self.assertIsNone(self.manager.describe()["connectors"][0]["last_test"])

    def test_external_secret_rotation_invalidates_old_test(self):
        self.manager.save(payload(self.manager))
        entry = self.manager.describe()["connectors"][0]
        self.manager.record_test({"id": "portal", "generation": entry["generation"], "version": entry["_private"]["version"], "result": test_result()})
        self.store.objects["secret"]["metadata"]["resourceVersion"] = "999"
        self.assertIsNone(self.manager.describe()["connectors"][0]["last_test"])

    def test_old_generation_test_cannot_overwrite_current_configuration(self):
        self.manager.save(payload(self.manager))
        entry = self.manager.describe()["connectors"][0]
        self.manager.save(payload(self.manager, token="new-test-token"))
        with self.assertRaisesRegex(common.IntegrationError, "CONFLICT"):
            self.manager.record_test({"id": "portal", "generation": entry["generation"], "version": entry["_private"]["version"], "result": test_result()})

    def test_metadata_version_never_uses_secret_annotations_or_values(self):
        first = self.manager.describe()["version"]
        self.store.objects["secret"]["metadata"]["annotations"] = {"prior-apply": "sensitive-fixture"}
        self.assertEqual(first, self.manager.describe()["version"])

    def test_browser_description_strips_all_private_readiness_hints(self):
        self.manager.save(payload(self.manager))
        output = api.public_settings(self.manager.describe(), lambda _: True)
        serialized = json.dumps(output)
        self.assertNotIn("_private", serialized)
        self.assertNotIn("sha256", serialized)
        self.assertNotIn("fictional-token", serialized)
        self.assertNotIn("/etc/", serialized)
        self.assertEqual(output["connectors"][0]["mount_state"], "ready")


class ValidationTests(unittest.TestCase):
    def test_origin_accepts_general_private_hosts_and_rejects_control_endpoints(self):
        self.assertEqual(common.origin("https://gitlab.internal:8443/"), "https://gitlab.internal:8443")
        self.assertEqual(common.origin("https://10.2.3.4"), "https://10.2.3.4")
        rejected = ["http://gitlab.internal", "https://user:pass@gitlab.internal", "https://gitlab.internal/api", "https://gitlab.internal?key=x", "https://127.0.0.1", "https://localhost", "https://169.254.169.254", "https://[::1]", "https://2130706433", "https://0x7f000001", "https://metadata.google.internal", "https://[fd00:ec2::254]"]
        for value in rejected:
            with self.subTest(value=value), self.assertRaises(common.IntegrationError):
                common.origin(value)

    def test_duplicate_json_nonfinite_and_unknown_fields_are_rejected(self):
        for raw in (b'{"token":"first","token":"second"}', b'{"x":NaN}'):
            with self.assertRaises(common.IntegrationError):
                common.parse_json(raw)
        with self.assertRaises(common.IntegrationError):
            common.save_payload({"unexpected": "private-sentinel"})

    def test_read_body_limits_and_errors_do_not_echo_private_input(self):
        class Request:
            headers = {"content-type": "application/json"}
            async def stream(self):
                yield b'{"private":"private-sentinel",}'
        with self.assertRaises(common.IntegrationError) as caught:
            asyncio.run(api.read_body(Request(), 4096))
        self.assertEqual(str(caught.exception), "INTEGRATIONS_REQUEST_INVALID")
        with self.assertRaisesRegex(common.IntegrationError, "BODY_LIMIT"):
            asyncio.run(api.read_body(Request(), 2))

    def test_kubernetes_patch_has_exact_uid_and_resource_version_guards(self):
        store = cm.KubernetesStore()
        with patch.object(store, "request") as request:
            store.patch("secret", {"metadata": {"uid": "known", "resourceVersion": "17"}}, {"test": "synthetic"})
        kind, method, operations = request.call_args.args
        self.assertEqual((kind, method), ("secret", "PATCH"))
        self.assertEqual(operations[:2], [{"op": "test", "path": "/metadata/uid", "value": "known"}, {"op": "test", "path": "/metadata/resourceVersion", "value": "17"}])
        self.assertEqual(set(cm.KubernetesStore.RESOURCES), {"configmap", "secret", "policy"})
        with self.assertRaises(common.IntegrationError):
            store.request("arbitrary-resource")

    def test_manager_requires_shared_key_before_reading_a_body(self):
        manager = Mock()
        handler = object.__new__(cm.make_handler(manager, lambda: "x"*43))
        handler.path = "/v1/gitlab/connectors"
        handler.headers = {"X-Kalisec-Manager-Key": "wrong"}
        handler._send = Mock(); handler._body = Mock()
        handler._run("POST")
        handler._body.assert_not_called(); manager.save.assert_not_called()
        self.assertEqual(handler._send.call_args.args, (403, {"detail": "INTEGRATIONS_FORBIDDEN"}))

    def test_only_health_is_unauthenticated_and_has_no_kube_request(self):
        manager = Mock()
        handler = object.__new__(cm.make_handler(manager))
        handler.path = "/health/live"; handler._send = Mock()
        handler._run("GET")
        self.assertEqual(handler._send.call_args.args, (200, {"status": "ok"}))
        manager.describe.assert_not_called()


class Authorization:
    def __init__(self, deny=False):
        self.deny = deny
        self.events = []
    def check(self, *args):
        if self.deny:
            common.fail("FORBIDDEN", 403)
    def audit(self, org, subject, event, reference):
        self.events.append((event, reference))


class DirectClient:
    def __init__(self, manager):
        self.manager = manager
    def request(self, path, payload=None):
        return {"/v1/gitlab": lambda _: self.manager.describe(), "/v1/gitlab/connectors": self.manager.save,
                "/v1/gitlab/origins": self.manager.add_origin, "/v1/gitlab/test-results": self.manager.record_test}[path](payload)


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.store = MemoryStore(); self.manager = cm.Manager(self.store)
        self.manager.save(payload(self.manager))
        self.auth = Authorization()
        self.readiness = Mock(return_value=True)
        self.probe = Mock(return_value="a"*40)
        self.service = api.GitLabSettings(self.auth, DirectClient(self.manager), self.readiness, self.probe)

    def request(self):
        return {"generation": self.manager.describe()["connectors"][0]["generation"], "ref": "main"}

    def test_authorization_precedes_manager_access(self):
        manager = Mock(); service = api.GitLabSettings(Authorization(True), manager)
        with self.assertRaisesRegex(common.IntegrationError, "FORBIDDEN"):
            service.settings("org", "assessor")
        manager.request.assert_not_called()

    def test_org_admin_check_is_stricter_than_generic_write_role(self):
        cursor = MagicMock(); cursor.fetchone.return_value = (False,)
        connection = MagicMock(); connection.cursor.return_value.__enter__.return_value = cursor
        @contextmanager
        def scoped(_org):
            yield connection
        authorization = api.AdminAuthorization(scoped, Mock())
        with self.assertRaisesRegex(common.IntegrationError, "FORBIDDEN"):
            authorization.check("org", "assessor")
        self.assertIn("r.role_key='org_admin'", cursor.execute.call_args.args[0])
        cursor.fetchone.return_value = (True,)
        authorization.check("org", "admin")

    def test_navigation_does_not_probe_or_write(self):
        count = len(self.store.writes)
        self.service.settings("org", "admin")
        self.probe.assert_not_called()
        self.assertEqual(len(self.store.writes), count)

    def test_pending_mount_blocks_probe(self):
        self.readiness.return_value = False
        with self.assertRaisesRegex(common.IntegrationError, "MOUNT_PENDING"):
            self.service.test("org", "admin", "portal", self.request())
        self.probe.assert_not_called()

    def test_stale_generation_blocks_probe(self):
        with self.assertRaisesRegex(common.IntegrationError, "CONFLICT"):
            self.service.test("org", "admin", "portal", {"generation": "outdated", "ref": "main"})
        self.probe.assert_not_called()

    def test_success_is_explicit_read_only_probe_and_persisted(self):
        result = self.service.test("org", "admin", "portal", self.request())
        self.assertEqual(result["status"], "read_access_verified")
        self.assertTrue(result["last_test_saved"])
        self.assertEqual(self.manager.describe()["connectors"][0]["last_test"]["revision"], "a"*40)
        self.assertEqual(self.probe.call_count, 1)
        self.assertNotIn("fictional-token", json.dumps(self.auth.events))

    def test_failure_is_fixed_and_persisted_without_response_body(self):
        self.probe.side_effect = common.IntegrationError("INTEGRATIONS_GITLAB_AUTH", 502)
        result = self.service.test("org", "admin", "portal", self.request())
        self.assertEqual(result["status"], "failed")
        self.assertIsNone(result["revision"])
        self.assertTrue(result["last_test_saved"])

    def test_busy_probe_is_rejected_before_network(self):
        self.service.test_slot.acquire()
        try:
            with self.assertRaisesRegex(common.IntegrationError, "TEST_IN_PROGRESS"):
                self.service.test("org", "admin", "portal", self.request())
            self.probe.assert_not_called()
        finally:
            self.service.test_slot.release()

    def test_subprocess_is_bounded_and_never_passes_tokens_in_arguments(self):
        with patch.object(api.subprocess, "run", return_value=types.SimpleNamespace(returncode=0, stdout=b'{"revision":"'+b'a'*40+b'"}')) as run:
            self.assertEqual(api.run_probe({"token_file": "/mounted/token"}, "main"), "a"*40)
        self.assertEqual(run.call_args.kwargs["timeout"], 45)
        self.assertEqual(run.call_args.args[0][-2:], ["-m", "integrations.gitlab_probe"])
        self.assertNotIn("DATABASE_URL", run.call_args.kwargs["env"])
        with patch.object(api.subprocess, "run", side_effect=subprocess.TimeoutExpired(["child"], 45)):
            with self.assertRaisesRegex(common.IntegrationError, "GITLAB_TIMEOUT"):
                api.run_probe({}, "main")

    def test_mount_readiness_compares_credentials_and_policy_without_returning_them(self):
        entry = self.manager.describe()["connectors"][0]
        config = entry["_private"]["configuration"]
        revision = entry["_private"]["revision"].encode()
        with patch.object(provider, "_credential", return_value="fictional-token-for-tests"), patch.object(api, "limited_file", return_value=revision):
            self.assertTrue(api.mount_ready(entry, config_loader=lambda: {"portal": config}, policy_loader=policy))
        with patch.object(provider, "_credential", return_value="previous-token"), patch.object(api, "limited_file", return_value=revision):
            self.assertFalse(api.mount_ready(entry, config_loader=lambda: {"portal": config}, policy_loader=policy))
        with patch.object(provider, "_credential", return_value="fictional-token-for-tests"), patch.object(api, "limited_file", return_value=revision):
            self.assertFalse(api.mount_ready(entry, config_loader=lambda: {"portal": config}, policy_loader=lambda: {"origins": []}))

    def test_failed_completion_audit_preserves_committed_save_result(self):
        def record(org, subject, event, reference):
            if event == "integration.gitlab.saved":
                common.fail("STORAGE_UNAVAILABLE", 503)
        self.auth.audit = record
        result = self.service.save("org", "admin", payload(self.manager, token="rotated-fixture"))
        self.assertEqual(result["status"], "saved")
        self.assertFalse(result["audit_recorded"])
        self.assertEqual(cm.secret_text(self.store.objects["secret"]["data"], "portal.token"), "rotated-fixture")

    def test_failed_completion_audit_preserves_committed_origin(self):
        def record(org, subject, event, reference):
            if event == "integration.gitlab.server_added":
                common.fail("STORAGE_UNAVAILABLE", 503)
        self.auth.audit = record
        result = self.service.add_origin("org", "admin", {"version": self.manager.describe()["version"], "label": "Second", "base_url": "https://second.internal"})
        self.assertEqual(result["status"], "saved")
        self.assertFalse(result["audit_recorded"])
        self.assertEqual(len(self.manager.describe()["origins"]), 2)

    def test_failed_completion_audit_preserves_verified_test_result(self):
        def record(org, subject, event, reference):
            if event == "integration.gitlab.test_verified":
                common.fail("STORAGE_UNAVAILABLE", 503)
        self.auth.audit = record
        result = self.service.test("org", "admin", "portal", self.request())
        self.assertEqual(result["status"], "read_access_verified")
        self.assertTrue(result["last_test_saved"])
        self.assertFalse(result["audit_recorded"])

    def test_failed_request_audit_prevents_any_mutation(self):
        self.auth.audit = Mock(side_effect=common.IntegrationError("INTEGRATIONS_STORAGE_UNAVAILABLE", 503))
        count = len(self.store.writes)
        with self.assertRaises(common.IntegrationError):
            self.service.save("org", "admin", payload(self.manager, token="unwritten-fixture"))
        self.assertEqual(len(self.store.writes), count)


class TransportTests(unittest.TestCase):
    def config(self):
        return {"id": "portal", "label": "Portal", "base_url": "https://gitlab.example.internal", "project_id": 123,
                "token_file": "/etc/kalisec-source-secrets/portal.token", "ca_file": None}

    def test_lookup_makes_one_commit_get_no_archive_or_redirect(self):
        response = io.BytesIO(json.dumps({"id": "a"*40, "message": "private-commit-message"}).encode())
        response.status = 200; response.headers = {}
        opener = Mock(); opener.open.return_value = response
        with patch.object(probe, "load_policy", side_effect=policy), patch.object(provider, "_credential", return_value="fixture-token"):
            self.assertEqual(probe.lookup(self.config(), "feature/example", opener=opener), "a"*40)
        request = opener.open.call_args.args[0]
        self.assertEqual(request.method, "GET")
        self.assertIn("/repository/commits/feature%2Fexample?stats=false", request.full_url)
        self.assertNotIn("archive", request.full_url)
        self.assertEqual(opener.open.call_count, 1)

    def test_https_handler_uses_verified_context_without_removed_python_attribute(self):
        context = ssl.create_default_context()
        handler = probe.PinnedHTTPSHandler(context=context)
        with patch.object(handler, "do_open", return_value="fixture") as call:
            self.assertEqual(handler.https_open("request"), "fixture")
        call.assert_called_once_with(probe.PinnedHTTPSConnection, "request", context=context)

    def test_upstream_auth_body_is_not_returned(self):
        opener = Mock(); opener.open.side_effect = HTTPError("https://internal", 403, "private-error-body", {}, io.BytesIO(b"private-error-body"))
        with patch.object(probe, "load_policy", side_effect=policy), patch.object(provider, "_credential", return_value="fixture-token"):
            with self.assertRaises(common.IntegrationError) as caught:
                probe.lookup(self.config(), "main", opener=opener)
        self.assertEqual(str(caught.exception), "INTEGRATIONS_GITLAB_AUTH")

    def test_redirect_is_rejected(self):
        with self.assertRaisesRegex(common.IntegrationError, "GITLAB_REDIRECT"):
            probe.NoRedirect().redirect_request(None, None, 302, "redirect", {}, "https://elsewhere.invalid")

    def test_pinned_tls_rejects_mixed_private_and_loopback_answers(self):
        connection = probe.PinnedHTTPSConnection("gitlab.internal", context=ssl.create_default_context(), timeout=1)
        answers = [(2, 1, 6, "", ("10.0.0.5", 443)), (2, 1, 6, "", ("127.0.0.1", 443))]
        with patch.object(probe.socket, "getaddrinfo", return_value=answers), patch.object(probe.socket, "socket") as socket_factory:
            with self.assertRaisesRegex(common.IntegrationError, "GITLAB_ADDRESS_BLOCKED"):
                connection.connect()
        socket_factory.assert_not_called()

    def test_pinned_tls_uses_numeric_address_and_original_hostname(self):
        context = ssl.create_default_context()
        connection = probe.PinnedHTTPSConnection("gitlab.internal", context=context, timeout=1)
        raw = Mock(); tls = Mock()
        with patch.object(probe.socket, "getaddrinfo", return_value=[(2, 1, 6, "", ("10.0.0.5", 443))]), patch.object(probe.socket, "socket", return_value=raw), patch.object(context, "wrap_socket", return_value=tls) as wrap:
            connection.connect()
        raw.connect.assert_called_once_with(("10.0.0.5", 443))
        wrap.assert_called_once_with(raw, server_hostname="gitlab.internal")
        self.assertIs(connection.sock, tls)


class RouteTests(unittest.TestCase):
    def setUp(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        stub = types.ModuleType("app")
        stub.scoped_connection = Mock()
        stub.portal_audit = Mock()
        stub.tenant_context = lambda: ("fixture-org", "fixture-admin")
        application = FastAPI()
        with patch.dict(sys.modules, {"app": stub}):
            self.service = api.install_gitlab_settings(application)
        self.auth = Authorization()
        self.store = MemoryStore(); self.manager = cm.Manager(self.store)
        self.service.authorization = self.auth
        self.service.manager = DirectClient(self.manager)
        self.service.readiness = lambda _: False
        self.client = TestClient(application)

    def tearDown(self):
        self.client.close()

    def test_get_settings_is_private_and_uses_expected_contract(self):
        result = self.client.get("/api/integrations/gitlab")
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.headers["cache-control"], "no-store")
        self.assertEqual(result.json()["schema_version"], "kalisec.gitlab-settings.v1")
        self.assertEqual(result.json()["connectors"], [])

    def test_denied_admin_is_checked_before_large_invalid_body(self):
        self.auth.deny = True
        result = self.client.post("/api/integrations/gitlab/connectors", content=b"private-invalid", headers={"content-type": "application/json", "content-length": str(common.MAX_BODY+1)})
        self.assertEqual(result.status_code, 403)
        self.assertEqual(result.json(), {"detail": "INTEGRATIONS_FORBIDDEN"})
        self.assertEqual(self.store.writes, [])

    def test_invalid_secret_form_has_fixed_error(self):
        result = self.client.post("/api/integrations/gitlab/connectors", json={"token": "private-sentinel"})
        self.assertEqual(result.status_code, 422)
        self.assertEqual(result.json(), {"detail": "INTEGRATIONS_REQUEST_INVALID"})
        self.assertNotIn("private-sentinel", result.text)

    def test_ui_add_server_then_save_connection_is_real_and_remains_pending(self):
        response = self.client.post("/api/integrations/gitlab/origins", json={"version": self.manager.describe()["version"], "label": "New Server", "base_url": "https://new-gitlab.internal"})
        self.assertEqual(response.status_code, 200)
        identifier = response.json()["id"]
        request = payload(self.manager, origin_id=identifier)
        response = self.client.post("/api/integrations/gitlab/connectors", json=request)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "saved")
        self.assertEqual(response.json()["mount_state"], "pending")
        self.assertTrue(response.json()["audit_recorded"])
        self.assertEqual(self.manager.describe()["connectors"][0]["origin_id"], identifier)


if __name__ == "__main__":
    unittest.main()
