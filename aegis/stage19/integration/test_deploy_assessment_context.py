"""Upgrade and rollback invariants without cluster access."""
import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent


def module(name, filename):
    spec = importlib.util.spec_from_file_location(name, HERE / filename)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


deploy = module("deploy_evidence", "deploy_assessment_context.py")
rollback = module("rollback_evidence", "rollback_assessment_context.py")
app_patch = module("patch_evidence", "patch_app.py")
drain = module("drain_evidence", "wait_for_work.py")


def core(image=None):
    return {"metadata": {"resourceVersion": "1"}, "spec": {"replicas": 1, "template": {"spec": {
        "nodeSelector": {"kubernetes.io/hostname": deploy.NODE}, "containers": [{"name": "core", "image": image or deploy.BASE_IMAGE,
            "resources": {"requests": {"memory": "512Mi"}, "limits": {"memory": "2Gi"}}, "imagePullPolicy": "IfNotPresent"}]}}}}


class DeploymentTest(unittest.TestCase):
    def test_only_stage18_single_worker_process_supported(self):
        value = core()
        self.assertEqual(deploy.validate_core(value), 0)
        for changed in (core("localhost/aegis/core:stage17-code-explorer-v1"), core(deploy.NEW_IMAGE)):
            with self.assertRaises(RuntimeError):
                deploy.validate_core(changed)
        changes = [lambda c: c["spec"].update(replicas=2),
                   lambda c: c["spec"]["template"]["spec"]["nodeSelector"].clear(),
                   lambda c: c["spec"]["template"]["spec"]["containers"][0].update(args=["--workers", "2"]),
                   lambda c: c["spec"]["template"]["spec"]["containers"][0].update(env=[{"name": "WEB_CONCURRENCY", "valueFrom": {"secretKeyRef": {}}}])]
        for change in changes:
            value = core()
            change(value)
            with self.assertRaises(RuntimeError):
                deploy.validate_core(value)

    def test_memory_preflight_preserves_higher_resources(self):
        value = core()
        container = value["spec"]["template"]["spec"]["containers"][0]
        container["resources"] = {"requests": {"memory": "2Gi"}, "limits": {"memory": "8Gi", "cpu": "5"}}
        before = copy.deepcopy(value)
        deploy.validate_core(value)
        self.assertEqual(value, before)
        container["resources"]["limits"]["memory"] = "1Gi"
        with self.assertRaises(RuntimeError):
            deploy.validate_core(value)

    def test_overlay_requires_verified_predecessor_and_counts_all_configmap_data(self):
        previous = "/* KALIL_SOURCE_INTAKE_V1 */\nsourceOverlay();"
        helpers = "function refreshNav( function api( X-Kalisec-Request function route(\n"
        web = {"data": {"app.js": helpers + previous, "index.html": "existing page"}}
        with patch.object(deploy, "STAGE18_OVERLAY_SHA", hashlib.sha256(previous.encode()).hexdigest()):
            old, new = deploy.web_with_overlay(web, "/* KALIL_ASSESSMENT_CONTEXT_V1 */")
            self.assertTrue(new.startswith(old))
            self.assertEqual(web["data"]["index.html"], "existing page")
            tampered = copy.deepcopy(web)
            tampered["data"]["app.js"] += "changed"
            with self.assertRaises(RuntimeError):
                deploy.web_with_overlay(tampered, "overlay")
            huge = copy.deepcopy(web)
            huge["data"]["independent"] = "x" * 850000
            with self.assertRaises(RuntimeError):
                deploy.web_with_overlay(huge, "overlay")

    def test_patches_compare_resource_version_and_owned_fields(self):
        with patch.object(deploy, "run") as run:
            deploy.patch("deployment", "aegis-core", core(), [{"op": "test", "path": "/owned", "value": "old"}])
        body = json.loads(run.call_args.args[1])
        self.assertEqual(body[0], {"op": "test", "path": "/metadata/resourceVersion", "value": "1"})
        self.assertEqual(body[1]["path"], "/owned")

    def test_app_patch_keeps_existing_code_and_refuses_wrong_stage(self):
        original = ("def scoped_connection(): pass\ndef require_portal_role(): pass\n"
                    "code_explorer_repository = install_code_explorer(app)\n"
                    "source_intake_repository = install_source_intake(app)\n")
        result = app_patch.patched(original)
        self.assertTrue(result.startswith(original))
        self.assertEqual(result.count("assessment_context_repository = install_assessment_context(app)"), 1)
        with self.assertRaises(ValueError):
            app_patch.patched(result)
        with self.assertRaises(ValueError):
            app_patch.patched("def scoped_connection(): pass")

    def test_build_privilege_is_confined_to_ephemeral_local_builder(self):
        spec = deploy.builder_manifest()["spec"]
        self.assertFalse(spec["automountServiceAccountToken"])
        self.assertEqual(spec["containers"][0]["imagePullPolicy"], "Never")
        self.assertEqual(spec["nodeSelector"], {"kubernetes.io/hostname": deploy.NODE})


