"""Offline rollback safety checks; every Kubernetes operation is mocked."""

from __future__ import annotations

import contextlib
import copy
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import rollback_pdf_library as rollback


OLD_JS = "existing portal"
NEW_JS = "existing portal\nPDF overlay"


def rollback_state():
    return {
        "old_image": "old-image",
        "new_image": "new-image",
        "old_web_sha256": hashlib.sha256(OLD_JS.encode()).hexdigest(),
        "new_web_sha256": hashlib.sha256(NEW_JS.encode()).hexdigest(),
        "old_body_size": None,
        "new_body_size": "12m",
        "memory_changed": True,
        "old_memory_limits_value": "512Mi",
        "new_memory_limits_value": "1Gi",
        "old_memory_requests_value": "128Mi",
        "new_memory_requests_value": "256Mi",
    }


def core_resource():
    return {
        "metadata": {"resourceVersion": "10"},
        "spec": {"template": {"spec": {"containers": [{
            "name": "core",
            "image": "new-image",
            "env": [{"name": "UNCHANGED", "value": "yes"}],
            "resources": {
                "limits": {"memory": "1Gi", "cpu": "1"},
                "requests": {"memory": "256Mi", "cpu": "100m"},
            },
        }]}}},
    }


def resource_set():
    return {
        "deployment": core_resource(),
        "configmap": {
            "metadata": {"resourceVersion": "20"},
            "data": {"app.js": NEW_JS, "index.html": "unchanged"},
        },
        "ingress": {
            "metadata": {
                "resourceVersion": "30",
                "annotations": {rollback.ANNOTATION: "12m", "other": "unchanged"},
            },
            "spec": {"tls": ["unchanged"]},
        },
    }


