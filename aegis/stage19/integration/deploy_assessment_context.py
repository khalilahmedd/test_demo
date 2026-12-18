"""Add Assessment Context and Evidence to the existing Stage18 deployment.

The new image is built offline from the locally cached Stage18 image. The
installer owns only the Core image and app.js leaf; additive evidence tables are
retained by rollback. No inference, source, storage or ingress setting is changed.
"""
import base64
import hashlib
import json
import pathlib
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from decimal import Decimal

NS, DATA_NS = "kalisec-core", "kalisec-data"
BASE_IMAGE = "localhost/aegis/core:stage18-source-intake-v1"
NEW_IMAGE = "localhost/aegis/core:stage19-assessment-context-v1"
NODE = "lts-worker-02.ad.ashalholding.com"
BUILDER = "kalil-assessment-context-v1-builder"
STAGE18_MARKER = "/* KALIL_SOURCE_INTAKE_V1"
STAGE18_OVERLAY_SHA = "f9840a9e5bd567689a0b5a1245feeaf61fecdf021c8836f6119bf6775ed600cc"
RUNTIME_FILES = ("__init__.py", "burp_xml.py", "evidence.py", "evidence_worker.py", "evidence_qwen.py")


def run(args, data=None, capture=False, timeout=None):
    return subprocess.run(args, input=data, check=True, timeout=timeout,
                          stdout=subprocess.PIPE if capture else None).stdout


def get(kind, name, namespace=NS):
    return json.loads(run(["kubectl", "-n", namespace, "get", kind, name, "-o", "json"], capture=True))


def patch(kind, name, current, operations):
    body = [{"op": "test", "path": "/metadata/resourceVersion", "value": current["metadata"]["resourceVersion"]}] + operations
    run(["kubectl", "-n", NS, "patch", kind, name, "--type=json", "--patch-file=/dev/stdin"], json.dumps(body).encode())


def quantity_bytes(value):
    match = re.fullmatch(r"([+]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?)([KMGTPE]i|[numkKMGTPE]?)", str(value))
    if not match:
        raise RuntimeError("Unsupported or missing Core memory quantity")
    amount, suffix = match.groups()
    scales = {"": 1, "n": Decimal("0.000000001"), "u": Decimal("0.000001"), "m": Decimal("0.001"),
              "k": 1000, "K": 1000, "M": 1000**2, "G": 1000**3, "T": 1000**4, "P": 1000**5, "E": 1000**6,
              "Ki": 1024, "Mi": 1024**2, "Gi": 1024**3, "Ti": 1024**4, "Pi": 1024**5, "Ei": 1024**6}
    return Decimal(amount) * scales[suffix]


def validate_core(core):
    spec, pod = core["spec"], core["spec"]["template"]["spec"]
    matches = [(i, c) for i, c in enumerate(pod["containers"]) if c["name"] == "core"]
    if len(matches) != 1 or matches[0][1]["image"] != BASE_IMAGE:
        raise RuntimeError("Stage19 requires the healthy stage18-source-intake-v1 Core image. Finish Stage18 first.")
    index, container = matches[0]
    if spec.get("replicas", 1) != 1 or pod.get("nodeSelector", {}).get("kubernetes.io/hostname") != NODE:
        raise RuntimeError("This increment requires the existing single Core replica on Worker02")
    if container.get("imagePullPolicy") == "Always":
        raise RuntimeError("Core imagePullPolicy must support the existing local-image workflow")
    for setting in container.get("env", []):
        if setting.get("name") in ("WEB_CONCURRENCY", "UVICORN_WORKERS") and setting.get("value") != "1":
            raise RuntimeError("Only one Core process is supported in this increment")
    args = container.get("args", []) + container.get("command", [])
    for position, arg in enumerate(args):
        if arg.startswith("--workers=") and arg != "--workers=1":
            raise RuntimeError("Only one Core process is supported in this increment")
        if arg == "--workers" and (position + 1 >= len(args) or args[position + 1] != "1"):
            raise RuntimeError("Only one Core process is supported in this increment")
    resources = container.get("resources", {})
    request = quantity_bytes(resources.get("requests", {}).get("memory"))
    limit = quantity_bytes(resources.get("limits", {}).get("memory"))
    if request < 512 * 1024**2 or limit < max(request, 2 * 1024**3):
        raise RuntimeError("Expected Stage18 Core memory reservation (at least 512Mi request and 2Gi limit)")
    return index


