#!/usr/bin/env python3
"""Add four CPU inference services without modifying an existing KALIL service.

Python 3.9+ and kubectl are the only local requirements. Run on the administration
host. The downloader runs separately on the node that owns the model filesystem.
"""
import argparse
import base64
import copy
import datetime
import decimal
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import secrets
import shlex
import subprocess
import sys
import uuid

ROOT = Path(__file__).resolve().parent
NS = "kalisec-ai"
CORE_NS = "kalisec-core"
BASE = "qwen3-inference"
CORE = "aegis-core"
SECRET = "kalisec-models-cpu-auth"
SA = "kalisec-models-cpu"
POLICY = "kalisec-models-cpu-network"
LABEL = "kalisec.io/cpu-model-suite"
OWNER = "kalisec.io/cpu-model-owner"
SUITE = "v1"
STORE = "kalisec-cpu-v1"
ORDER = ("embedding", "reranker", "coder", "vision")
PROFILE = {
    "embedding": {"cpu": 1, "request_gi": 2, "limit_gi": 4, "context": 2048},
    "reranker": {"cpu": 1, "request_gi": 2, "limit_gi": 4, "context": 2048},
    "coder": {"cpu": 4, "request_gi": 24, "limit_gi": 32, "context": 4096},
    "vision": {"cpu": 2, "request_gi": 10, "limit_gi": 16, "context": 4096},
}
GIB = 1024 ** 3