class RollbackTests(unittest.TestCase):
    def test_core_image_and_memory_are_one_scoped_patch(self):
        current = core_resource()
        before = copy.deepcopy(current)
        operations, errors = rollback._core_changes(current, rollback_state())
        self.assertEqual(errors, [])
        self.assertEqual(current, before)
        writes = [operation for operation in operations if operation["op"] != "test"]
        self.assertEqual(
            [operation["path"].split("/")[-1] for operation in writes],
            ["image", "memory", "memory"],
        )
        self.assertEqual(
            [operation["value"] for operation in writes],
            ["old-image", "512Mi", "128Mi"],
        )

    def test_previously_absent_memory_removes_only_leaves(self):
        state = rollback_state()
        state["old_memory_limits_value"] = None
        state["old_memory_requests_value"] = None
        operations, errors = rollback._core_changes(core_resource(), state)
        removed = [operation["path"] for operation in operations if operation["op"] == "remove"]
        self.assertEqual(len(removed), 2)
        self.assertTrue(all(path.endswith("/memory") for path in removed))
        self.assertFalse(errors)

    def test_independent_memory_preserves_pair_and_restores_image(self):
        current = core_resource()
        container = current["spec"]["template"]["spec"]["containers"][0]
        container["resources"]["requests"]["memory"] = "2Gi"
        operations, errors = rollback._core_changes(current, rollback_state())
        self.assertTrue(errors)
        self.assertEqual(
            [operation["path"] for operation in operations if operation["op"] != "test"],
            ["/spec/template/spec/containers/0/image"],
        )

    def test_independent_image_preserves_core_resources(self):
        current = core_resource()
        current["spec"]["template"]["spec"]["containers"][0]["image"] = "independent-image"
        operations, errors = rollback._core_changes(current, rollback_state())
        self.assertEqual(operations, [])
        self.assertTrue(errors)

    def test_old_state_is_idempotent(self):
        current = core_resource()
        container = current["spec"]["template"]["spec"]["containers"][0]
        container["image"] = "old-image"
        container["resources"]["limits"]["memory"] = "512Mi"
        container["resources"]["requests"]["memory"] = "128Mi"
        self.assertEqual(rollback._core_changes(current, rollback_state()), ([], []))

    def test_conflict_refetches_and_rechecks_new_value(self):
        first = core_resource()
        second = core_resource()
        second["metadata"]["resourceVersion"] = "11"
        error = subprocess.CalledProcessError(1, ["kubectl"], stderr=b"Error from server (Conflict)")
        with patch.object(rollback, "get", side_effect=[first, second]) as get:
            with patch.object(rollback, "patch", side_effect=[error, None]) as send:
                changed, errors = rollback._restore_resource(
                    "deployment", "aegis-core",
                    lambda current: rollback._core_changes(current, rollback_state()),
                )
        self.assertTrue(changed)
        self.assertFalse(errors)
        self.assertEqual(get.call_count, 2)
        self.assertEqual(send.call_args_list[1].args[2]["metadata"]["resourceVersion"], "11")

    def test_conflict_never_overwrites_independent_next_value(self):
        first = core_resource()
        second = core_resource()
        second["spec"]["template"]["spec"]["containers"][0]["image"] = "independent-image"
        error = subprocess.CalledProcessError(
            1, ["kubectl"], stderr=b"jsonpatch test operation does not apply",
        )
        with patch.object(rollback, "get", side_effect=[first, second]):
            with patch.object(rollback, "patch", side_effect=error) as send:
                changed, errors = rollback._restore_resource(
                    "deployment", "aegis-core",
                    lambda current: rollback._core_changes(current, rollback_state()),
                )
        self.assertFalse(changed)
        self.assertTrue(errors)
        self.assertEqual(send.call_count, 1)

    def test_conflict_retry_is_bounded(self):
        error = subprocess.CalledProcessError(1, ["kubectl"], stderr=b"HTTP 409")
        with patch.object(rollback, "get", return_value=core_resource()) as get:
            with patch.object(rollback, "patch", side_effect=error) as send:
                changed, errors = rollback._restore_resource(
                    "deployment", "aegis-core",
                    lambda current: rollback._core_changes(current, rollback_state()),
                )
        self.assertFalse(changed)
        self.assertTrue(errors)
        self.assertEqual(send.call_count, 3)
        self.assertEqual(get.call_count, 3)

    def test_forbidden_is_not_retried(self):
        error = subprocess.CalledProcessError(1, ["kubectl"], stderr=b"Error from server (Forbidden)")
        with patch.object(rollback, "get", return_value=core_resource()):
            with patch.object(rollback, "patch", side_effect=error) as send:
                changed, errors = rollback._restore_resource(
                    "deployment", "aegis-core",
                    lambda current: rollback._core_changes(current, rollback_state()),
                )
        self.assertFalse(changed)
        self.assertTrue(errors)
        self.assertEqual(send.call_count, 1)

    def run_rollback(self, *, fail_web=False, corrupt_backup=False, independent_web=False):
        resources = resource_set()
        events = []
        if independent_web:
            resources["configmap"]["data"]["app.js"] = "independent app"

        def get(kind, _name):
            events.append(("get", kind))
            return copy.deepcopy(resources[kind])

        def send(kind, _name, _current, _operations):
            events.append(("patch", kind))

        def run(args, *_args, **_kwargs):
            events.append(("run", tuple(args)))
            if fail_web and "status" in args and "deployment/kalisec-web" in args:
                raise subprocess.CalledProcessError(
                    1, args, stderr=b"timed out waiting for web rollout",
                )

        with tempfile.TemporaryDirectory() as directory:
            backup = Path(directory)
            (backup / "rollback-state.json").write_text(json.dumps(rollback_state()))
            (backup / "app.js").write_text("corrupt" if corrupt_backup else OLD_JS)
            with contextlib.ExitStack() as stack:
                stack.enter_context(patch.object(sys, "argv", [rollback.__file__, directory]))
                stack.enter_context(patch.object(rollback, "get", side_effect=get))
                stack.enter_context(patch.object(rollback, "patch", side_effect=send))
                stack.enter_context(patch.object(rollback, "run", side_effect=run))
                stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
                stack.enter_context(contextlib.redirect_stderr(io.StringIO()))
                result = rollback.main()
        return result, events

    def test_web_rollout_failure_does_not_block_other_restorations(self):
        result, events = self.run_rollback(fail_web=True)
        self.assertEqual(result, 1)
        self.assertEqual(
            [event[1] for event in events if event[0] == "patch"],
            ["configmap", "deployment", "ingress"],
        )
        first_run = next(index for index, event in enumerate(events) if event[0] == "run")
        self.assertTrue(all(
            index < first_run for index, event in enumerate(events) if event[0] == "patch"
        ))
        self.assertTrue(any(
            event[0] == "run" and "deployment/aegis-core" in event[1] for event in events
        ))

    def test_damaged_web_backup_does_not_block_core_or_ingress(self):
        result, events = self.run_rollback(corrupt_backup=True)
        self.assertEqual(result, 1)
        self.assertEqual(
            [event[1] for event in events if event[0] == "patch"],
            ["deployment", "ingress"],
        )

    def test_independent_web_does_not_block_core_or_ingress(self):
        result, events = self.run_rollback(independent_web=True)
        self.assertEqual(result, 1)
        self.assertEqual(
            [event[1] for event in events if event[0] == "patch"],
            ["deployment", "ingress"],
        )

    def test_full_restore_success(self):
        result, _events = self.run_rollback()
        self.assertEqual(result, 0)

    def test_ingress_removal_keeps_other_annotations_and_spec(self):
        current = resource_set()["ingress"]
        before = copy.deepcopy(current)
        operations, errors = rollback._ingress_changes(current, rollback_state())
        self.assertEqual(current, before)
        self.assertFalse(errors)
        self.assertEqual(operations, [{
            "op": "remove",
            "path": "/metadata/annotations/nginx.ingress.kubernetes.io~1proxy-body-size",
        }])

    def test_patch_includes_resource_version_test(self):
        with patch.object(rollback, "run") as run:
            rollback.patch("deployment", "aegis-core", core_resource(), [])
        wire = json.loads(run.call_args.args[1])
        self.assertEqual(wire, [{
            "op": "test", "path": "/metadata/resourceVersion", "value": "10",
        }])


if __name__ == "__main__":
    unittest.main()
