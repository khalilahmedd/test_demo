import contextlib
import copy
import io
import json
from pathlib import Path
import subprocess
import tempfile
import types
import unittest
from unittest.mock import patch

import recover_stage18_tmp as recovery


def deployment():
    return {"metadata": {"uid": "fixture-deployment", "resourceVersion": "9", "annotations": {"independent": "keep"}},
            "spec": {"replicas": 1, "template": {"metadata": {"labels": {"app": "aegis-core"}}, "spec": {
                "securityContext": {"runAsUser": 999, "runAsGroup": 999, "runAsNonRoot": True},
                "volumes": [{"name": "pg-ca", "configMap": {"name": "aegis-pg-ca"}}],
                "containers": [{"name": "sidecar", "image": "independent"}, {"name": "core", "image": recovery.IMAGE,
                    "env": [{"name": "DATABASE_URL", "valueFrom": {"secretKeyRef": {"name": "runtime", "key": "DATABASE_URL"}}}],
                    "securityContext": {"readOnlyRootFilesystem": True, "allowPrivilegeEscalation": False, "capabilities": {"drop": ["ALL"]}},
                    "volumeMounts": [{"name": "pg-ca", "mountPath": "/etc/aegis/pg", "readOnly": True}]}]}}}}


def apply_ops(value, operations):
    result = copy.deepcopy(value)
    for item in operations:
        parts = [p.replace("~1", "/").replace("~0", "~") for p in item["path"].split("/")[1:]]
        parent = result
        for part in parts[:-1]: parent = parent[int(part)] if isinstance(parent, list) else parent[part]
        key = int(parts[-1]) if isinstance(parent, list) and parts[-1] != "-" else parts[-1]
        if item["op"] == "test":
            if parent[key] != item["value"]: raise ValueError("CAS failed")
        elif item["op"] == "add":
            if isinstance(parent, list): parent.append(copy.deepcopy(item["value"])) if key == "-" else parent.insert(key, copy.deepcopy(item["value"]))
            else: parent[key] = copy.deepcopy(item["value"])
        elif item["op"] == "remove": del parent[key]
        else: raise AssertionError("Unsupported operation")
    return result


def state():
    return {"deployment_uid": "fixture-deployment", "marker": "owned-token", "image": recovery.IMAGE,
            "mount": copy.deepcopy(recovery.MOUNT), "volume": copy.deepcopy(recovery.VOLUME)}


def applied():
    value = deployment()
    return apply_ops(value, recovery.fix_operations(value, state()["marker"]))


OK = {"db": {"ok": True, "phase": "database_verified"}, "tmp": {"ok": True, "phase": "temporary_file_verified"}}
TMP_FAILED = {"db": {"ok": True}, "tmp": {"ok": False, "phase": "temporary_file", "class": "FileNotFoundError", "errno": 2}}


class ProbeTests(unittest.TestCase):
    def run_probe(self, role=("aegis_runtime", False, False), db_error=None, temp_error=None):
        class Cursor:
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def execute(self, _query):
                if db_error: raise db_error
            def fetchone(self): return role
        class Connection:
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def cursor(self): return Cursor()
        app = types.ModuleType("app")
        app.scoped_connection = lambda *_: Connection()
        output = io.StringIO()
        temp = patch("tempfile.TemporaryFile", side_effect=temp_error) if temp_error else contextlib.nullcontext()
        with patch.dict("sys.modules", {"app": app}), contextlib.redirect_stdout(output), temp:
            exec(compile(recovery.PROBE, "<probe>", "exec"), {})
        raw = output.getvalue()
        return json.loads(raw.splitlines()[-1][len(recovery.SENTINEL):]), raw

    def test_actual_temporary_file_round_trip(self):
        result, _ = self.run_probe()
        self.assertTrue(result["db"]["ok"] and result["tmp"]["ok"])

    def test_role_mismatch_retains_only_identity_flags(self):
        result, _ = self.run_probe(role=("fixture_owner", True, False))
        self.assertFalse(result["db"]["ok"])
        self.assertEqual(result["db"]["effective_role"], "fixture_owner")
        self.assertTrue(result["db"]["rolsuper"])
        self.assertEqual(result["tmp"]["phase"], "not_run")

    def test_database_exception_does_not_disclose_message(self):
        class DatabaseError(Exception): sqlstate = "28P01"
        result, raw = self.run_probe(db_error=DatabaseError("postgresql://user:PRIVATE@host/db"))
        self.assertEqual(result["db"]["sqlstate"], "28P01")
        self.assertNotIn("PRIVATE", raw)
        self.assertEqual(result["tmp"]["phase"], "not_run")

    def test_temp_error_is_distinct_and_message_not_exposed(self):
        result, raw = self.run_probe(temp_error=PermissionError(13, "PRIVATE path"))
        self.assertTrue(result["db"]["ok"])
        self.assertEqual(result["tmp"]["errno"], 13)
        self.assertNotIn("PRIVATE", raw)
        self.assertTrue(recovery.require_fixable(result))

    def test_app_startup_stdout_is_ignored_and_core_container_explicit(self):
        output = b"Ordinary app startup; should be discarded\n" + recovery.SENTINEL.encode() + json.dumps(OK).encode() + b"\n"
        with patch.object(recovery, "run", return_value=output) as run:
            self.assertEqual(recovery.probe(), OK)
        args = run.call_args.args[0]
        self.assertEqual(args[args.index("-c") + 1], "core")
        with patch.object(recovery, "run", return_value=b"unstructured output"):
            with self.assertRaises(RuntimeError): recovery.probe()

    def test_diagnostic_whitelists_fields(self):
        value = copy.deepcopy(OK); value["db"]["raw_message"] = "PRIVATE"
        output = io.StringIO()
        with contextlib.redirect_stdout(output): recovery.diagnostic(value)
        self.assertNotIn("PRIVATE", output.getvalue())

    def test_unknown_tmp_failure_stops_without_a_guess(self):
        for failure in ({"class": "OSError", "errno": 28}, {"class": "ValueError", "errno": None}):
            value = copy.deepcopy(TMP_FAILED); value["tmp"].update(failure)
            with self.assertRaises(RuntimeError): recovery.require_fixable(value)


