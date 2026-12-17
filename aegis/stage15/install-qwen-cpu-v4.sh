#!/usr/bin/env bash
# KALIL/SEC CPU inference reliability patch for the known local-image v3 deployment.
# Run on Master01 after closing planner tabs. No model or database changes.
set -Eeuo pipefail
umask 077
bash -n "$0"
NS=kalisec-core
BUILDER=kalil-qwen-cpu-v4-builder
EXPECTED_IMAGE=localhost/aegis/core:stage14-qwen3-batching-v3
NEW_IMAGE=localhost/aegis/core:stage14-qwen3-cpu-v4
SOURCE_COMMIT=c50943d3fae8a8eb8c77417086c90545489f637f
BASE="https://raw.githubusercontent.com/khalilahmedd/test_demo/$SOURCE_COMMIT/aegis"
TMP=$(mktemp -d)
BACKUP="$HOME/kalil-qwen-cpu-v4-backup-$(date +%Y%m%d-%H%M%S)"
BUILDER_CREATED=0
LIVE_CHANGED=0

cleanup() {
  if [[ "$BUILDER_CREATED" == 1 ]]; then
    kubectl -n "$NS" delete pod "$BUILDER" --ignore-not-found --wait=false >/dev/null 2>&1 || true
  fi
  rm -rf "$TMP"
}
handle_failure() {
  local task_status="$1"
  local task_line="$2"
  trap - ERR INT TERM
  echo "CPU patch stopped at line $task_line (exit $task_status)." >&2
  if [[ "$LIVE_CHANGED" == 1 ]]; then
    echo "Attempting restoration of the changed application fields..." >&2
    if bash "$BACKUP/ROLLBACK.sh"; then
      echo "Previous application fields restored." >&2
    else
      echo "Restoration needs attention. Review $BACKUP/ROLLBACK.sh" >&2
    fi
  else
    echo "Core, web configuration and Ingress were not changed." >&2
  fi
  exit "$task_status"
}
trap cleanup EXIT
trap 'handle_failure $? $LINENO' ERR
trap 'handle_failure 130 $LINENO' INT
trap 'handle_failure 143 $LINENO' TERM

for tool in kubectl curl python3; do
  command -v "$tool" >/dev/null || {
    echo "Required command is missing: $tool" >&2
    exit 1
  }
done
mkdir -p "$BACKUP"
printf '%s\n' "$SOURCE_COMMIT" > "$BACKUP/source-commit"

validate_core() {
  python3 - "$1" "$EXPECTED_IMAGE" <<'PY'
import json, sys
deployment = json.load(open(sys.argv[1]))
spec = deployment["spec"]
pod = spec["template"]["spec"]
containers = [item for item in pod["containers"] if item["name"] == "core"]
if len(containers) != 1 or containers[0]["image"] != sys.argv[2]:
    sys.exit("Expected the stage14-qwen3-batching-v3 Core image; no rollout performed.")
if spec.get("replicas", 1) != 1:
    sys.exit("This local-image patch requires the existing single Core replica.")
if pod.get("nodeSelector", {}).get("kubernetes.io/hostname") != "lts-worker-02.ad.ashalholding.com":
    sys.exit("Core must remain pinned to the Worker02 node receiving the local image.")
if containers[0].get("imagePullPolicy") == "Always":
    sys.exit("Core uses imagePullPolicy Always; local-image rollout was not attempted.")
print("Existing Core image, replica count and local-image node placement verified.")
PY
}
kubectl -n "$NS" get deployment aegis-core -o json > "$TMP/core.json"
validate_core "$TMP/core.json"
if kubectl -n "$NS" get pod "$BUILDER" >/dev/null 2>&1; then
  echo "Builder already exists: $BUILDER. No changes were made." >&2
  exit 1
fi

echo "Downloading the pinned CPU patch sources..."
for name in ai_reasoner.py app.js test_ai_reasoner.py wait_for_idle.py test_planner_ui.js; do
  curl -fsSL --retry 2 --connect-timeout 20 --max-time 180 \
    "$BASE/stage15/cpu-v4/$name" -o "$TMP/$name"
done
curl -fsSL --retry 2 --connect-timeout 20 --max-time 180 \
  "$BASE/stage06/local/builder-pod.yaml" -o "$TMP/builder.yaml"
python3 -m py_compile "$TMP/ai_reasoner.py" "$TMP/test_ai_reasoner.py" "$TMP/wait_for_idle.py"
if command -v node >/dev/null 2>&1; then
  node --check "$TMP/app.js"
  node "$TMP/test_planner_ui.js" "$TMP/app.js"
fi
sed -i "s/name: aegis-image-builder/name: $BUILDER/g" "$TMP/builder.yaml"

