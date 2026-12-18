#!/usr/bin/env python3
"""Provide bounded pod-local temporary storage for the verified Stage17 Core.

No database credential, role, image, security context or existing mount changes.
The default operation probes first. --rollback restores only this helper's
marked mount and volume while the same Stage17 deployment still owns them.
"""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import uuid

NS = "kalisec-core"
IMAGE = "localhost/aegis/core:stage17-code-explorer-v1"
NAME = "kalisec-core-tmp"
MARKER = "kalisec.io/runtime-temp-fix"
MARKER_PATH = "/metadata/annotations/" + MARKER.replace("/", "~1")
VOLUME = {"name": NAME, "emptyDir": {"sizeLimit": "512Mi"}}
MOUNT = {"name": NAME, "mountPath": "/tmp"}
SENTINEL = "KALISEC_TMP_PROBE_V1:"

PROBE = r'''import json, re, tempfile
result={"db":{"ok":False},"tmp":{"ok":False,"phase":"not_run"}}
phase="app_import"
role=None
try:
    from app import scoped_connection
    phase="database_connection"
    with scoped_connection("00000000-0000-0000-0000-000000000000") as conn:
        with conn.cursor() as cur:
            phase="database_query"
            cur.execute("SET LOCAL statement_timeout='10s'")
            cur.execute("SELECT current_user,rolsuper,rolbypassrls FROM pg_roles WHERE rolname=current_user")
            role=cur.fetchone()
            if not role or role[0]!="aegis_runtime" or role[1] is not False or role[2] is not False:
                phase="database_role_attributes"
                raise ValueError("role")
    result["db"]={"ok":True,"phase":"database_verified"}
except Exception as error:
    code=getattr(error,"sqlstate",None)
    result["db"]={"ok":False,"phase":phase,"class":type(error).__name__,
                  "sqlstate":code if isinstance(code,str) and re.fullmatch(r"[A-Z0-9]{5}",code) else None}
    if phase=="database_role_attributes" and isinstance(role,(tuple,list)) and len(role)==3:
        result["db"].update(effective_role=role[0],rolsuper=role[1],rolbypassrls=role[2])
if result["db"]["ok"]:
    try:
        with tempfile.TemporaryFile() as handle:
            handle.write(b"kalisec-temp-check")
            handle.flush(); handle.seek(0)
            if handle.read()!=b"kalisec-temp-check": raise ValueError("verification")
        result["tmp"]={"ok":True,"phase":"temporary_file_verified"}
    except Exception as error:
        result["tmp"]={"ok":False,"phase":"temporary_file","class":type(error).__name__,
                       "errno":getattr(error,"errno",None)}
print("KALISEC_TMP_PROBE_V1:"+json.dumps(result,separators=(",",":")))
'''

IDLE = r'''import json, os, sys, time, urllib.request
base="http://qwen3-inference.kalisec-ai.svc.cluster.local:8080"
if os.getenv("KALIL_QWEN_ENABLED","false").lower()!="true":
    print("Qwen is disabled; model drain skipped.",flush=True); sys.exit(0)
if os.getenv("KALIL_QWEN_URL",base).rstrip("/")!=base:
    sys.exit("Model endpoint differs from the expected private service; stopped.")
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs): return None
opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
deadline=time.monotonic()+900
idle=0
while time.monotonic()<deadline:
    try:
        with opener.open(base+"/slots",timeout=10) as response: raw=response.read(32769)
        if len(raw)>32768: raise ValueError("limit")
        slots=json.loads(raw)
        if not isinstance(slots,list) or not 1<=len(slots)<=32 or any(
            not isinstance(s,dict) or type(s.get("is_processing")) is not bool for s in slots):
            raise ValueError("shape")
        busy=sum(s["is_processing"] for s in slots)
        idle=0 if busy else idle+1
        print("Waiting for active inference." if busy else "Model idle observation %s/3."%idle,flush=True)
        if idle>=3: sys.exit(0)
    except Exception as error:
        idle=0
        print("Model observation unavailable ("+type(error).__name__+"); waiting.",flush=True)
    time.sleep(5)
sys.exit("Model did not reach stable idle within 15 minutes; stopped.")
'''


def run(args, data=None, capture=True, timeout=60):
    return subprocess.run(args, input=data, check=True, timeout=timeout,
                          stdout=subprocess.PIPE if capture else None, stderr=subprocess.PIPE).stdout


def get():
    return json.loads(run(["kubectl", "--request-timeout=30s", "-n", NS, "get", "deployment", "aegis-core", "-o", "json"]))


def core(deployment):
    items = [(i, c) for i, c in enumerate(deployment["spec"]["template"]["spec"]["containers"]) if c.get("name") == "core"]
    if len(items) != 1:
        raise RuntimeError("Core container cannot be identified uniquely")
    if items[0][1].get("image") != IMAGE or deployment["spec"].get("replicas", 1) != 1:
        raise RuntimeError("This helper requires one replica of stage17-code-explorer-v1")
    return items[0]