def web_with_overlay(web, overlay):
    old = web.get("data", {}).get("app.js", "")
    required = ("function refreshNav(", "function api(", "X-Kalisec-Request", "function route(")
    if not old or not all(value in old for value in required):
        raise RuntimeError("Expected portal navigation and authentication helpers are missing")
    if old.count(STAGE18_MARKER) != 1 or "KALIL_ASSESSMENT_CONTEXT_V1" in old:
        raise RuntimeError("Expected Stage18 source overlay exactly once; no portal overwrite attempted")
    previous = old[old.index(STAGE18_MARKER):].strip()
    if hashlib.sha256(previous.encode()).hexdigest() != STAGE18_OVERLAY_SHA:
        raise RuntimeError("The deployed Stage18 source overlay differs from the verified release")
    new = old + "\n\n" + overlay + "\n"
    size = sum(len(k.encode()) + len(v.encode()) for k, v in web.get("data", {}).items())
    size += sum(len(k.encode()) + len(base64.b64decode(v, validate=True)) for k, v in web.get("binaryData", {}).items())
    size += len(new.encode()) - len(old.encode())
    if size > 850_000:
        raise RuntimeError("Portal ConfigMap data would exceed the installer budget")
    return old, new


def builder_manifest():
    return {"apiVersion": "v1", "kind": "Pod", "metadata": {"name": BUILDER, "namespace": NS,
        "labels": {"app": "aegis-image-builder"}}, "spec": {
        "restartPolicy": "Never", "nodeSelector": {"kubernetes.io/hostname": NODE}, "automountServiceAccountToken": False,
        "containers": [{"name": "dind", "image": "docker:27-dind", "imagePullPolicy": "Never",
            "args": ["--storage-driver=vfs", "--host=unix:///var/run/docker.sock", "--tls=false"],
            "securityContext": {"privileged": True},
            "resources": {"requests": {"cpu": "500m", "memory": "1Gi"}, "limits": {"cpu": "4", "memory": "4Gi"}},
            "volumeMounts": [{"name": "host-containerd", "mountPath": "/host-containerd.sock"}]}],
        "volumes": [{"name": "host-containerd", "hostPath": {"path": "/run/k3s/containerd/containerd.sock", "type": "Socket"}}]}}


def preflight_database_role():
    script = '''import sys, tempfile
try:
    from app import app, scoped_connection
    assert hasattr(app.state, "source_intake_repository")
    with scoped_connection("00000000-0000-0000-0000-000000000000") as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT current_user,rolsuper,rolbypassrls FROM pg_roles WHERE rolname=current_user")
            role=cur.fetchone()
            assert role and role[0]=="aegis_runtime" and not role[1] and not role[2]
    with tempfile.TemporaryFile() as handle:
        handle.write(b"evidence-import-preflight")
except Exception:
    sys.exit("Restricted database role, Stage18 routes or private temporary-file support is missing.")
print("Stage18 routes, restricted database role and temporary-file support verified.")
'''
    run(["kubectl", "-n", NS, "exec", "-i", "deployment/aegis-core", "--", "python", "-"], script.encode())