cat > "$TMP/Dockerfile" <<EOF
FROM $EXPECTED_IMAGE
COPY --chown=999:999 ai_reasoner.py /app/ai_reasoner.py
USER 999:999
EOF

echo "Building the new Core image using the existing local builder..."
kubectl -n "$NS" create -f "$TMP/builder.yaml"
BUILDER_CREATED=1
kubectl -n "$NS" wait --for=condition=Ready "pod/$BUILDER" --timeout=240s
for task_attempt in $(seq 1 40); do
  if kubectl -n "$NS" exec "$BUILDER" -- docker info >/dev/null 2>&1; then
    break
  fi
  sleep 3
done
kubectl -n "$NS" exec "$BUILDER" -- docker info >/dev/null
kubectl --request-timeout=10m -n "$NS" exec "$BUILDER" -- \
  ctr --address /host-containerd.sock -n k8s.io images export /tmp/kalil-cpu-base.tar "$EXPECTED_IMAGE"
kubectl --request-timeout=10m -n "$NS" exec "$BUILDER" -- \
  docker load -i /tmp/kalil-cpu-base.tar
kubectl -n "$NS" exec "$BUILDER" -- mkdir -p /workspace
kubectl -n "$NS" cp "$TMP/ai_reasoner.py" "$BUILDER:/workspace/ai_reasoner.py"
kubectl -n "$NS" cp "$TMP/Dockerfile" "$BUILDER:/workspace/Dockerfile"
kubectl --request-timeout=30m -n "$NS" exec "$BUILDER" -- \
  docker build --network=none --pull=false -t "$NEW_IMAGE" /workspace

echo "Running offline Python regression tests in the new image..."
kubectl --request-timeout=3m -n "$NS" exec -i "$BUILDER" -- \
  docker run --rm --network=none -i --entrypoint python "$NEW_IMAGE" - \
  < "$TMP/test_ai_reasoner.py"

kubectl --request-timeout=10m -n "$NS" exec "$BUILDER" -- \
  docker save -o /tmp/kalil-cpu-v4.tar "$NEW_IMAGE"
kubectl --request-timeout=10m -n "$NS" exec "$BUILDER" -- \
  ctr --address /host-containerd.sock -n k8s.io images import /tmp/kalil-cpu-v4.tar

echo "Close all AI Planner tabs while this rollout completes."
echo "Waiting for the existing model request to drain (maximum 15 minutes)..."
kubectl --request-timeout=17m -n "$NS" exec -i deployment/aegis-core -- python -u - \
  < "$TMP/wait_for_idle.py"

# Capture the exact fields to restore immediately before application mutation.
kubectl -n "$NS" get deployment aegis-core -o json > "$TMP/core.json"
validate_core "$TMP/core.json"
kubectl -n "$NS" get configmap kalisec-web-html -o json > "$TMP/web.json"
kubectl -n "$NS" get ingress aegis-core -o json > "$TMP/ingress.json"
python3 - "$TMP" "$BACKUP" "$NEW_IMAGE" <<'PY'
import hashlib, json, pathlib, sys
tmp, backup = map(pathlib.Path, sys.argv[1:3])
new_image = sys.argv[3]
core = json.loads((tmp / "core.json").read_text())
web = json.loads((tmp / "web.json").read_text())
ingress = json.loads((tmp / "ingress.json").read_text())
containers = core["spec"]["template"]["spec"]["containers"]
index = next(i for i, item in enumerate(containers) if item["name"] == "core")
old_image = containers[index]["image"]
old_script = web["data"]["app.js"]
new_script = (tmp / "app.js").read_text()
keys = ["nginx.ingress.kubernetes.io/proxy-read-timeout",
        "nginx.ingress.kubernetes.io/proxy-send-timeout"]
annotations = ingress["metadata"].get("annotations", {})
def write(directory, name, value):
    (directory / name).write_text(json.dumps(value))
write(backup, "core-rollback.json", {"spec":{"template":{"spec":{"containers":[
    {"name":"core", "image":old_image}]}}}})
write(backup, "web-rollback.json", {"data":{"app.js":old_script}})
write(backup, "ingress-rollback.json",
      {"metadata":{"annotations":{key:annotations.get(key) for key in keys}}})
write(tmp, "core-patch.json", [
    {"op":"test", "path":"/spec/template/spec/containers/%d/name" % index, "value":"core"},
    {"op":"test", "path":"/spec/template/spec/containers/%d/image" % index, "value":old_image},
    {"op":"replace", "path":"/spec/template/spec/containers/%d/image" % index, "value":new_image}])
write(tmp, "web-patch.json", [
    {"op":"test", "path":"/data/app.js", "value":old_script},
    {"op":"replace", "path":"/data/app.js", "value":new_script}])