def probe():
    output = run(["kubectl", "--request-timeout=45s", "-n", NS, "exec", "-i", "deployment/aegis-core", "-c", "core", "--", "python", "-"], PROBE.encode())
    lines = output.decode("utf-8", "replace").splitlines()
    if not lines or not lines[-1].startswith(SENTINEL):
        raise RuntimeError("Core probe did not return its expected structured result")
    result = json.loads(lines[-1][len(SENTINEL):])
    if not isinstance(result, dict) or set(result) != {"db", "tmp"} or any(
            not isinstance(result[k], dict) or type(result[k].get("ok")) is not bool for k in result):
        raise RuntimeError("Core probe returned an invalid result")
    return result


def diagnostic(result):
    for key in ("db", "tmp"):
        value = result[key]
        # Whitelist metadata; never print exception messages, DSNs or raw output.
        safe = {k: value[k] for k in ("ok", "phase", "class", "sqlstate", "errno", "effective_role", "rolsuper", "rolbypassrls") if k in value}
        print(key + ": " + json.dumps(safe), flush=True)


def require_fixable(result):
    if result["db"]["ok"] is not True:
        raise RuntimeError("Database prerequisite failed; no temporary-storage change was made")
    if result["tmp"]["ok"]:
        return False
    temp = result["tmp"]
    if temp.get("class") not in ("FileNotFoundError", "PermissionError", "OSError") or temp.get("errno") not in (2, 13, 30):
        raise RuntimeError("Temporary-file failure needs investigation; no storage change was made")
    return True


def fix_operations(deployment, token):
    index, container = core(deployment)
    pod = deployment["spec"]["template"]["spec"]
    if container.get("securityContext", {}).get("readOnlyRootFilesystem") is not True:
        raise RuntimeError("Expected read-only Core root filesystem is not configured")
    if MARKER in (deployment["metadata"].get("annotations") or {}):
        raise RuntimeError("A temporary-storage recovery marker already exists")
    mounts = container.get("volumeMounts", [])
    if any(m.get("mountPath") in ("/", "/tmp") or m.get("mountPath", "").startswith("/tmp/") for m in mounts):
        raise RuntimeError("An existing Core temporary-path mount needs separate investigation")
    all_containers = pod["containers"] + pod.get("initContainers", []) + pod.get("ephemeralContainers", [])
    if any(v.get("name") == NAME for v in pod.get("volumes", [])) or any(
            m.get("name") == NAME for c in all_containers for m in c.get("volumeMounts", [])):
        raise RuntimeError("The recovery volume name is already in use")
    prefix = f"/spec/template/spec/containers/{index}"
    operations = [{"op": "test", "path": prefix + "/name", "value": "core"},
                  {"op": "test", "path": prefix + "/image", "value": IMAGE},
                  {"op": "test", "path": prefix + "/securityContext/readOnlyRootFilesystem", "value": True}]
    for parent, field, obj, item in (("/spec/template/spec", "volumes", pod, VOLUME), (prefix, "volumeMounts", container, MOUNT)):
        operations.append({"op": "add", "path": parent + "/" + field + ("/-" if field in obj else ""),
                           "value": item if field in obj else [item]})
    if "annotations" not in deployment["metadata"]:
        operations.append({"op": "add", "path": "/metadata/annotations", "value": {}})
    operations.append({"op": "add", "path": MARKER_PATH, "value": token})
    return operations


def patch(deployment, operations):
    body = [{"op": "test", "path": "/metadata/resourceVersion", "value": deployment["metadata"]["resourceVersion"]}] + operations
    run(["kubectl", "--request-timeout=30s", "-n", NS, "patch", "deployment", "aegis-core", "--type=json", "--patch-file=/dev/stdin"], json.dumps(body).encode())


def rollout():
    run(["kubectl", "-n", NS, "rollout", "status", "deployment/aegis-core", "--timeout=300s"], capture=False, timeout=330)


def drain():
    print("Pause new AI Planner and source explanations while the model drains.", flush=True)
    run(["kubectl", "--request-timeout=17m", "-n", NS, "exec", "-i", "deployment/aegis-core", "-c", "core", "--", "python", "-u", "-"], IDLE.encode(), capture=False, timeout=1030)


def private_write(path, data):
    with open(path, "x", encoding="utf-8") as handle:
        os.chmod(path, 0o600)
        handle.write(data)


def backup_state(deployment, token):
    backup = Path(tempfile.mkdtemp(prefix="kalil-stage18-temp-backup-", dir=Path.home()))
    private_write(backup / "deployment.json", json.dumps(deployment, indent=2))
    state = {"deployment_uid": deployment["metadata"]["uid"], "image": IMAGE, "marker": token, "mount": MOUNT, "volume": VOLUME}
    private_write(backup / "state.json", json.dumps(state, indent=2))
    private_write(backup / "recover_stage18_tmp.py", Path(__file__).read_text())
    return backup, state


