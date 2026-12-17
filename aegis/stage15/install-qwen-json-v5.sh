#!/usr/bin/env bash
# Qwen3 v5: strict draft schema, trusted operation binding and rejection diagnostics.
# Run on Master01 with AI Planner tabs closed.
set -Eeuo pipefail
umask 077
bash -n "$0"
NS=kalisec-core
BUILDER=kalil-qwen-json-v5-builder
EXPECTED_IMAGE=localhost/aegis/core:stage14-qwen3-cpu-v4
NEW_IMAGE=localhost/aegis/core:stage14-qwen3-json-v5
SOURCE_COMMIT=3e7f49f438890b866138926039028d1d18d42cee
BASE="https://raw.githubusercontent.com/khalilahmedd/test_demo/$SOURCE_COMMIT/aegis"
TMP=$(mktemp -d)
BACKUP="$HOME/kalil-qwen-json-v5-backup-$(date +%Y%m%d-%H%M%S)"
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
  echo "JSON contract patch stopped at line $task_line (exit $task_status)." >&2
  if [[ "$LIVE_CHANGED" == 1 ]]; then
    if bash "$BACKUP/ROLLBACK.sh"; then
      echo "Previous Core image restored." >&2
    else
      echo "Rollback needs attention: $BACKUP/ROLLBACK.sh" >&2
    fi
  else
    echo "The running Core deployment was not changed." >&2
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
    sys.exit("Expected stage14-qwen3-cpu-v4; Core was not changed.")
if spec.get("replicas",1) != 1:
    sys.exit("This local-image patch requires the existing single Core replica.")
if pod.get("nodeSelector",{}).get("kubernetes.io/hostname") != "lts-worker-02.ad.ashalholding.com":
    sys.exit("Core must be pinned to Worker02, where the new local image is imported.")
if containers[0].get("imagePullPolicy") == "Always":
    sys.exit("Core uses imagePullPolicy Always; local-image rollout was not attempted.")
print("Existing CPU-v4 image and local-image placement verified.")
PY
}
kubectl -n "$NS" get deployment aegis-core -o json > "$TMP/core.json"
validate_core "$TMP/core.json"
if kubectl -n "$NS" get pod "$BUILDER" >/dev/null 2>&1; then
  echo "Builder already exists: $BUILDER. No changes were made." >&2
  exit 1
fi

echo "Downloading pinned JSON contract sources..."
for name in ai_reasoner.py test_ai_reasoner.py check_model_schema.py; do
  curl -fsSL --retry 2 --connect-timeout 20 --max-time 180 \
    "$BASE/stage15/json-v5/$name" -o "$TMP/$name"
done
curl -fsSL --retry 2 --connect-timeout 20 --max-time 180 \
  "$BASE/stage15/cpu-v4/wait_for_idle.py" -o "$TMP/wait_for_idle.py"
curl -fsSL --retry 2 --connect-timeout 20 --max-time 180 \
  "$BASE/stage06/local/builder-pod.yaml" -o "$TMP/builder.yaml"
python3 -m py_compile "$TMP/ai_reasoner.py" "$TMP/test_ai_reasoner.py" \
  "$TMP/check_model_schema.py" "$TMP/wait_for_idle.py"
sed -i "s/name: aegis-image-builder/name: $BUILDER/g" "$TMP/builder.yaml"
cat > "$TMP/Dockerfile" <<EOF
FROM $EXPECTED_IMAGE
COPY --chown=999:999 ai_reasoner.py /app/ai_reasoner.py
USER 999:999
EOF

echo "Building the new Core image..."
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
  ctr --address /host-containerd.sock -n k8s.io images export /tmp/kalil-json-base.tar "$EXPECTED_IMAGE"
kubectl --request-timeout=10m -n "$NS" exec "$BUILDER" -- \
  docker load -i /tmp/kalil-json-base.tar
kubectl -n "$NS" exec "$BUILDER" -- mkdir -p /workspace
kubectl -n "$NS" cp "$TMP/ai_reasoner.py" "$BUILDER:/workspace/ai_reasoner.py"
kubectl -n "$NS" cp "$TMP/Dockerfile" "$BUILDER:/workspace/Dockerfile"
kubectl --request-timeout=30m -n "$NS" exec "$BUILDER" -- \
  docker build --network=none --pull=false -t "$NEW_IMAGE" /workspace

echo "Running offline JSON contract and transport regression tests..."
kubectl --request-timeout=3m -n "$NS" exec -i "$BUILDER" -- \
  docker run --rm --network=none -i --entrypoint python "$NEW_IMAGE" - \
  < "$TMP/test_ai_reasoner.py"
kubectl --request-timeout=10m -n "$NS" exec "$BUILDER" -- \
  docker save -o /tmp/kalil-json-v5.tar "$NEW_IMAGE"