class PatchTests(unittest.TestCase):
    def test_only_owned_fields_added_and_readonly_security_preserved(self):
        original = deployment()
        changed = apply_ops(original, recovery.fix_operations(original, "owned-token"))
        core = changed["spec"]["template"]["spec"]["containers"][1]
        self.assertEqual(core["securityContext"], original["spec"]["template"]["spec"]["containers"][1]["securityContext"])
        self.assertEqual(core["env"], original["spec"]["template"]["spec"]["containers"][1]["env"])
        self.assertEqual(core["image"], recovery.IMAGE)
        self.assertEqual(core["volumeMounts"][-1], recovery.MOUNT)
        self.assertEqual(changed["spec"]["template"]["spec"]["volumes"][-1], recovery.VOLUME)
        self.assertNotIn(recovery.MARKER, original["metadata"]["annotations"])
        self.assertEqual(changed["metadata"]["annotations"]["independent"], "keep")
        recovery.verify_applied(changed, state())

    def test_missing_array_and_annotation_fields_are_added(self):
        value = deployment()
        del value["metadata"]["annotations"]
        del value["spec"]["template"]["spec"]["volumes"]
        del value["spec"]["template"]["spec"]["containers"][1]["volumeMounts"]
        changed = apply_ops(value, recovery.fix_operations(value, "owned-token"))
        recovery.verify_applied(changed, state())

    def test_mount_volume_marker_and_image_collisions_stop(self):
        changes = [lambda d: d["metadata"]["annotations"].update({recovery.MARKER: "someone-else"}),
                   lambda d: d["spec"]["template"]["spec"]["volumes"].append(recovery.VOLUME),
                   lambda d: d["spec"]["template"]["spec"]["containers"][1]["volumeMounts"].append({"name": "other", "mountPath": "/tmp"}),
                   lambda d: d["spec"]["template"]["spec"]["containers"][1]["volumeMounts"].append({"name": "other", "mountPath": "/tmp/nested"}),
                   lambda d: d["spec"]["template"]["spec"]["containers"][1]["securityContext"].update(readOnlyRootFilesystem=False),
                   lambda d: d["spec"].update(replicas=2),
                   lambda d: d["spec"]["template"]["spec"]["containers"][1].update(image="stage18")]
        for change in changes:
            value = deployment(); change(value)
            with self.assertRaises(RuntimeError): recovery.fix_operations(value, "owned-token")

    def test_patch_includes_resource_version_cas(self):
        value = deployment()
        with patch.object(recovery, "run") as run:
            recovery.patch(value, recovery.fix_operations(value, "owned-token"))
        body = json.loads(run.call_args.args[1])
        self.assertEqual(body[0], {"op": "test", "path": "/metadata/resourceVersion", "value": "9"})

    def test_final_check_requires_exact_bound_mount_and_uid(self):
        changes = [lambda d: d["metadata"].update(uid="replaced"),
                   lambda d: d["spec"]["template"]["spec"]["volumes"][-1]["emptyDir"].update(sizeLimit="1Gi"),
                   lambda d: d["spec"]["template"]["spec"]["containers"][1]["volumeMounts"][-1].update(mountPath="/other"),
                   lambda d: d["spec"]["template"]["spec"]["containers"][1]["volumeMounts"].append(recovery.MOUNT)]
        for change in changes:
            value = applied(); change(value)
            with self.assertRaises(RuntimeError): recovery.verify_applied(value, state())


