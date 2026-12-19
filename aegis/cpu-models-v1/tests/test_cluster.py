"""Offline deployment safety/regression fixtures; no cluster or model is contacted."""
import copy
import importlib.util
import io
import json
from pathlib import Path
import stat
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


spec = importlib.util.spec_from_file_location(
    "cpu_cluster", Path(__file__).resolve().parents[1] / "cluster.py")
cluster = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cluster)
OWNER = "fixture-owner"


def pod(cpu="2", memory="4Gi", name="existing", owner=None, suite=False):
    value = {
        "metadata": {"name": name, "namespace": cluster.NS, "uid": "uid-" + name,
                     "labels": {}, "annotations": {}},
        "spec": {"containers": [{"name": "workload", "resources": {
            "requests": {"cpu": cpu, "memory": memory}, "limits": {"memory": memory}}}]},
        "status": {"phase": "Running"},
    }
    if suite:
        value["metadata"]["labels"][cluster.LABEL] = cluster.SUITE
    if owner:
        value["metadata"]["annotations"][cluster.OWNER] = owner
    return value


def fixture_plan():
    return {
        "schema_version": "kalisec.cpu-plan.v1",
        "created_at": "2026-12-19T10:00:00+00:00",
        "cluster_uid": "fixture-cluster",
        "baseline": {"uid": "baseline-uid", "spec_sha256": "baseline-digest"},
        "core": {"uid": "core-uid", "spec_sha256": "core-digest",
                 "selector": {"matchLabels": {"app": "aegis-core"}},
                 "egress_policy_names": []},
        "node": {"name": "worker-a", "uid": "worker-uid", "hostname_label": "worker-a"},
        "storage": {
            "volume_source": {"hostPath": {"path": "/var/lib/kali-sec/ai", "type": "Directory"}},
            "original_subpath": "models",
            "bundle_subpath": "models/" + cluster.STORE,
            "worker_download_directory": "/var/lib/kali-sec/ai/models/" + cluster.STORE,
        },
        "capacity": {"metrics_available": True},
        "tolerations": [],
        "profile": copy.deepcopy(cluster.PROFILE),
        "manifest_sha256": cluster.digest(cluster.load_manifest()),
    }


def model_deployment(volume, subpath=None):
    mount = {"name": "model-volume", "mountPath": "/models"}
    if subpath is not None:
        mount["subPath"] = subpath
    return {"spec": {"template": {"spec": {
        "containers": [{"name": "llama-server", "image": "existing-image", "volumeMounts": [mount]}],
        "volumes": [dict({"name": "model-volume"}, **volume)],
    }}}}


def policy(name="external", ingress=None, egress=None, labels=None, owner=None):
    value = {"metadata": {"name": name, "annotations": {}},
             "spec": {"podSelector": {"matchLabels": labels or {}}}}
    types = []
    if ingress is not None:
        value["spec"]["ingress"] = ingress
        types.append("Ingress")
    if egress is not None:
        value["spec"]["egress"] = egress
        types.append("Egress")
    value["spec"]["policyTypes"] = types or ["Ingress"]
    if owner:
        value["metadata"]["annotations"][cluster.OWNER] = owner
    return value