write(tmp, "ingress-patch.json", {"metadata":{"annotations":{key:"600" for key in keys}}})
(backup / "old-image").write_text(old_image + "\n")
(backup / "new-image").write_text(new_image + "\n")
(backup / "installed-web.sha256").write_text(hashlib.sha256(new_script.encode()).hexdigest())
PY

cat > "$BACKUP/ROLLBACK.sh" <<'ROLLBACK'
#!/usr/bin/env bash
# Close planner tabs before a manual rollback. Restores only the fields changed by v4.
set -uo pipefail
TASK_BACKUP_DIR=$(cd -- "$(dirname -- "$0")" && pwd)
TASK_OLD_IMAGE=$(cat "$TASK_BACKUP_DIR/old-image")
TASK_NEW_IMAGE=$(cat "$TASK_BACKUP_DIR/new-image")
TASK_LIVE_IMAGE=$(kubectl -n kalisec-core get deployment aegis-core \
  -o jsonpath='{.spec.template.spec.containers[?(@.name=="core")].image}') || exit 1
if [[ "$TASK_LIVE_IMAGE" != "$TASK_NEW_IMAGE" && "$TASK_LIVE_IMAGE" != "$TASK_OLD_IMAGE" ]]; then
  echo "Core was changed by another deployment; inspect backup before rollback." >&2
  exit 1
fi
task_failed=0
kubectl -n kalisec-core patch deployment aegis-core --type strategic \
  --patch-file "$TASK_BACKUP_DIR/core-rollback.json" || task_failed=1
kubectl -n kalisec-core rollout status deployment/aegis-core --timeout=300s || task_failed=1
kubectl -n kalisec-core patch ingress aegis-core --type merge \
  --patch-file "$TASK_BACKUP_DIR/ingress-rollback.json" || task_failed=1
# Compare the live web key before restoring, so a failed apply cannot overwrite
# a different operator's app.js change.
if python3 - "$TASK_BACKUP_DIR" <<'PYWEB'
import hashlib, json, pathlib, subprocess, sys
backup = pathlib.Path(sys.argv[1])
old_script = json.loads((backup / "web-rollback.json").read_text())["data"]["app.js"]
installed_hash = (backup / "installed-web.sha256").read_text().strip()
resource = json.loads(subprocess.check_output(
    ["kubectl","-n","kalisec-core","get","configmap","kalisec-web-html","-o","json"]))
current = resource["data"]["app.js"]
if current == old_script:
    sys.exit(0)
if hashlib.sha256(current.encode()).hexdigest() != installed_hash:
    sys.exit("Web app.js was changed independently; automatic restoration skipped.")
patch = [{"op":"test","path":"/data/app.js","value":current},
         {"op":"replace","path":"/data/app.js","value":old_script}]
subprocess.run(["kubectl","-n","kalisec-core","patch","configmap","kalisec-web-html",
                "--type=json","--patch-file=/dev/stdin"],
               input=json.dumps(patch).encode(), check=True)
subprocess.run(["kubectl","-n","kalisec-core","rollout","restart","deployment/kalisec-web"], check=True)
subprocess.run(["kubectl","-n","kalisec-core","rollout","status","deployment/kalisec-web",
                "--timeout=300s"], check=True)
PYWEB
then
  :
else
  task_failed=1
fi
exit "$task_failed"
ROLLBACK
chmod 700 "$BACKUP/ROLLBACK.sh"
bash -n "$BACKUP/ROLLBACK.sh"

echo "Applying CPU inference timeouts and Core image..."
LIVE_CHANGED=1
kubectl -n "$NS" patch ingress aegis-core --type merge --patch-file "$TMP/ingress-patch.json"
kubectl -n "$NS" patch deployment aegis-core --type json --patch-file "$TMP/core-patch.json"
kubectl -n "$NS" rollout status deployment/aegis-core --timeout=300s
kubectl -n "$NS" exec deployment/aegis-core -- python -c \
  'import ai_reasoner as a; assert (a.MAX_OPERATIONS,a.MAX_CANDIDATES,a.MAX_OUTPUT_TOKENS,a.INFERENCE_TIMEOUT_SECONDS)==(2,2,1200,480); print("CPU inference settings loaded: 2 operations, 2 drafts, 1200 tokens, 480s socket timeout")'

echo "Publishing the frontend with saved-batch progress..."
kubectl -n "$NS" patch configmap kalisec-web-html --type json --patch-file "$TMP/web-patch.json"
kubectl -n "$NS" rollout restart deployment/kalisec-web
kubectl -n "$NS" rollout status deployment/kalisec-web --timeout=300s
LIVE_CHANGED=0
echo "CPU inference patch deployed. Full model generation still requires a UI check."
echo "Hard-refresh the portal, open one AI Planner tab and generate once."
echo "Rollback: $BACKUP/ROLLBACK.sh"