class RollbackTest(unittest.TestCase):
    def setUp(self):
        self.state = {"old_image": deploy.BASE_IMAGE, "new_image": deploy.NEW_IMAGE,
                      "old_web_sha256": hashlib.sha256(b"old").hexdigest(), "new_web_sha256": hashlib.sha256(b"new").hexdigest()}

    def test_core_rollback_only_changes_image_and_preserves_other_resources(self):
        value = core(deploy.NEW_IMAGE)
        value["spec"]["template"]["spec"]["containers"].insert(0, {"name": "sidecar", "image": "independent"})
        before = copy.deepcopy(value)
        ops, notes = rollback.core_changes(value, self.state)
        self.assertFalse(notes)
        self.assertEqual(value, before)
        self.assertEqual([p["path"] for p in ops if p["op"] == "replace"], ["/spec/template/spec/containers/1/image"])
        self.assertFalse(rollback.core_changes(core("independent"), self.state)[0])

    def test_web_rollback_refuses_independent_edits(self):
        self.assertEqual(rollback.web_changes({"data": {"app.js": "new"}}, self.state, "old")[0][0]["value"], "old")
        self.assertFalse(rollback.web_changes({"data": {"app.js": "independent"}}, self.state, "old")[0])
        self.assertEqual(rollback.web_changes({"data": {"app.js": "old"}}, self.state, "old"), ([], []))

    def test_conflict_refetch_rechecks_before_patch(self):
        first, second = core(deploy.NEW_IMAGE), core("independent")
        failure = subprocess.CalledProcessError(1, ["kubectl"], stderr=b"the object has been modified")
        with patch.object(rollback, "get", side_effect=[first, second]), patch.object(rollback, "patch", side_effect=failure) as patched:
            changed, notices = rollback.restore("deployment", "aegis-core", lambda c: rollback.core_changes(c, self.state))
        self.assertFalse(changed)
        self.assertTrue(notices)
        self.assertEqual(patched.call_count, 1)

    def test_nonconflict_failure_is_not_retried(self):
        failure = subprocess.CalledProcessError(1, ["kubectl"], stderr=b"Forbidden")
        with patch.object(rollback, "get", return_value=core(deploy.NEW_IMAGE)), patch.object(rollback, "patch", side_effect=failure) as patched:
            changed, notices = rollback.restore("deployment", "aegis-core", lambda c: rollback.core_changes(c, self.state))
        self.assertFalse(changed)
        self.assertTrue(notices)
        self.assertEqual(patched.call_count, 1)


class DrainTest(unittest.TestCase):
    def test_slot_state_requires_typed_processing_flag(self):
        from io import BytesIO
        class Opener:
            def __init__(self, value): self.value = value
            def open(self, url, timeout):
                if url != drain.ENDPOINT: raise AssertionError("unexpected destination")
                return BytesIO(json.dumps(self.value).encode())
        self.assertEqual(drain.slots_busy(Opener([{"is_processing": True}])), 1)
        self.assertEqual(drain.slots_busy(Opener([{"is_processing": False}])), 0)
        for invalid in ([], {}, [{"is_processing": "false"}], [{}]):
            with self.assertRaises(ValueError):
                drain.slots_busy(Opener(invalid))


if __name__ == "__main__":
    unittest.main()