class ResourceAndStorageTests(unittest.TestCase):
    def test_quantities_match_actual_cluster_and_metrics_units(self):
        self.assertEqual(cluster.quantity("19877m"), cluster.decimal.Decimal("19.877"))
        self.assertEqual(cluster.quantity("639150592"), 639150592)
        self.assertEqual(cluster.quantity("2Gi"), 2 * cluster.GIB)
        self.assertEqual(cluster.quantity("125000000n"), cluster.decimal.Decimal("0.125"))
        self.assertEqual(cluster.quantity("1e3"), 1000)
        for bad in ("NaN", "2GiB", "100%", ""):
            with self.subTest(bad=bad), self.assertRaises(cluster.Stop):
                cluster.quantity(bad)

    def test_init_sidecars_peak_and_overhead_are_reserved(self):
        value = pod(cpu="3", memory="4Gi")
        value["spec"]["initContainers"] = [
            {"name": "sidecar", "restartPolicy": "Always", "resources": {
                "requests": {"cpu": "1", "memory": "1Gi"}}},
            {"name": "init", "resources": {"requests": {"cpu": "8", "memory": "7Gi"}}},
        ]
        value["spec"]["overhead"] = {"cpu": "100m", "memory": "64Mi"}
        result = cluster.resource_requests(value)
        self.assertEqual(result["cpu"], cluster.decimal.Decimal("9.1"))
        self.assertEqual(result["memory"], 8 * cluster.GIB + 64 * 1024 ** 2)

    def test_hostpath_with_existing_subpath_keeps_correct_worker_and_pod_paths(self):
        value = model_deployment({"hostPath": {"path": "/var/lib/kali-sec/ai"}}, "models")
        original = copy.deepcopy(value)
        storage, _ = cluster.locate_storage(value)
        self.assertEqual(storage["bundle_subpath"], "models/" + cluster.STORE)
        self.assertEqual(storage["worker_download_directory"],
                         "/var/lib/kali-sec/ai/models/" + cluster.STORE)
        self.assertEqual(value, original)

    def test_pvc_is_reused_readonly_and_nested_subpath_is_retained(self):
        value = model_deployment({"persistentVolumeClaim": {"claimName": "ai-models"}}, "data/models")
        storage, _ = cluster.locate_storage(value)
        self.assertEqual(storage["volume_source"]["persistentVolumeClaim"],
                         {"claimName": "ai-models", "readOnly": True})
        self.assertEqual(storage["bundle_subpath"], "data/models/" + cluster.STORE)
        self.assertIsNone(storage["worker_download_directory"])
        self.assertNotIn("readOnly", value["spec"]["template"]["spec"]["volumes"][0]["persistentVolumeClaim"])

    def test_storage_rejects_traversal_dynamic_paths_and_database_root(self):
        for subpath in ("../models", "/absolute", "models/../../other"):
            with self.subTest(subpath=subpath), self.assertRaises(cluster.Stop):
                cluster.locate_storage(model_deployment({"hostPath": {"path": "/safe/models"}}, subpath))
        for protected in ("/var/lib/kali-sec/postgres", "/var/lib/kali-sec/postgres/nested/models"):
            with self.subTest(protected=protected), self.assertRaises(cluster.Stop):
                cluster.locate_storage(model_deployment({"hostPath": {"path": protected}}))
        value = model_deployment({"hostPath": {"path": "/safe/models"}})
        value["spec"]["template"]["spec"]["containers"][0]["volumeMounts"][0]["subPathExpr"] = "$(NODE_NAME)"
        with self.assertRaises(cluster.Stop):
            cluster.locate_storage(value)

    def test_generated_objects_are_additive_private_and_runtime_pinned(self):
        plan = fixture_plan()
        objects = cluster.resource_objects(plan, OWNER, "fixture-not-live-key")
        self.assertEqual(len(objects), 11)
        self.assertFalse(any(o["metadata"]["name"] in {cluster.BASE, cluster.CORE, "kalisec-web"} for o in objects))
        deployments = [o for o in objects if o["kind"] == "Deployment"]
        self.assertEqual(len(deployments), 4)
        requested_cpu = 0
        requested_memory = 0
        for deployment in deployments:
            template = deployment["spec"]["template"]
            spec = template["spec"]
            container = spec["containers"][0]
            self.assertIn("@sha256:", container["image"])
            self.assertEqual(spec["nodeSelector"]["kubernetes.io/hostname"], "worker-a")
            self.assertFalse(spec["automountServiceAccountToken"])
            self.assertTrue(container["securityContext"]["readOnlyRootFilesystem"])
            self.assertTrue(container["volumeMounts"][0]["readOnly"])
            self.assertEqual(container["volumeMounts"][0]["subPath"], "models/" + cluster.STORE)
            args = container["args"]
            self.assertEqual(args[args.index("--n-gpu-layers") + 1], "0")
            self.assertEqual(args[args.index("--parallel") + 1], "1")
            self.assertIn("--no-webui", args)
            self.assertIn("--offline", args)
            self.assertIn("--api-key-file", args)
            self.assertNotIn("fixture-not-live-key", json.dumps(deployment))
            requested_cpu += cluster.quantity(container["resources"]["requests"]["cpu"])
            requested_memory += cluster.quantity(container["resources"]["requests"]["memory"])
        self.assertEqual(requested_cpu, 8)
        self.assertEqual(requested_memory, 38 * cluster.GIB)
        vision = next(d for d in deployments if d["metadata"]["name"] == "qwen3-vision-cpu")
        self.assertIn("--no-mmproj-offload", vision["spec"]["template"]["spec"]["containers"][0]["args"])
        self.assertTrue(all(o["spec"]["type"] == "ClusterIP" for o in objects if o["kind"] == "Service"))

    def test_new_network_rule_uses_namespace_and_core_selector_together(self):
        objects = cluster.resource_objects(fixture_plan(), OWNER, "fixture-key")
        network = next(o for o in objects if o["kind"] == "NetworkPolicy")
        rule = network["spec"]["ingress"][0]
        self.assertEqual(len(rule["from"]), 1)
        peer = rule["from"][0]
        self.assertEqual(peer["namespaceSelector"]["matchLabels"]["kubernetes.io/metadata.name"], cluster.CORE_NS)
        self.assertEqual(peer["podSelector"], {"matchLabels": {"app": "aegis-core"}})
        self.assertEqual(network["spec"]["egress"], [])


