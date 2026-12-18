"""Restore only Stage19-owned app fields; keep imported evidence and schema."""
import hashlib
import json
import pathlib
import subprocess
import sys

NS = "kalisec-core"


def run(args, data=None, capture=False):
    return subprocess.run(args, input=data, check=True, stderr=subprocess.PIPE,
                          stdout=subprocess.PIPE if capture else None).stdout


def get(kind, name):
    return json.loads(run(["kubectl", "-n", NS, "get", kind, name, "-o", "json"], capture=True))


def patch(kind, name, current, operations):
    body = [{"op": "test", "path": "/metadata/resourceVersion", "value": current["metadata"]["resourceVersion"]}] + operations
    run(["kubectl", "-n", NS, "patch", kind, name, "--type=json", "--patch-file=/dev/stdin"], json.dumps(body).encode())


def describe(error):
    if isinstance(error, subprocess.CalledProcessError):
        # Avoid echoing full command arguments, patch bodies or backup contents.
        detail = (error.stderr or b"").decode("utf-8", "replace").strip().splitlines()
        return f"kubectl exit {error.returncode}: " + (detail[-1][:300] if detail else "no diagnostic returned")
    return str(error)


def retryable(error):
    text = (error.stderr or b"").decode("utf-8", "replace").lower()
    return any(marker in text for marker in (
        "(conflict)", "http 409", "status code 409", '"code":409', '"code": 409',
        "the object has been modified", "test failed", "test operation", "testing value", "test is unsuccessful"))


def restore(kind, name, changes):
    for attempt in range(3):
        current = get(kind, name)
        operations, notices = changes(current)
        if not operations:
            return False, notices
        try:
            patch(kind, name, current, operations)
            return True, notices
        except subprocess.CalledProcessError as error:
            if not retryable(error) or attempt == 2:
                return False, notices + [describe(error)]
    raise RuntimeError("Unreachable rollback retry state")


def core_changes(current, state):
    matches = [(i, c) for i, c in enumerate(current["spec"]["template"]["spec"]["containers"]) if c["name"] == "core"]
    if len(matches) != 1:
        return [], ["Core container cannot be identified uniquely; it was retained"]
    index, container = matches[0]
    if container["image"] == state["old_image"]:
        return [], []
    if container["image"] != state["new_image"]:
        return [], ["Core image changed independently; it was retained"]
    base = f"/spec/template/spec/containers/{index}"
    return [{"op": "test", "path": base + "/name", "value": "core"},
            {"op": "test", "path": base + "/image", "value": state["new_image"]},
            {"op": "replace", "path": base + "/image", "value": state["old_image"]}], []


def web_changes(current, state, old):
    digest = hashlib.sha256(current.get("data", {}).get("app.js", "").encode()).hexdigest()
    if digest == state["old_web_sha256"]:
        return [], []
    if digest != state["new_web_sha256"]:
        return [], ["Portal JavaScript changed independently; it was retained"]
    return [{"op": "replace", "path": "/data/app.js", "value": old}], []


def main():
    backup = pathlib.Path(sys.argv[1]).resolve()
    state = json.loads((backup / "rollback-state.json").read_text())
    recovery = sys.argv[2:] == ["--recovery"]
    if sys.argv[2:] and not recovery:
        raise ValueError("Unknown rollback option")
    if not recovery:
        current = get("deployment", "aegis-core")
        if any(c["name"] == "core" and c["image"] == state["new_image"]
               for c in current["spec"]["template"]["spec"]["containers"]):
            print("Pause new work while model and durable jobs drain before rollback.", flush=True)
            run(["kubectl", "--request-timeout=17m", "-n", NS, "exec", "-i", "deployment/aegis-core", "--", "python", "-u", "-"],
                (backup / "wait_for_work.py").read_bytes())
    failures, changed = [], {"web": False, "core": False}
    try:
        old = (backup / "app.js").read_text()
        if hashlib.sha256(old.encode()).hexdigest() != state["old_web_sha256"]:
            raise ValueError("Backed-up JavaScript does not match its recorded hash")
        changed["web"], notices = restore("configmap", "kalisec-web-html", lambda current: web_changes(current, state, old))
        failures.extend("Portal: " + notice for notice in notices)
    except (OSError, ValueError, RuntimeError, KeyError, subprocess.CalledProcessError) as error:
        failures.append("Portal: " + describe(error))
    try:
        changed["core"], notices = restore("deployment", "aegis-core", lambda current: core_changes(current, state))
        failures.extend("Core: " + notice for notice in notices)
    except (OSError, ValueError, RuntimeError, KeyError, subprocess.CalledProcessError) as error:
        failures.append("Core: " + describe(error))
    # Restore independent resources before waiting for either deployment.
    checks = []
    if changed["web"]:
        try:
            run(["kubectl", "-n", NS, "rollout", "restart", "deployment/kalisec-web"])
            checks.append("kalisec-web")
        except (OSError, subprocess.CalledProcessError) as error:
            failures.append("Portal restart: " + describe(error))
    if changed["core"]:
        checks.append("aegis-core")
    for deployment in checks:
        try:
            run(["kubectl", "-n", NS, "rollout", "status", "deployment/" + deployment, "--timeout=300s"])
        except (OSError, subprocess.CalledProcessError) as error:
            failures.append(deployment + ": " + describe(error))
    print("Imported evidence, review history, source captures and additive schema were retained.")
    if failures:
        print("Rollback restored the fields it could own; attention is required:", file=sys.stderr)
        for failure in failures:
            print("- " + failure, file=sys.stderr)
        return 1
    print("Previous Core image and portal JavaScript restored.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, RuntimeError, KeyError, subprocess.CalledProcessError) as error:
        raise SystemExit("Rollback stopped: " + describe(error))