kubectl --request-timeout=10m -n "$NS" exec "$BUILDER" -- \
  ctr --address /host-containerd.sock -n k8s.io images import /tmp/kalil-json-v5.tar

echo "Keep AI Planner tabs closed until the rollout finishes."
echo "Waiting for existing inference to drain..."
kubectl --request-timeout=17m -n "$NS" exec -i deployment/aegis-core -- python -u - \
  < "$TMP/wait_for_idle.py"
echo "Checking schema support with one benign READY fixture..."
kubectl --request-timeout=3m -n "$NS" exec -i deployment/aegis-core -- python -u - \
  < "$TMP/check_model_schema.py"
echo "Confirming the probe has drained..."
kubectl --request-timeout=17m -n "$NS" exec -i deployment/aegis-core -- python -u - \
  < "$TMP/wait_for_idle.py"

kubectl -n "$NS" get deployment aegis-core -o json > "$TMP/core.json"
validate_core "$TMP/core.json"
python3 - "$TMP" "$BACKUP" "$NEW_IMAGE" <<'PY'
import json, pathlib, sys
tmp, backup = map(pathlib.Path,sys.argv[1:3])
new_image = sys.argv[3]
core = json.loads((tmp/"core.json").read_text())
containers = core["spec"]["template"]["spec"]["containers"]
index = next(i for i,item in enumerate(containers) if item["name"] == "core")
old_image = containers[index]["image"]
patch = [
    {"op":"test","path":"/spec/template/spec/containers/%d/name" % index,"value":"core"},
    {"op":"test","path":"/spec/template/spec/containers/%d/image" % index,"value":old_image},
    {"op":"replace","path":"/spec/template/spec/containers/%d/image" % index,"value":new_image},
]
(tmp/"core-patch.json").write_text(json.dumps(patch))
(backup/"old-image").write_text(old_image+"\n")
(backup/"new-image").write_text(new_image+"\n")
PY

cat > "$BACKUP/ROLLBACK.sh" <<'ROLLBACK'
#!/usr/bin/env bash
# Close AI Planner tabs before a manual rollback.
set -euo pipefail
TASK_BACKUP_DIR=$(cd -- "$(dirname -- "$0")" && pwd)
python3 - "$TASK_BACKUP_DIR" <<'PYROLLBACK'
import json, pathlib, subprocess, sys
backup = pathlib.Path(sys.argv[1])
old_image = (backup/"old-image").read_text().strip()
new_image = (backup/"new-image").read_text().strip()
core = json.loads(subprocess.check_output(
    ["kubectl","-n","kalisec-core","get","deployment","aegis-core","-o","json"]))
containers = core["spec"]["template"]["spec"]["containers"]
index = next(i for i,item in enumerate(containers) if item["name"] == "core")
current = containers[index]["image"]
if current == old_image:
    print("Previous Core image is already selected.")
elif current != new_image:
    sys.exit("Core was changed independently; inspect backup before rollback.")
else:
    patch = [
        {"op":"test","path":"/spec/template/spec/containers/%d/name" % index,"value":"core"},
        {"op":"test","path":"/spec/template/spec/containers/%d/image" % index,"value":new_image},
        {"op":"replace","path":"/spec/template/spec/containers/%d/image" % index,"value":old_image},
    ]
    subprocess.run(["kubectl","-n","kalisec-core","patch","deployment","aegis-core",
                    "--type=json","--patch-file=/dev/stdin"],
                   input=json.dumps(patch).encode(),check=True)
PYROLLBACK
kubectl -n kalisec-core rollout status deployment/aegis-core --timeout=300s
ROLLBACK
chmod 700 "$BACKUP/ROLLBACK.sh"
bash -n "$BACKUP/ROLLBACK.sh"

echo "Applying the strict JSON contract Core image..."
LIVE_CHANGED=1
kubectl -n "$NS" patch deployment aegis-core --type json --patch-file "$TMP/core-patch.json"
kubectl -n "$NS" rollout status deployment/aegis-core --timeout=300s
kubectl -n "$NS" exec deployment/aegis-core -- python -c \
  'import ai_reasoner as a; assert a.OUTPUT_CONTRACT=="fixed-operation-keys-v5"; assert (a.MAX_OPERATIONS,a.MAX_OUTPUT_TOKENS,a.INFERENCE_TIMEOUT_SECONDS)==(2,1200,480); print("Strict draft contract loaded: fixed-operation-keys-v5")'
LIVE_CHANGED=0
echo "Strict JSON contract patch deployed; live assessment persistence still needs verification."
echo "Open one AI Planner tab and start generation once."
echo "Rollback: $BACKUP/ROLLBACK.sh"