class RollbackTests(unittest.TestCase):
    def test_exact_owned_changes_restore_original(self):
        value = applied()
        self.assertEqual(apply_ops(value, recovery.rollback_operations(value, state())), deployment())

    def test_uncertain_patch_never_removes_other_marker_or_changed_mount(self):
        value = applied(); value["metadata"]["annotations"][recovery.MARKER] = "someone-else"
        with self.assertRaises(RuntimeError): recovery.rollback_operations(value, state())
        value = applied(); value["spec"]["template"]["spec"]["containers"][1]["volumeMounts"][-1]["readOnly"] = True
        with self.assertRaises(RuntimeError): recovery.rollback_operations(value, state())
        self.assertEqual(recovery.rollback_operations(deployment(), state()), [])

    def test_new_image_or_other_volume_consumer_preserved(self):
        value = applied(); value["spec"]["template"]["spec"]["containers"][1]["image"] = "stage18"
        with self.assertRaises(RuntimeError): recovery.rollback_operations(value, state())
        value = applied(); value["spec"]["template"]["spec"]["containers"][0]["volumeMounts"] = [recovery.MOUNT]
        with self.assertRaises(RuntimeError): recovery.rollback_operations(value, state())


class FlowTests(unittest.TestCase):
    def test_already_working_probe_makes_no_mutation(self):
        with patch.object(recovery, "get", return_value=deployment()), patch.object(recovery, "probe", return_value=OK), \
                patch.object(recovery, "patch") as mutation, patch.object(recovery, "drain") as drain, contextlib.redirect_stdout(io.StringIO()):
            recovery.apply_fix()
        mutation.assert_not_called(); drain.assert_not_called()

    def test_db_failure_makes_no_mutation(self):
        bad = {"db": {"ok": False, "phase": "database_connection"}, "tmp": {"ok": False}}
        with patch.object(recovery, "get", return_value=deployment()), patch.object(recovery, "probe", return_value=bad), \
                patch.object(recovery, "patch") as mutation, contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(RuntimeError): recovery.apply_fix()
        mutation.assert_not_called()

    def test_drift_during_drain_stops_before_backup_or_patch(self):
        changed = deployment(); changed["spec"]["template"]["spec"]["containers"][1]["env"].append({"name": "EXTRA", "value": "new"})
        with patch.object(recovery, "get", side_effect=[deployment(), changed]), patch.object(recovery, "probe", return_value=TMP_FAILED), \
                patch.object(recovery, "drain"), patch.object(recovery, "patch") as mutation, \
                patch.object(recovery, "backup_state") as backup, contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(RuntimeError): recovery.apply_fix()
        mutation.assert_not_called(); backup.assert_not_called()

    def test_failed_postcheck_triggers_owned_recovery(self):
        with patch.object(recovery, "get", side_effect=[deployment(), deployment(), applied()]), \
                patch.object(recovery, "probe", side_effect=[TMP_FAILED, TMP_FAILED, TMP_FAILED]), \
                patch.object(recovery.uuid, "uuid4", return_value="owned-token"), patch.object(recovery, "drain"), \
                patch.object(recovery, "backup_state", return_value=(Path("/fixture"), state())), \
                patch.object(recovery, "patch"), patch.object(recovery, "rollout"), patch.object(recovery, "rollback") as rollback, \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(RuntimeError): recovery.apply_fix()
        rollback.assert_called_once_with(Path("/fixture"), recovery=True)

    def test_cas_failure_attempts_marker_checked_recovery(self):
        failure = subprocess.CalledProcessError(1, ["kubectl"], stderr=b"private diagnostic")
        with patch.object(recovery, "get", side_effect=[deployment(), deployment()]), patch.object(recovery, "probe", return_value=TMP_FAILED), \
                patch.object(recovery, "drain"), patch.object(recovery, "backup_state", return_value=(Path("/fixture"), state())), \
                patch.object(recovery, "patch", side_effect=failure), patch.object(recovery, "rollback") as rollback, \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(subprocess.CalledProcessError): recovery.apply_fix()
        rollback.assert_called_once_with(Path("/fixture"), recovery=True)

    def test_backup_is_private(self):
        with tempfile.TemporaryDirectory() as temporary, patch.object(recovery.Path, "home", return_value=Path(temporary)):
            folder, _ = recovery.backup_state(deployment(), "owned-token")
            self.assertEqual(folder.stat().st_mode & 0o777, 0o700)
            for name in ("state.json", "deployment.json", "recover_stage18_tmp.py"):
                self.assertEqual((folder / name).stat().st_mode & 0o777, 0o600)


if __name__ == "__main__":
    unittest.main()