class PolicyAndCapacityTests(unittest.TestCase):
    def test_taints_require_stable_matching_toleration(self):
        node = {"spec": {"taints": [{"key": "dedicated", "value": "ai", "effect": "NoSchedule"}]}}
        with self.assertRaises(cluster.Stop):
            cluster.validate_taints(node, [])
        cluster.validate_taints(node, [{"key": "dedicated", "value": "ai", "effect": "NoSchedule"}])
        cluster.validate_taints(node, [{"operator": "Exists"}])
        node["spec"]["taints"][0]["effect"] = "NoExecute"
        with self.assertRaises(cluster.Stop):
            cluster.validate_taints(node, [{"key": "dedicated", "operator": "Exists", "tolerationSeconds": 60}])
        cluster.validate_taints(node, [{"key": "dedicated", "operator": "Exists"}])

    def test_additive_foreign_ingress_or_egress_allowance_is_rejected(self):
        for value in (policy(ingress=[{}]), policy(egress=[{}])):
            with self.subTest(value=value), self.assertRaises(cluster.Stop):
                cluster.validate_model_policies([value])

    def test_unrelated_policy_and_default_deny_do_not_block_install(self):
        cluster.validate_model_policies([
            policy(ingress=[{}], egress=[{}], labels={"app": "unrelated"}),
            policy(name="deny", ingress=[], egress=[]),
        ])

    def test_resume_skips_only_the_exact_owned_suite_policy(self):
        owned = policy(name=cluster.POLICY, ingress=[{}], egress=[], owner=OWNER)
        cluster.validate_model_policies([owned], owner=OWNER)
        for altered in (dict(owned, metadata={"name": "other", "annotations": {cluster.OWNER: OWNER}}),
                        dict(owned, metadata={"name": cluster.POLICY, "annotations": {cluster.OWNER: "foreign"}})):
            with self.subTest(altered=altered), self.assertRaises(cluster.Stop):
                cluster.validate_model_policies([altered], owner=OWNER)

    def test_foreign_suite_label_cannot_hide_reserved_cpu(self):
        node = {"status": {"allocatable": {"cpu": "32", "memory": "125Gi"}}}
        foreign = pod(cpu="24", memory="4Gi", suite=True, owner="someone-else")
        with self.assertRaises(cluster.Stop):
            cluster.capacity(node, [foreign], {"usage": {"memory": "8Gi"}}, owner=OWNER)

    def test_terminal_pods_do_not_consume_scheduler_reservations(self):
        node = {"status": {"allocatable": {"cpu": "32", "memory": "125Gi"}}}
        finished = pod(cpu="32", memory="100Gi")
        finished["status"]["phase"] = "Succeeded"
        result = cluster.capacity(node, [finished], {"usage": {"memory": "8Gi"}})
        self.assertEqual(result["existing_requested_cpu"], 0)
        self.assertEqual(result["new_requested_cpu"], 8)

    def test_resume_removes_only_observed_owned_usage_before_reprojecting_limits(self):
        node = {"status": {"allocatable": {"cpu": "32", "memory": "125Gi"}}}
        owned = pod(cpu="4", memory="24Gi", name="owned-coder", owner=OWNER, suite=True)
        usage = {"items": [{"metadata": {"name": "owned-coder", "namespace": cluster.NS},
                            "containers": [{"name": "llama-server", "usage": {"memory": "20Gi"}}]}]}
        result = cluster.capacity(node, [owned], {"usage": {"memory": "75Gi"}},
                                  owner=OWNER, pod_metrics=usage)
        self.assertEqual(result["existing_requested_cpu"], 0)
        with self.assertRaises(cluster.Stop):
            cluster.capacity(node, [owned], {"usage": {"memory": "75Gi"}},
                             owner=OWNER, pod_metrics={"items": []})

    def test_unrelated_pod_metrics_do_not_create_artificial_memory_headroom(self):
        node = {"status": {"allocatable": {"cpu": "32", "memory": "125Gi"}}}
        owned = pod(cpu="4", memory="24Gi", name="owned-coder", owner=OWNER, suite=True)
        unrelated_usage = {"items": [{"metadata": {"name": "different-pod", "namespace": cluster.NS},
                                     "containers": [{"name": "worker", "usage": {"memory": "30Gi"}}]}]}
        with self.assertRaises(cluster.Stop):
            cluster.capacity(node, [owned], {"usage": {"memory": "75Gi"}},
                             owner=OWNER, pod_metrics=unrelated_usage)


