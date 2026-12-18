"""Capability inventory checks: truthful status and no accidental network access."""
from contextlib import contextmanager
import importlib.util
import json
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch

from fastapi import FastAPI, HTTPException

spec = importlib.util.spec_from_file_location("integrations_capability_test_target", Path(__file__).with_name("capabilities.py"))
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class CapabilityTests(unittest.TestCase):
    def test_absent_modules_do_not_claim_adapters_or_engines(self):
        value = module.capabilities(FastAPI(), {})
        self.assertTrue(all(not item["available"] for item in value["modules"]))
        self.assertTrue(all(item["adapter_status"] == "not_implemented" for item in value["tools"]))
        self.assertEqual(value["qwen"]["readiness"], "not_checked")

    def test_registered_modules_are_separate_from_tool_execution(self):
        app = SimpleNamespace(routes=[SimpleNamespace(path=path) for item in module.MODULES for path in item[2]])
        with patch("socket.socket", side_effect=AssertionError("No connectivity check allowed")):
            value = module.capabilities(app, {"KALIL_QWEN_ENABLED": "true", "KALIL_QWEN_URL": "private-only", "KALIL_QWEN_MODEL": "Qwen3-32B"})
        tools = {item["id"]: item for item in value["tools"]}
        self.assertTrue(value["qwen"]["configured"])
        self.assertEqual(tools["burp"]["adapter_status"], "implemented")
        self.assertEqual(tools["burp"]["execution_status"], "not_implemented")
        self.assertEqual(tools["semgrep"]["adapter_status"], "manual_reference")
        self.assertEqual(tools["gitlab"]["execution_status"], "read_only_source_capture")
        self.assertEqual(tools["zap"]["adapter_status"], "not_implemented")
        self.assertEqual(tools["jmeter"]["adapter_status"], "not_implemented")
        self.assertNotIn("private-only", json.dumps(value))

    def test_optional_pdf_is_reported_independently(self):
        paths = [path for item in module.MODULES if item[0] != "private_pdf" for path in item[2]]
        value = module.capabilities(SimpleNamespace(routes=[SimpleNamespace(path=p) for p in paths]), {})
        states = {item["id"]: item["available"] for item in value["modules"]}
        self.assertFalse(states["private_pdf"])
        self.assertTrue(states["assessment_evidence"])

    def test_unexpected_model_or_credentials_are_not_disclosed(self):
        value = module.capabilities(FastAPI(), {"KALIL_QWEN_ENABLED": "true", "KALIL_QWEN_URL": "sensitive-host", "KALIL_QWEN_MODEL": "secret-value", "TOKEN": "private-token"})
        raw = json.dumps(value)
        for secret in ("sensitive-host", "secret-value", "private-token"):
            self.assertNotIn(secret, raw)
        self.assertIsNone(value["qwen"]["model"])
        self.assertFalse(value["qwen"]["configured"])

    def test_route_authorizes_and_uses_private_headers(self):
        app = FastAPI()
        calls = []
        @contextmanager
        def connection(org):
            calls.append(org)
            yield object()
        def role(conn, org, subject):
            calls.append((org, subject))
        fake = ModuleType("app")
        fake.scoped_connection = connection
        fake.tenant_context = lambda: ("org", "assessor")
        fake.require_portal_role = role
        with patch.dict(sys.modules, {"app": fake}):
            module.install_capabilities(app)
        route = next(item for item in app.routes if item.path == "/api/integrations/capabilities")
        response = route.endpoint(("org", "assessor"))
        self.assertEqual(calls, ["org", ("org", "assessor")])
        self.assertEqual(response.headers["cache-control"], "no-store")

    def test_route_preserves_denial_and_sanitizes_storage_error(self):
        for error, status, detail in [(HTTPException(403, "Insufficient permissions"), 403, "Insufficient permissions"),
                                      (RuntimeError("postgres://private:password@host"), 503, "INTEGRATIONS_STATUS_UNAVAILABLE")]:
            app = FastAPI()
            @contextmanager
            def connection(org):
                raise error
                yield
            fake = ModuleType("app")
            fake.scoped_connection = connection
            fake.tenant_context = lambda: ("org", "subject")
            fake.require_portal_role = lambda *args: None
            with patch.dict(sys.modules, {"app": fake}):
                module.install_capabilities(app)
            route = next(item for item in app.routes if item.path == "/api/integrations/capabilities")
            with self.assertRaises(HTTPException) as caught:
                route.endpoint(("org", "subject"))
            self.assertEqual(caught.exception.status_code, status)
            self.assertEqual(caught.exception.detail, detail)


if __name__ == "__main__":
    unittest.main()