def main():
    package, backup = (pathlib.Path(arg).resolve() for arg in sys.argv[1:])
    integration = package / "integration"
    for command in ("kubectl", "python3"):
        if not shutil.which(command):
            raise RuntimeError("Missing command: " + command)
    core = get("deployment", "aegis-core")
    validate_core(core)
    for deployment in ("aegis-core", "kalisec-web"):
        run(["kubectl", "-n", NS, "rollout", "status", "deployment/" + deployment, "--timeout=180s"])
    web = get("configmap", "kalisec-web-html")
    old_web, new_web = web_with_overlay(web, (package / "assessment_context/assessment_context.js").read_text())
    exists = run(["kubectl", "-n", NS, "get", "pod", BUILDER, "--ignore-not-found", "-o", "name"], capture=True)
    if exists.strip():
        raise RuntimeError("The evidence builder pod already exists; no rollout attempted")
    preflight_database_role()
    backup.mkdir(parents=True, exist_ok=False, mode=0o700)
    for name, value in (("core.json", core), ("web.json", web)):
        (backup / name).write_text(json.dumps(value, indent=2))
    (backup / "app.js").write_text(old_web)
    state = {"old_image": BASE_IMAGE, "new_image": NEW_IMAGE,
             "old_web_sha256": hashlib.sha256(old_web.encode()).hexdigest(),
             "new_web_sha256": hashlib.sha256(new_web.encode()).hexdigest()}
    (backup / "rollback-state.json").write_text(json.dumps(state, indent=2))
    for name in ("rollback_assessment_context.py", "wait_for_work.py"):
        shutil.copyfile(integration / name, backup / name)
    (backup / "ROLLBACK.sh").write_text('#!/usr/bin/env bash\nset -euo pipefail\nTASK_BACKUP_DIR=$(cd -- "$(dirname -- "$0")" && pwd)\nexec python3 "$TASK_BACKUP_DIR/rollback_assessment_context.py" "$TASK_BACKUP_DIR"\n')
    (backup / "ROLLBACK.sh").chmod(0o700)
    run(["bash", "-n", str(backup / "ROLLBACK.sh")])
    created = live_changed = False
    try:
        with tempfile.TemporaryDirectory(prefix="build-", dir=backup) as workspace:
            build = pathlib.Path(workspace)
            (build / "assessment_context").mkdir()
            for name in RUNTIME_FILES:
                shutil.copyfile(package / "assessment_context" / name, build / "assessment_context" / name)
            for name in ("patch_app.py", "smoke_assessment_context.py"):
                shutil.copyfile(integration / name, build / name)
            shutil.copyfile(package / "samples/fictional-burp-items.xml", build / "fictional-burp-items.xml")
            (build / "Dockerfile").write_text(f'''FROM {BASE_IMAGE}
USER 0:0
COPY --chown=999:999 assessment_context/ /app/assessment_context/
COPY --chown=999:999 patch_app.py smoke_assessment_context.py fictional-burp-items.xml /app/
RUN python /app/patch_app.py && python -m compileall -q /app/assessment_context /app/app.py && rm /app/patch_app.py
USER 999:999
''')
            print("Building the Assessment Context image from local Stage18...", flush=True)
            run(["kubectl", "-n", NS, "create", "-f", "-"], json.dumps(builder_manifest()).encode())
            created = True
            run(["kubectl", "-n", NS, "wait", "--for=condition=Ready", "pod/" + BUILDER, "--timeout=240s"])
            for _ in range(40):
                result = subprocess.run(["kubectl", "-n", NS, "exec", BUILDER, "--", "docker", "info"],
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                if result.returncode == 0:
                    break
                time.sleep(3)
            else:
                raise RuntimeError("Docker builder did not become ready")
            prefix = ["kubectl", "--request-timeout=10m", "-n", NS, "exec", BUILDER, "--"]
            run(prefix + ["ctr", "--address", "/host-containerd.sock", "-n", "k8s.io", "images", "export", "/tmp/base.tar", BASE_IMAGE])
            run(prefix + ["docker", "load", "-i", "/tmp/base.tar"])
            run(prefix + ["mkdir", "-p", "/workspace/assessment_context"])
            for name in ("Dockerfile", "patch_app.py", "smoke_assessment_context.py", "fictional-burp-items.xml"):
                run(["kubectl", "-n", NS, "cp", str(build / name), BUILDER + ":/workspace/" + name])
            for name in RUNTIME_FILES:
                run(["kubectl", "-n", NS, "cp", str(build / "assessment_context" / name), BUILDER + ":/workspace/assessment_context/" + name])
            run(["kubectl", "--request-timeout=30m", "-n", NS, "exec", BUILDER, "--", "docker", "build",
                 "--network=none", "--pull=false", "-t", NEW_IMAGE, "/workspace"])
            print("Checking import parsing, exact context and route registration offline...", flush=True)
            run(prefix + ["docker", "run", "--rm", "--network=none", "--entrypoint", "python", NEW_IMAGE, "/app/smoke_assessment_context.py"])
            run(prefix + ["docker", "save", "-o", "/tmp/assessment-context.tar", NEW_IMAGE])
            run(prefix + ["ctr", "--address", "/host-containerd.sock", "-n", "k8s.io", "images", "import", "/tmp/assessment-context.tar"])
        print("Pause new planner, source and evidence work until this rollout completes.", flush=True)
        run(["kubectl", "--request-timeout=17m", "-n", NS, "exec", "-i", "deployment/aegis-core", "--", "python", "-u", "-"],
            (integration / "wait_for_work.py").read_bytes())
        core = get("deployment", "aegis-core")
        validate_core(core)
        current_web = get("configmap", "kalisec-web-html")
        if current_web.get("data", {}).get("app.js") != old_web:
            raise RuntimeError("Portal JavaScript changed during the build; no overlay applied")
        primary = get("cluster", "kalisec-pg", DATA_NS)["status"]["currentPrimary"]
        psql = ["kubectl", "-n", DATA_NS, "exec", "-i", primary, "-c", "postgres", "--", "psql",
                "-U", "postgres", "-d", "kalisec", "-X", "-v", "ON_ERROR_STOP=1"]
        print("Applying the additive Assessment Context schema...", flush=True)
        run(psql, (package / "assessment_context/V008__assessment_context.sql").read_bytes())
        verify = """DO $$ BEGIN
          IF NOT EXISTS(SELECT 1 FROM pg_roles WHERE rolname='aegis_runtime' AND NOT rolsuper AND NOT rolbypassrls)
          THEN RAISE EXCEPTION 'Runtime role must enforce row security'; END IF;
          IF (SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
              WHERE n.nspname='assessment_context' AND c.relname IN ('imports','records','contexts','jobs','reviews')
                AND c.relrowsecurity AND c.relforcerowsecurity) <> 5
          THEN RAISE EXCEPTION 'Evidence row security missing'; END IF;
        END $$;"""
        run(psql, verify.encode())
        core = get("deployment", "aegis-core")
        index = validate_core(core)
        live_changed = True
        patch("deployment", "aegis-core", core, [
            {"op": "test", "path": f"/spec/template/spec/containers/{index}/name", "value": "core"},
            {"op": "test", "path": f"/spec/template/spec/containers/{index}/image", "value": BASE_IMAGE},
            {"op": "replace", "path": f"/spec/template/spec/containers/{index}/image", "value": NEW_IMAGE}])
        run(["kubectl", "-n", NS, "rollout", "status", "deployment/aegis-core", "--timeout=300s"])
        run(["kubectl", "-n", NS, "exec", "deployment/aegis-core", "--", "python", "-c",
             "from app import app; import ai_reasoner; paths={r.path for r in app.routes}; assert '/api/assessment-context/capabilities' in paths; assert '/api/source-code/uploads' in paths; assert '/api/code-explorer/snapshots/{snapshot_id}/explain' in paths; assert ai_reasoner.OUTPUT_CONTRACT=='fixed-operation-keys-v5'; print('Stage19 routes loaded; Stage18 and current Qwen planner retained.')"])
        web = get("configmap", "kalisec-web-html")
        if web.get("data", {}).get("app.js") != old_web:
            raise RuntimeError("Portal JavaScript changed during rollout; no overlay overwrite attempted")
        web_with_overlay(web, (package / "assessment_context/assessment_context.js").read_text())
        patch("configmap", "kalisec-web-html", web, [{"op": "replace", "path": "/data/app.js", "value": new_web}])
        run(["kubectl", "-n", NS, "rollout", "restart", "deployment/kalisec-web"])
        run(["kubectl", "-n", NS, "rollout", "status", "deployment/kalisec-web", "--timeout=300s"])
        live_changed = False
        print("Assessment Context deployed. Hard-refresh and open Assessment Evidence.")
        print("Run the fictional import and one cited Qwen review acceptance check from the guide.")
        print("Rollback: " + str(backup / "ROLLBACK.sh"))
    except BaseException:
        if live_changed:
            print("Deployment interrupted after a live change; restoring owned application fields.", file=sys.stderr)
            result = subprocess.run([sys.executable, str(backup / "rollback_assessment_context.py"), str(backup), "--recovery"])
            if result.returncode:
                print("Rollback needs attention: " + str(backup / "ROLLBACK.sh"), file=sys.stderr)
        raise
    finally:
        if created:
            subprocess.run(["kubectl", "-n", NS, "delete", "pod", BUILDER, "--ignore-not-found", "--wait=false"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    try:
        main()
    except (RuntimeError, subprocess.CalledProcessError, KeyError, ValueError, OSError) as error:
        print("Assessment Context deployment stopped: " + str(error), file=sys.stderr)
        sys.exit(1)