class FakeKube:
    """Stateful server-default/controller fixture for install and rollback."""
    def __init__(self, plan, fail_secret=False):
        self.plan = plan
        self.objects = {}
        self.created = []
        self.deleted = []
        self.waited = []
        self.fail_wait = False
        self.fail_secret = fail_secret

    def get(self, kind, name, namespace=None, optional=False):
        if kind.lower() == "namespace" and name == "kube-system":
            return {"metadata": {"uid": self.plan["cluster_uid"]}}
        value = self.objects.get((kind.lower(), name))
        if value is None and not optional:
            raise AssertionError("unexpected required get: " + kind + "/" + name)
        return copy.deepcopy(value)

    def run(self, args, body=None, **kwargs):
        if "wait" in args:
            return "deleted\n"
        if args[0] != "create":
            raise AssertionError("unexpected kubectl operation: " + repr(args))
        value = json.loads(body)
        if "--dry-run=server" in args:
            return json.dumps(value)
        if value["kind"] == "Secret" and self.fail_secret:
            self.fail_secret = False
            raise cluster.Stop("injected failure before Secret create")
        value["metadata"]["uid"] = "uid-" + value["metadata"]["name"]
        value["metadata"]["resourceVersion"] = "1"
        self.objects[(value["kind"].lower(), value["metadata"]["name"])] = copy.deepcopy(value)
        self.created.append((value["kind"], value["metadata"]["name"]))
        return json.dumps(value)

    def rollout(self, args, **kwargs):
        target = next((a.split("/", 1)[1] for a in args if a.startswith("deployment/")), None)
        if "wait" in args:
            if self.fail_wait:
                return subprocess.CompletedProcess(args, 1)
            self.waited.append(target)
            return subprocess.CompletedProcess(args, 0)
        if target:
            self.objects[("deployment", target)]["metadata"]["annotations"]["deployment.kubernetes.io/revision"] = "1"
        return subprocess.CompletedProcess(args, 0)

    def delete(self, obj):
        name = obj["metadata"]["name"]
        self.deleted.append((obj["kind"], name))
        self.objects.pop((obj["kind"].lower(), name))


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.plan = fixture_plan()
        self.args = SimpleNamespace(plan=root / "plan.json", state=root / "state.json", endpoints=root / "endpoints.json")
        self.args.plan.write_text(json.dumps(self.plan))

    def kube_context(self, kube):
        import contextlib
        stack = contextlib.ExitStack()
        stack.enter_context(patch.object(cluster, "check_binding", return_value=None))
        stack.enter_context(patch.object(cluster, "discover", side_effect=lambda *a, **kw: copy.deepcopy(self.plan)))
        stack.enter_context(patch.object(cluster, "get", side_effect=kube.get))
        stack.enter_context(patch.object(cluster, "run", side_effect=kube.run))
        stack.enter_context(patch.object(cluster.subprocess, "run", side_effect=kube.rollout))
        stack.enter_context(patch.object(cluster, "delete_with_preconditions", side_effect=kube.delete))
        stack.enter_context(patch("sys.stdout", new=io.StringIO()))
        return stack

    def test_controller_revision_is_not_independent_config_drift(self):
        obj = cluster.resource_objects(self.plan, OWNER, "fixture-key")[-1]
        original = cluster.actual_identity(obj)
        obj["metadata"]["annotations"]["deployment.kubernetes.io/revision"] = "1"
        obj["metadata"]["resourceVersion"] = "98"
        obj["status"] = {"readyReplicas": 1}
        self.assertEqual(cluster.actual_identity(obj), original)
        obj["spec"]["replicas"] = 2
        self.assertNotEqual(cluster.actual_identity(obj), original)

    def test_install_can_resume_after_success_without_recreating_objects_or_key(self):
        kube = FakeKube(self.plan)
        with self.kube_context(kube):
            cluster.install(self.args)
            first = copy.deepcopy(kube.objects)
            created_count = len(kube.created)
            cluster.install(self.args)
        self.assertEqual(len(kube.created), created_count)
        self.assertEqual(kube.objects, first)
        endpoint = json.loads(self.args.endpoints.read_text())
        self.assertEqual(endpoint["status"], "services_ready_inference_not_yet_accepted")
        self.assertEqual(len(endpoint["models"]), 4)

    def test_failed_secret_creation_can_resume_twice_without_stale_intent(self):
        kube = FakeKube(self.plan, fail_secret=True)
        with self.kube_context(kube):
            with self.assertRaises(cluster.Stop):
                cluster.install(self.args)
            cluster.install(self.args)
            cluster.install(self.args)
        state = json.loads(self.args.state.read_text())
        self.assertTrue(all(entry.get("uid") for entry in state["resources"]))
        self.assertEqual(len([x for x in kube.created if x[0] == "Secret"]), 1)

    def test_foreign_collision_stops_before_any_resource_creation(self):
        kube = FakeKube(self.plan)
        kube.objects[("service", "qwen3-vision")] = {
            "kind": "Service", "metadata": {"name": "qwen3-vision", "uid": "foreign-uid", "annotations": {}},
            "spec": {},
        }
        with self.kube_context(kube), self.assertRaises(cluster.Stop):
            cluster.install(self.args)
        self.assertEqual(kube.created, [])

    def test_modified_deployment_preserves_shared_guards_during_rollback(self):
        kube = FakeKube(self.plan)
        with self.kube_context(kube):
            cluster.install(self.args)
            kube.objects[("deployment", "qwen3-vision-cpu")]["spec"]["replicas"] = 2
            try:
                cluster.rollback(self.args)
            except cluster.Stop:
                pass
        self.assertEqual(kube.deleted, [])
        for key in (("secret", cluster.SECRET), ("networkpolicy", cluster.POLICY), ("serviceaccount", cluster.SA)):
            self.assertIn(key, kube.objects)

    def test_clean_rollback_removes_only_owned_resources(self):
        kube = FakeKube(self.plan)
        with self.kube_context(kube):
            cluster.install(self.args)
            kube.objects[("deployment", cluster.BASE)] = {"metadata": {"uid": "baseline-unchanged"}}
            cluster.rollback(self.args)
        self.assertIn(("deployment", cluster.BASE), kube.objects)
        self.assertEqual(len(kube.deleted), 11)
        deployment_indices = [i for i, entry in enumerate(kube.deleted) if entry[0] == "Deployment"]
        guard_indices = [i for i, entry in enumerate(kube.deleted)
                         if entry[0] in {"Secret", "ServiceAccount", "NetworkPolicy"}]
        self.assertLess(max(deployment_indices), min(guard_indices))
        self.assertEqual(set(kube.waited), {"qwen3-" + key + "-cpu" for key in cluster.ORDER})
        self.assertTrue(json.loads(self.args.state.read_text())["rolled_back"])

    def test_termination_timeout_keeps_network_and_authentication_guards(self):
        kube = FakeKube(self.plan)
        with self.kube_context(kube):
            cluster.install(self.args)
            kube.fail_wait = True
            with self.assertRaises(cluster.Stop):
                cluster.rollback(self.args)
        self.assertEqual(len(kube.deleted), 1)
        self.assertEqual(kube.deleted[0][0], "Deployment")
        for key in (("secret", cluster.SECRET), ("networkpolicy", cluster.POLICY), ("serviceaccount", cluster.SA)):
            self.assertIn(key, kube.objects)

    def test_local_state_is_private_and_kubectl_failure_does_not_echo_secret(self):
        cluster.private_write(self.args.state, {"owner": OWNER})
        self.assertEqual(stat.S_IMODE(self.args.state.stat().st_mode), 0o600)
        marker = "fictional-secret-never-log"
        failed = subprocess.CompletedProcess(["kubectl"], 1, stdout="", stderr=marker)
        with patch.object(cluster.subprocess, "run", return_value=failed), self.assertRaises(cluster.Stop) as caught:
            cluster.run(["create", "-f", "-"], body=marker, quiet_error=True)
        self.assertNotIn(marker, str(caught.exception))

    def test_guarded_delete_sends_uid_and_resource_version_preconditions(self):
        value = cluster.resource_objects(self.plan, OWNER, "fixture-key")[-1]
        value["metadata"].update({"uid": "specific-object-uid", "resourceVersion": "19"})
        process = Mock()
        process.stdout = io.StringIO("Starting to serve on 127.0.0.1:43210\n")
        process.wait.return_value = 0
        selector = Mock()
        selector.select.return_value = [(object(), object())]
        response = Mock()
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        response.read.return_value = b"{}"
        opener = Mock()
        opener.open.return_value = response
        with patch.object(cluster.subprocess, "Popen", return_value=process), \
             patch("selectors.DefaultSelector", return_value=selector), \
             patch("urllib.request.build_opener", return_value=opener):
            cluster.delete_with_preconditions(value)
        request = opener.open.call_args.args[0]
        self.assertEqual(request.method, "DELETE")
        self.assertIn("127.0.0.1:43210/apis/apps/v1/namespaces/" + cluster.NS + "/deployments/", request.full_url)
        options = json.loads(request.data)
        self.assertEqual(options["preconditions"], {"uid": "specific-object-uid", "resourceVersion": "19"})
        self.assertEqual(options["propagationPolicy"], "Foreground")
        process.terminate.assert_called_once()


if __name__ == "__main__":
    unittest.main()