def rollback_operations(deployment, state):
    marker = (deployment["metadata"].get("annotations") or {}).get(MARKER)
    if marker is None:
        return []
    if marker != state["marker"] or deployment["metadata"]["uid"] != state["deployment_uid"]:
        raise RuntimeError("Recovery ownership changed; current deployment was retained")
    index, container = core(deployment)
    pod = deployment["spec"]["template"]["spec"]
    mount_matches = [(i, m) for i, m in enumerate(container.get("volumeMounts", [])) if m.get("name") == NAME]
    volume_matches = [(i, v) for i, v in enumerate(pod.get("volumes", [])) if v.get("name") == NAME]
    if len(mount_matches) > 1 or len(volume_matches) > 1 or any(m != state["mount"] for _, m in mount_matches) or any(v != state["volume"] for _, v in volume_matches):
        raise RuntimeError("Owned temporary storage changed independently; it was retained")
    others = [c for i, c in enumerate(pod["containers"]) if i != index] + pod.get("initContainers", []) + pod.get("ephemeralContainers", [])
    if any(m.get("name") == NAME for c in others for m in c.get("volumeMounts", [])):
        raise RuntimeError("Another container references the temporary volume; it was retained")
    operations = [{"op": "test", "path": MARKER_PATH, "value": state["marker"]},
                  {"op": "test", "path": f"/spec/template/spec/containers/{index}/image", "value": IMAGE}]
    for matches, path in ((mount_matches, f"/spec/template/spec/containers/{index}/volumeMounts"), (volume_matches, "/spec/template/spec/volumes")):
        for pos, value in matches:
            operations += [{"op": "test", "path": path + f"/{pos}", "value": value}, {"op": "remove", "path": path + f"/{pos}"}]
    operations.append({"op": "remove", "path": MARKER_PATH})
    return operations


def rollback(backup, recovery=False):
    state = json.loads((backup / "state.json").read_text())
    if not recovery:
        current = get()
        if rollback_operations(current, state):
            drain()
    current = get()
    operations = rollback_operations(current, state)
    if operations:
        patch(current, operations)
        rollout()
        print("Owned temporary-storage recovery changes restored; database and application image retained.")
    else:
        print("No matching recovery ownership marker; deployment was left unchanged.")


def verify_applied(deployment, state):
    _, container = core(deployment)
    pod = deployment["spec"]["template"]["spec"]
    mounts = [m for m in container.get("volumeMounts", []) if m.get("name") == NAME]
    volumes = [v for v in pod.get("volumes", []) if v.get("name") == NAME]
    if (deployment["metadata"]["uid"] != state["deployment_uid"]
            or deployment["metadata"].get("annotations", {}).get(MARKER) != state["marker"]
            or container.get("securityContext", {}).get("readOnlyRootFilesystem") is not True
            or mounts != [state["mount"]] or volumes != [state["volume"]]):
        raise RuntimeError("Temporary-storage ownership, mount, bound or read-only setting changed")


def apply_fix():
    original = get()
    core(original)
    result = probe()
    diagnostic(result)
    if not require_fixable(result):
        print("Database and temporary-file checks passed. No change needed; retry the verified Stage18 installer.")
        return
    token = str(uuid.uuid4())
    fix_operations(original, token)
    drain()
    current = get()
    if current["metadata"]["uid"] != original["metadata"]["uid"] or current["spec"]["template"] != original["spec"]["template"]:
        raise RuntimeError("Core configuration changed while waiting; no change was applied")
    result = probe()
    diagnostic(result)
    if not require_fixable(result):
        print("Temporary files now work. No deployment change was applied.")
        return
    operations = fix_operations(current, token)
    backup, state = backup_state(current, token)
    print("Private recovery backup: " + str(backup), flush=True)
    print("Rollback: python3 " + str(backup / "recover_stage18_tmp.py") + " --rollback " + str(backup), flush=True)
    try:
        patch(current, operations)
        rollout()
        final = get()
        verify_applied(final, state)
        result = probe()
        diagnostic(result)
        if not result["db"]["ok"] or not result["tmp"]["ok"]:
            raise RuntimeError("Post-rollout database or temporary-file check failed")
    except BaseException:
        print("Recovery did not finish; attempting to restore only this helper's owned fields.", file=sys.stderr)
        try:
            rollback(backup, recovery=True)
        except Exception as error:
            detail = str(error) if isinstance(error, RuntimeError) else type(error).__name__
            print("Automatic recovery needs attention (" + detail + "). Use the printed backup path.", file=sys.stderr)
        raise
    print("Writable bounded /tmp verified with read-only root filesystem preserved. Retry the verified Stage18 installer.")


if __name__ == "__main__":
    os.umask(0o077)
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    try:
        if len(sys.argv) == 3 and sys.argv[1] == "--rollback":
            rollback(Path(sys.argv[2]).resolve())
        elif len(sys.argv) == 1:
            apply_fix()
        else:
            raise RuntimeError("Usage: recover_stage18_tmp.py [--rollback BACKUP_DIRECTORY]")
    except (Exception, KeyboardInterrupt) as error:
        print(str(error) if isinstance(error, RuntimeError) else "Recovery stopped (" + type(error).__name__ + "); no credentials or raw command diagnostics were printed.", file=sys.stderr)
        sys.exit(1)