class Stop(RuntimeError):
    pass


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def private_write(path, value):
    path = Path(path)
    if path.is_symlink():
        raise Stop("Refusing a symlink for a local plan/state file")
    temp = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    fd = os.open(str(temp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w") as stream:
            json.dump(value, stream, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(str(temp), str(path))
    finally:
        if temp.exists():
            temp.unlink()


def run(arguments, body=None, timeout=60, quiet_error=False):
    try:
        result = subprocess.run(["kubectl", "--request-timeout=45s"] + list(arguments),
                                input=body, text=True, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, timeout=timeout, check=False)
    except FileNotFoundError:
        raise Stop("kubectl is required on this administration host")
    except subprocess.TimeoutExpired:
        raise Stop("kubectl exceeded its bounded command timeout")
    if result.returncode:
        # API rejection text can echo submitted Secret contents. Do not echo it.
        detail = " (server error suppressed to protect submitted data)" if quiet_error else ""
        raise Stop("kubectl operation failed: " + " ".join(arguments[:4]) + detail)
    return result.stdout


def get(kind, name, namespace=None, optional=False):
    args = (["-n", namespace] if namespace else []) + ["get", kind, name, "-o", "json"]
    if optional:
        args.append("--ignore-not-found=true")
    raw = run(args)
    return json.loads(raw) if raw.strip() else None


def items(kind, namespace=None, extra=()):
    args = (["-n", namespace] if namespace else []) + ["get", kind, "-o", "json"] + list(extra)
    return json.loads(run(args)).get("items", [])


def quantity(value):
    """Kubernetes decimal/binary quantities, including metrics n/u/m values."""
    match = re.fullmatch(r"([+-]?(?:\d+(?:\.\d*)?|\.\d+))([eE][+-]?\d+|[numkKMGTEP]|[KMGTPE]i)?", str(value))
    if not match:
        raise Stop("Unsupported resource quantity: " + str(value))
    number = decimal.Decimal(match.group(1))
    suffix = match.group(2) or ""
    if suffix.startswith(("e", "E")) and len(suffix) > 1:
        multiplier = decimal.Decimal(10) ** int(suffix[1:])
    elif suffix.endswith("i"):
        multiplier = decimal.Decimal(1024) ** ("KMGTPE".index(suffix[0]) + 1)
    else:
        exponent = {"": 0, "n": -9, "u": -6, "m": -3, "k": 3, "K": 3,
                    "M": 6, "G": 9, "T": 12, "P": 15, "E": 18}[suffix]
        multiplier = decimal.Decimal(10) ** exponent
    return number * multiplier


def resource_requests(pod):
    """Effective scheduler request, including restartable init containers."""
    spec = pod.get("spec", {})
    result = {}
    for resource in ("cpu", "memory"):
        def req(container):
            return quantity(container.get("resources", {}).get("requests", {}).get(resource, "0"))
        regular = sum((req(c) for c in spec.get("containers", [])), decimal.Decimal(0))
        running_sidecars = decimal.Decimal(0)
        init_peak = decimal.Decimal(0)
        for container in spec.get("initContainers", []):
            if container.get("restartPolicy") == "Always":
                running_sidecars += req(container)
                init_peak = max(init_peak, running_sidecars)
            else:
                init_peak = max(init_peak, running_sidecars + req(container))
        total = max(regular + running_sidecars, init_peak)
        pod_request = spec.get("resources", {}).get("requests", {}).get(resource)
        if pod_request is not None:
            total = max(total, quantity(pod_request))
        total += quantity(spec.get("overhead", {}).get(resource, "0"))
        result[resource] = total
    return result


def matches(selector, labels):
    if any(labels.get(key) != value for key, value in selector.get("matchLabels", {}).items()):
        return False
    for expression in selector.get("matchExpressions", []):
        key, operator = expression["key"], expression["operator"]
        values = expression.get("values", [])
        if operator == "In" and labels.get(key) not in values:
            return False
        if operator == "NotIn" and key in labels and labels[key] in values:
            return False
        if operator == "Exists" and key not in labels:
            return False
        if operator == "DoesNotExist" and key in labels:
            return False
        if operator not in {"In", "NotIn", "Exists", "DoesNotExist"}:
            raise Stop("Unsupported label-selector operator")
    return True


def path_safe(path, absolute=False):
    parsed = PurePosixPath(path)
    if parsed.is_absolute() != absolute or ".." in parsed.parts or "\x00" in path:
        raise Stop("Unsupported model storage path")
    return str(parsed)


def validate_model_root(path):
    normalized = path_safe(path, absolute=True)
    protected = PurePosixPath("/var/lib/kali-sec/postgres")
    candidate = PurePosixPath(normalized)
    if normalized in {"/", "/var", "/var/lib", "/var/lib/kali-sec"} or candidate == protected or protected in candidate.parents:
        raise Stop("The existing model volume is too broad or points at PostgreSQL storage")
    return normalized


def validate_taints(node, tolerations):
    for taint in node.get("spec", {}).get("taints", []):
        if taint.get("effect") not in {"NoSchedule", "NoExecute"}:
            continue
        accepted = False
        for tolerance in tolerations:
            if tolerance.get("effect") and tolerance["effect"] != taint["effect"]:
                continue
            if tolerance.get("key") and tolerance["key"] != taint["key"]:
                continue
            operator = tolerance.get("operator", "Equal")
            if operator == "Exists" or (operator == "Equal" and tolerance.get("key") == taint["key"]
                                        and tolerance.get("value", "") == taint.get("value", "")):
                # A finite NoExecute tolerance does not establish stable placement.
                if taint["effect"] == "NoExecute" and "tolerationSeconds" in tolerance:
                    continue
                accepted = True
                break
        if not accepted:
            raise Stop("The model node has an untolerated scheduling taint: " + taint["key"])


def locate_storage(deployment):
    spec = deployment["spec"]["template"]["spec"]
    candidates = []
    for container in spec.get("containers", []):
        for mount in container.get("volumeMounts", []):
            if mount.get("mountPath") == "/models":
                candidates.append((container, mount))
    if len(candidates) != 1:
        raise Stop("Expected one existing /models mount; inspect the deployment before adapting storage")
    container, mount = candidates[0]
    if mount.get("subPathExpr"):
        raise Stop("Dynamic model subPathExpr is not supported by this additive package")
    subpath = path_safe(mount.get("subPath", ""))
    if subpath == ".":
        subpath = ""
    volume = next(v for v in spec["volumes"] if v["name"] == mount["name"])
    if "hostPath" in volume:
        host = validate_model_root(volume["hostPath"]["path"])
        source = {"hostPath": {"path": host, "type": "Directory"}}
        worker_path = str(PurePosixPath(host) / subpath / STORE)
    elif "persistentVolumeClaim" in volume:
        source = {"persistentVolumeClaim": copy.deepcopy(volume["persistentVolumeClaim"])}
        source["persistentVolumeClaim"]["readOnly"] = True
        worker_path = None
    else:
        raise Stop("Only an existing hostPath or PVC model volume is supported")
    return {"volume_source": source, "original_subpath": subpath,
            "bundle_subpath": str(PurePosixPath(subpath) / STORE),
            "worker_download_directory": worker_path}, container


def effective_types(policy):
    spec = policy.get("spec", {})
    return spec.get("policyTypes", ["Ingress"] + (["Egress"] if "egress" in spec else []))


def validate_model_policies(policies, owner=None):
    for model in ORDER:
        labels = {LABEL: SUITE, "kalisec.io/model": model}
        for policy in policies:
            if owner and policy["metadata"]["name"] == POLICY and policy["metadata"].get("annotations", {}).get(OWNER) == owner:
                continue
            if matches(policy.get("spec", {}).get("podSelector", {}), labels):
                if "Egress" in effective_types(policy) and policy.get("spec", {}).get("egress"):
                    raise Stop("An existing egress-allow NetworkPolicy also selects the new model pods: "
                               + policy["metadata"]["name"]
                               + ". Review its scope; this installer will not weaken or rewrite it.")
                if "Ingress" in effective_types(policy) and policy.get("spec", {}).get("ingress"):
                    raise Stop("An existing ingress-allow NetworkPolicy also selects the new model pods: "
                               + policy["metadata"]["name"]
                               + ". Review its scope before relying on Core-only access.")


def capacity(node, pods, metrics, owner=None, pod_metrics=None):
    alloc = {name: quantity(node["status"]["allocatable"][name]) for name in ("cpu", "memory")}
    used = {"cpu": decimal.Decimal(0), "memory": decimal.Decimal(0)}
    unbounded = 0
    owned_names = set()
    for pod in pods:
        if pod.get("status", {}).get("phase") in {"Succeeded", "Failed"}:
            continue
        if owner and pod.get("metadata", {}).get("labels", {}).get(LABEL) == SUITE and pod.get("metadata", {}).get("annotations", {}).get(OWNER) == owner:
            owned_names.add(pod["metadata"]["name"])
            continue
        request = resource_requests(pod)
        for resource in used:
            used[resource] += request[resource]
        unbounded += sum(1 for c in pod.get("spec", {}).get("containers", [])
                         if not c.get("resources", {}).get("limits", {}).get("memory"))
    required = {"cpu": sum(v["cpu"] for v in PROFILE.values()),
                "memory": sum(v["request_gi"] for v in PROFILE.values()) * GIB}
    reserve = {"cpu": 2, "memory": 8 * GIB}
    for resource in used:
        if alloc[resource] - used[resource] < required[resource] + reserve[resource]:
            raise Stop("Insufficient unreserved " + resource + " on the model node for the CPU profile and reserve")
    if metrics:
        live_memory = quantity(metrics["usage"]["memory"])
        owned_memory = sum((sum((quantity(c["usage"]["memory"]) for c in p.get("containers", [])), decimal.Decimal(0))
                            for p in (pod_metrics or {}).get("items", []) if p["metadata"]["name"] in owned_names), decimal.Decimal(0))
        existing_memory = max(decimal.Decimal(0), live_memory - owned_memory)
        limits = sum(v["limit_gi"] for v in PROFILE.values()) * GIB
        if alloc["memory"] - existing_memory < limits + reserve["memory"]:
            raise Stop("Current memory use leaves too little headroom for all four model limits plus reserve")
    return {"allocatable_cpu": float(alloc["cpu"]), "allocatable_gib": round(float(alloc["memory"]) / GIB, 2),
            "existing_requested_cpu": float(used["cpu"]), "existing_requested_gib": round(float(used["memory"]) / GIB, 2),
            "new_requested_cpu": required["cpu"], "new_requested_gib": required["memory"] // GIB,
            "new_memory_limits_gib": sum(v["limit_gi"] for v in PROFILE.values()),
            "existing_containers_without_memory_limit": unbounded,
            "metrics_available": bool(metrics),
            "observed_memory_gib": round(float(quantity(metrics["usage"]["memory"])) / GIB, 2) if metrics else None}


def discover(owner=None):
    cluster = get("namespace", "kube-system")["metadata"]["uid"]
    namespace = get("namespace", NS)
    base = get("deployment", BASE, NS)
    core = get("deployment", CORE, CORE_NS)
    baseline_selector = base["spec"]["selector"]
    pods = [p for p in items("pods", NS) if matches(baseline_selector, p["metadata"].get("labels", {}))
            and not p["metadata"].get("deletionTimestamp")]
    ready = [p for p in pods if any(c.get("type") == "Ready" and c.get("status") == "True"
                                   for c in p.get("status", {}).get("conditions", []))]
    if base["spec"].get("replicas", 1) != 1 or len(ready) != 1 or len(pods) != 1:
        raise Stop("The existing Qwen deployment must have one stable Ready replica before adding models")
    node_name = ready[0]["spec"]["nodeName"]
    node = get("node", node_name)
    if node.get("spec", {}).get("unschedulable"):
        raise Stop("The existing AI node is cordoned")
    if node["metadata"].get("labels", {}).get("kubernetes.io/arch") != "amd64":
        raise Stop("This package was pinned for linux/amd64")
    if not any(c.get("type") == "Ready" and c.get("status") == "True" for c in node["status"].get("conditions", [])):
        raise Stop("The AI node is not Ready")
    if any(c.get("type") in {"MemoryPressure", "DiskPressure", "PIDPressure"} and c.get("status") == "True"
           for c in node["status"].get("conditions", [])):
        raise Stop("The AI node reports resource pressure")
    storage, container = locate_storage(base)
    validate_taints(node, base["spec"]["template"]["spec"].get("tolerations", []))
    enforce = namespace["metadata"].get("labels", {}).get("pod-security.kubernetes.io/enforce", "")
    if "hostPath" in storage["volume_source"] and enforce in {"baseline", "restricted"}:
        raise Stop("Namespace Pod Security forbids hostPath. Use a compliant existing model PVC; do not remove the policy")
    if "persistentVolumeClaim" in storage["volume_source"]:
        claim_name = storage["volume_source"]["persistentVolumeClaim"]["claimName"]
        claim = get("pvc", claim_name, NS)
        if claim.get("status", {}).get("phase") != "Bound":
            raise Stop("The existing model PVC is not Bound")
        if "ReadWriteOncePod" in claim.get("spec", {}).get("accessModes", []):
            raise Stop("A ReadWriteOncePod claim cannot be shared by the four additional model pods")
        pv = get("pv", claim["spec"]["volumeName"])
        storage["pvc_uid"] = claim["metadata"]["uid"]
        storage["pv_uid"] = pv["metadata"]["uid"]
        local = pv["spec"].get("local", {}).get("path") or pv["spec"].get("hostPath", {}).get("path")
        if not local:
            raise Stop("PVC uses storage without a node-local download path. Prepare a storage-specific transfer workflow first")
        validate_model_root(local)
        storage["worker_download_directory"] = str(PurePosixPath(local) / storage["bundle_subpath"])
    policies = items("networkpolicies", NS)
    validate_model_policies(policies, owner)
    core_policies = items("networkpolicies", CORE_NS)
    core_labels = core["spec"]["template"]["metadata"].get("labels", {})
    egress = [p["metadata"]["name"] for p in core_policies
              if matches(p["spec"].get("podSelector", {}), core_labels) and "Egress" in effective_types(p)]
    try:
        metrics = json.loads(run(["get", "--raw", "/apis/metrics.k8s.io/v1beta1/nodes/" + node_name]))
    except (Stop, json.JSONDecodeError):
        metrics = None
    pod_metrics = None
    if owner:
        try:
            pod_metrics = json.loads(run(["get", "--raw", "/apis/metrics.k8s.io/v1beta1/namespaces/" + NS + "/pods"]))
        except (Stop, json.JSONDecodeError):
            pass
    node_pods = items("pods", extra=("-A", "--field-selector", "spec.nodeName=" + node_name))
    resources = capacity(node, node_pods, metrics, owner, pod_metrics)
    return {"schema_version": "kalisec.cpu-plan.v1", "created_at": now(), "cluster_uid": cluster,
            "baseline": {"uid": base["metadata"]["uid"], "spec_sha256": digest(base["spec"]),
                         "image": container["image"], "resources": container.get("resources", {}),
                         "pod_uid": ready[0]["metadata"]["uid"]},
            "core": {"uid": core["metadata"]["uid"], "spec_sha256": digest(core["spec"]),
                     "selector": core["spec"]["selector"], "egress_policy_names": egress},
            "node": {"name": node_name, "uid": node["metadata"]["uid"],
                     "hostname_label": node["metadata"]["labels"]["kubernetes.io/hostname"]},
            "storage": storage, "capacity": resources,
            "tolerations": base["spec"]["template"]["spec"].get("tolerations", []),
            "network_policy_sha256": digest([{"name": p["metadata"]["name"], "spec": p["spec"]}
                                             for p in policies]),
            "profile": PROFILE, "manifest_sha256": digest(load_manifest())}


def load_manifest():
    manifest = json.loads((ROOT / "artifacts" / "models.json").read_text())
    if {m["id"] for m in manifest["models"]} != set(ORDER):
        raise Stop("The package must contain exactly the four additional models")
    if "@sha256:" not in manifest["runtime"]["image"]:
        raise Stop("Runtime image is not pinned by digest")
    return manifest


def resource_objects(plan, owner, api_key):
    manifest = load_manifest()
    image = manifest["runtime"]["image"]
    def metadata(name, labels=None):
        return {"name": name, "namespace": NS,
                "labels": dict({LABEL: SUITE}, **(labels or {})), "annotations": {OWNER: owner}}
    account = {"apiVersion": "v1", "kind": "ServiceAccount", "metadata": metadata(SA),
               "automountServiceAccountToken": False}
    secret = {"apiVersion": "v1", "kind": "Secret", "metadata": metadata(SECRET),
              "type": "Opaque", "immutable": True,
              "data": {"api-key": base64.b64encode(api_key.encode()).decode()}}
    policy = {"apiVersion": "networking.k8s.io/v1", "kind": "NetworkPolicy", "metadata": metadata(POLICY),
              "spec": {"podSelector": {"matchLabels": {LABEL: SUITE}}, "policyTypes": ["Ingress", "Egress"],
                       "ingress": [{"from": [{"namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": CORE_NS}},
                                               "podSelector": copy.deepcopy(plan["core"]["selector"])}],
                                    "ports": [{"protocol": "TCP", "port": 8080}]}], "egress": []}}
    objects = [account, secret, policy]
    for model_id in ORDER:
        model = next(m for m in manifest["models"] if m["id"] == model_id)
        profile = PROFILE[model_id]
        label = {LABEL: SUITE, "kalisec.io/model": model_id}
        model_file = next(f for f in model["files"] if f["role"] == "model")
        args = ["--model", "/models/" + model_file["destination"], "--alias", model["alias"],
                "--host", "0.0.0.0", "--port", "8080", "--n-gpu-layers", "0",
                "--threads", str(profile["cpu"]), "--threads-batch", str(profile["cpu"]),
                "--parallel", "1", "--ctx-size", str(profile["context"]),
                "--batch-size", "256", "--ubatch-size", "128", "--offline", "--no-webui",
                "--api-key-file", "/run/model-auth/api-key"]
        args += model["runtime"].get("extra_args", [])
        if model_id in {"coder", "vision"}:
            args += ["--n-predict", "384"]
        mount = {"name": "models", "mountPath": "/models", "readOnly": True,
                 "subPath": plan["storage"]["bundle_subpath"]}
        security = {"allowPrivilegeEscalation": False, "readOnlyRootFilesystem": True,
                    "capabilities": {"drop": ["ALL"]}}
        check_script = "set -eu\n" + "\n".join("test -r " + shlex.quote("/models/" + f["destination"])
                                               + " && test -s " + shlex.quote("/models/" + f["destination"])
                                               for f in model["files"])
        pod = {"serviceAccountName": SA, "automountServiceAccountToken": False,
               "nodeSelector": {"kubernetes.io/hostname": plan["node"]["hostname_label"], "kubernetes.io/arch": "amd64"},
               "tolerations": copy.deepcopy(plan["tolerations"]), "terminationGracePeriodSeconds": 90,
               "securityContext": {"runAsNonRoot": True, "runAsUser": 65532, "runAsGroup": 65532,
                                   "seccompProfile": {"type": "RuntimeDefault"}},
               "initContainers": [{"name": "check-model-files", "image": image, "imagePullPolicy": "IfNotPresent",
                                   "command": ["/bin/sh", "-c"], "args": [check_script],
                                   "securityContext": security, "volumeMounts": [mount],
                                   "resources": {"requests": {"cpu": "100m", "memory": "64Mi"},
                                                 "limits": {"cpu": "1", "memory": "256Mi"}}}],
               "containers": [{"name": "llama-server", "image": image, "imagePullPolicy": "IfNotPresent",
                               "command": ["/app/llama-server"], "args": args,
                               "securityContext": security,
                               "ports": [{"name": "http", "containerPort": 8080}],
                               "resources": {"requests": {"cpu": str(profile["cpu"]), "memory": str(profile["request_gi"]) + "Gi"},
                                             "limits": {"cpu": str(profile["cpu"]), "memory": str(profile["limit_gi"]) + "Gi"}},
                               "startupProbe": {"httpGet": {"path": "/health", "port": "http"},
                                                "periodSeconds": 10, "timeoutSeconds": 5, "failureThreshold": 180},
                               "readinessProbe": {"httpGet": {"path": "/health", "port": "http"},
                                                  "periodSeconds": 10, "timeoutSeconds": 5},
                               "volumeMounts": [mount, {"name": "auth", "mountPath": "/run/model-auth", "readOnly": True},
                                                {"name": "tmp", "mountPath": "/tmp"}]}],
               "volumes": [dict({"name": "models"}, **copy.deepcopy(plan["storage"]["volume_source"])),
                           {"name": "auth", "secret": {"secretName": SECRET, "defaultMode": 292}},
                           {"name": "tmp", "emptyDir": {"sizeLimit": "256Mi"}}]}
        deployment = {"apiVersion": "apps/v1", "kind": "Deployment", "metadata": metadata("qwen3-" + model_id + "-cpu"),
                      "spec": {"replicas": 1, "strategy": {"type": "Recreate"}, "revisionHistoryLimit": 2,
                               "progressDeadlineSeconds": 2400, "selector": {"matchLabels": label},
                               "template": {"metadata": {"labels": label, "annotations": {OWNER: owner}}, "spec": pod}}}
        service = {"apiVersion": "v1", "kind": "Service", "metadata": metadata("qwen3-" + model_id),
                   "spec": {"type": "ClusterIP", "selector": label,
                            "ports": [{"name": "http", "port": 8080, "targetPort": "http", "protocol": "TCP"}]}}
        objects.extend([service, deployment])
    return objects


def actual_identity(obj):
    # Ignore controller/status/version churn, but retain operational configuration.
    annotations = copy.deepcopy(obj["metadata"].get("annotations", {}))
    if obj["kind"] == "Deployment":
        annotations.pop("deployment.kubernetes.io/revision", None)
    value = {"kind": obj["kind"], "metadata": {"labels": obj["metadata"].get("labels", {}),
                                               "annotations": annotations}}
    for key in ("spec", "type", "immutable", "data", "automountServiceAccountToken", "secrets", "imagePullSecrets"):
        if key in obj:
            value[key] = obj[key]
    return digest(value)


def check_binding(plan):
    if get("namespace", "kube-system")["metadata"]["uid"] != plan["cluster_uid"]:
        raise Stop("The selected Kubernetes cluster differs from the saved plan")
    for kind, name, namespace, record in [("deployment", BASE, NS, plan["baseline"]),
                                         ("deployment", CORE, CORE_NS, plan["core"])]:
        obj = get(kind, name, namespace)
        if obj["metadata"]["uid"] != record["uid"] or digest(obj["spec"]) != record["spec_sha256"]:
            raise Stop("An existing deployment changed after preflight; generate and review a fresh plan")
    if digest(load_manifest()) != plan["manifest_sha256"] or plan["profile"] != PROFILE:
        raise Stop("Package/model profile changed after preflight")


def preflight(args):
    plan = discover()
    for obj in resource_objects(plan, "preflight", "not-a-real-secret"):
        if get(obj["kind"], obj["metadata"]["name"], NS, optional=True):
            raise Stop("An intended new resource already exists: " + obj["kind"] + "/" + obj["metadata"]["name"]
                       + ". Use the existing install state for resume/rollback; this package does not overwrite it.")
    private_write(args.plan, plan)
    print("Read-only preflight completed. Plan: " + str(Path(args.plan).resolve()))
    print("Model node: " + plan["node"]["name"])
    print(json.dumps(plan["capacity"], indent=2))
    print("Download destination on that worker: " + plan["storage"]["worker_download_directory"])
    if not plan["capacity"]["metrics_available"]:
        print("Live node metrics were unavailable. Installer will require them before starting all four services.")
    if plan["core"]["egress_policy_names"]:
        print("Core already has egress policies; acceptance must verify that they permit the new Services. No policies are rewritten.")
    print("This reserves no resources and downloads no files. Inspect the actual model filesystem with findmnt/df before downloading.")


def install(args):
    plan = json.loads(Path(args.plan).read_text())
    if plan.get("schema_version") != "kalisec.cpu-plan.v1":
        raise Stop("Unsupported plan format")
    check_binding(plan)
    state_path = Path(args.state)
    if state_path.exists():
        state = json.loads(state_path.read_text())
        if state.get("plan_sha256") != digest(plan) or state.get("cluster_uid") != plan["cluster_uid"]:
            raise Stop("State belongs to another plan/cluster")
        if state.get("rolled_back"):
            raise Stop("This state has already been rolled back; use a new plan and new state file")
        secret = get("Secret", SECRET, NS, optional=True)
        if secret and secret["metadata"].get("annotations", {}).get(OWNER) == state["owner"]:
            api_key = base64.b64decode(secret["data"]["api-key"]).decode()
        elif any(r["kind"] == "Secret" and r.get("uid") for r in state["resources"]):
            raise Stop("The recorded model Secret is missing or changed; do not silently replace credentials")
        else:
            api_key = secrets.token_urlsafe(48)
    else:
        state = {"schema_version": "kalisec.cpu-install.v1", "cluster_uid": plan["cluster_uid"],
                 "plan_sha256": digest(plan), "owner": uuid.uuid4().hex, "created_at": now(), "resources": []}
        private_write(state_path, state)
        api_key = secrets.token_urlsafe(48)
    fresh = discover(state["owner"])
    if fresh["node"]["uid"] != plan["node"]["uid"] or fresh["storage"] != plan["storage"]:
        raise Stop("Model node or storage changed after preflight")
    if not fresh["capacity"]["metrics_available"]:
        raise Stop("Live node memory metrics are required for this four-model profile. Restore metrics and repeat preflight")
    objects = resource_objects(plan, state["owner"], api_key)
    # Reject all foreign-name collisions and validate all manifests before creation.
    for obj in objects:
        name = obj["metadata"]["name"]
        current = get(obj["kind"], name, NS, optional=True)
        if current and current["metadata"].get("annotations", {}).get(OWNER) != state["owner"]:
            raise Stop("Refusing to replace existing resource " + obj["kind"] + "/" + name)
        entry = next((r for r in state["resources"] if r["kind"] == obj["kind"] and r["name"] == name), None)
        if current and entry and entry.get("uid"):
            if current["metadata"]["uid"] != entry["uid"] or actual_identity(current) != entry["identity_sha256"]:
                raise Stop("A previously created resource changed; no further resources will be created")
        if not current:
            run(["create", "--dry-run=server", "-f", "-", "-o", "json"], json.dumps(obj), quiet_error=True)
    for obj in objects:
        name, kind = obj["metadata"]["name"], obj["kind"]
        entry = next((r for r in state["resources"] if r["kind"] == kind and r["name"] == name), None)
        if entry is None:
            entry = {"kind": kind, "name": name, "intent_sha256": digest(obj), "uid": None}
            state["resources"].append(entry)
            private_write(state_path, state)
        current = get(kind, name, NS, optional=True)
        if current:
            if current["metadata"].get("annotations", {}).get(OWNER) != state["owner"]:
                raise Stop("Ownership changed during installation")
            if entry.get("uid") and (current["metadata"]["uid"] != entry["uid"] or actual_identity(current) != entry["identity_sha256"]):
                raise Stop("A previously created resource was independently changed; leaving it intact")
            if entry["intent_sha256"] != digest(obj):
                raise Stop("Requested configuration changed during a partial installation")
        else:
            if entry.get("uid"):
                raise Stop("A previously created resource disappeared; inspect before resuming")
            if kind == "Secret" and entry["intent_sha256"] != digest(obj):
                # No Secret with this identity was ever recorded or currently exists.
                # A new random key can safely replace an unfulfilled create intent.
                entry["intent_sha256"] = digest(obj)
                private_write(state_path, state)
            current = json.loads(run(["create", "-f", "-", "-o", "json"], json.dumps(obj), quiet_error=True))
        entry["uid"] = current["metadata"]["uid"]
        entry["identity_sha256"] = actual_identity(current)
        private_write(state_path, state)
        print("Present: " + kind + "/" + name, flush=True)
        if kind == "Deployment":
            # Report progress while kubectl waits; do not buffer a 30-minute rollout.
            result = subprocess.run(["kubectl", "-n", NS, "rollout", "status", "deployment/" + name,
                                     "--timeout=1800s"], check=False)
            if result.returncode:
                raise Stop("Model rollout did not become Ready. Existing KALIL deployments are untouched; inspect this new deployment and resume")
    check_binding(plan)
    state["services_ready_at"] = now()
    private_write(state_path, state)
    endpoints = {"schema_version": "kalisec.cpu-endpoints.v1", "status": "services_ready_inference_not_yet_accepted",
                 "api_key_secret": {"namespace": NS, "name": SECRET, "key": "api-key"},
                 "models": [{"id": m["id"], "model": m["alias"],
                             "base_url": "http://qwen3-" + m["id"] + "." + NS + ".svc.cluster.local:8080",
                             "endpoint": m["runtime"]["endpoint"], "revision": m["revision"]}
                            for m in load_manifest()["models"]]}
    private_write(args.endpoints, endpoints)
    print("Four additional services are Ready. Next: python3 verify_models.py")
    print("KALIL feature routing has not been changed. Keep the install state for precise rollback.")


def rollback(args):
    state = json.loads(Path(args.state).read_text())
    if state.get("schema_version") != "kalisec.cpu-install.v1":
        raise Stop("Unsupported install-state format")
    if get("namespace", "kube-system")["metadata"]["uid"] != state["cluster_uid"]:
        raise Stop("Selected cluster differs from installation state")
    retained = []
    for entry in state["resources"]:
        obj = get(entry["kind"], entry["name"], NS, optional=True)
        if obj is None:
            continue
        if not entry.get("uid") or obj["metadata"]["uid"] != entry["uid"] or obj["metadata"].get("annotations", {}).get(OWNER) != state["owner"]:
            retained.append(entry["kind"] + "/" + entry["name"] + " (identity unverified)")
            continue
        if actual_identity(obj) != entry.get("identity_sha256"):
            retained.append(entry["kind"] + "/" + entry["name"] + " (independently changed)")
    if retained:
        state["retained_resources"] = retained
        private_write(args.state, state)
        raise Stop("Rollback retained all resources because some identities changed or remain unverified: " + "; ".join(retained))
    for entry in reversed(state["resources"]):
        obj = get(entry["kind"], entry["name"], NS, optional=True)
        if obj is None:
            continue
        if obj["metadata"]["uid"] != entry["uid"] or actual_identity(obj) != entry["identity_sha256"]:
            raise Stop("Resource changed during rollback; remaining resources retained")
        # kubectl replace --raw is a PUT, not DELETE. Use delete with a resource
        # version check through a local API proxy rather than a name-only race.
        delete_with_preconditions(obj)
        if entry["kind"] == "Deployment":
            result = subprocess.run(["kubectl", "-n", NS, "wait", "--for=delete", "deployment/" + entry["name"],
                                     "--timeout=240s"], check=False)
            if result.returncode:
                raise Stop("Deployment is still terminating; retain network/identity resources and resume rollback later")
        entry["deleted_at"] = now()
        private_write(args.state, state)
        print("Removed owned resource: " + entry["kind"] + "/" + entry["name"])
    state["rolled_back"] = not retained
    state["retained_resources"] = retained
    private_write(args.state, state)
    if retained:
        print("Retained for review:\n" + "\n".join(retained))
    print("Model files, the existing Qwen service, Core, portal, namespace and storage were retained.")


def delete_with_preconditions(obj):
    """Use kubectl proxy on an OS-assigned local port and DELETE UID/RV guards."""
    import urllib.request
    import urllib.error
    import selectors
    api = obj["apiVersion"]
    group = "/api/" + api if "/" not in api else "/apis/" + api
    plural = {"Deployment": "deployments", "Service": "services", "Secret": "secrets",
              "ServiceAccount": "serviceaccounts", "NetworkPolicy": "networkpolicies"}[obj["kind"]]
    target = group + "/namespaces/" + NS + "/" + plural + "/" + obj["metadata"]["name"]
    proc = subprocess.Popen(["kubectl", "proxy", "--address=127.0.0.1", "--port=0"],
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    try:
        selector = selectors.DefaultSelector()
        selector.register(proc.stdout, selectors.EVENT_READ)
        if not selector.select(timeout=15):
            raise Stop("Timed out starting local Kubernetes proxy for guarded rollback")
        line = proc.stdout.readline()
        selector.close()
        match = re.search(r"127\.0\.0\.1:(\d+)", line)
        if not match:
            raise Stop("Could not identify local Kubernetes proxy port")
        options = {"apiVersion": "v1", "kind": "DeleteOptions", "propagationPolicy": "Foreground",
                   "preconditions": {"uid": obj["metadata"]["uid"], "resourceVersion": obj["metadata"]["resourceVersion"]}}
        req = urllib.request.Request("http://127.0.0.1:" + match.group(1) + target,
                                     data=json.dumps(options).encode(), method="DELETE",
                                     headers={"Content-Type": "application/json"})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(req, timeout=45) as response:
                response.read(1024)
        except urllib.error.HTTPError as exc:
            raise Stop("Guarded deletion was refused (HTTP " + str(exc.code) + "); resource retained")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    pre = commands.add_parser("preflight", help="Read-only node, storage, policy and capacity discovery")
    pre.add_argument("--plan", default="cpu-plan.json")
    add = commands.add_parser("install", help="Create only the four additional CPU services")
    add.add_argument("--plan", default="cpu-plan.json")
    add.add_argument("--state", default="cpu-install-state.json")
    add.add_argument("--endpoints", default="model-endpoints.json")
    remove = commands.add_parser("rollback", help="Delete only unchanged resources owned by this installation")
    remove.add_argument("--state", default="cpu-install-state.json")
    args = parser.parse_args()
    try:
        {"preflight": preflight, "install": install, "rollback": rollback}[args.command](args)
    except (Stop, KeyError, ValueError, OSError) as exc:
        message = str(exc) if isinstance(exc, Stop) else type(exc).__name__ + "; inspect the local plan/package or cluster availability"
        print("Stopped: " + message, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
