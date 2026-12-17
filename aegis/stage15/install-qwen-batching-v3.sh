#!/usr/bin/env bash
# KALIL/SEC: Qwen3 bounded batch planning hotfix.
# Changes only Core image and the app.js key in the existing web ConfigMap.
# Preserves PostgreSQL, model workload, assessments and Ingress.
set -euo pipefail
NS=kalisec-core
BUILDER=kalil-qwen-batch-builder
NEW_IMAGE=localhost/aegis/core:stage14-qwen3-batching-v3
BASE=https://raw.githubusercontent.com/khalilahmedd/test_demo/kali-sec-installers/aegis
TMP=$(mktemp -d)
BACKUP="$HOME/kalil-qwen-batching-backup-$(date +%Y%m%d-%H%M%S)"
CREATED=0
OLD_IMAGE=$(kubectl -n "$NS" get deployment aegis-core -o jsonpath='{.spec.template.spec.containers[?(@.name=="core")].image}')
case "$OLD_IMAGE" in
  localhost/aegis/core:stage14-qwen3-reasoner-v1|localhost/aegis/core:stage14-qwen3-json-hotfix-v2) ;;
  *) echo "Unknown Core version: $OLD_IMAGE. Refusing deployment." >&2; exit 1;;
esac
cleanup(){
  if [[ "$CREATED" = 1 ]]; then
    kubectl -n "$NS" delete pod "$BUILDER" --ignore-not-found --wait=false >/dev/null 2>&1 || true
  fi
  rm -rf "$TMP"
}
trap cleanup EXIT
mkdir -p "$BACKUP"
kubectl -n "$NS" get configmap kalisec-web-html -o yaml > "$BACKUP/previous-web.yaml"
kubectl -n "$NS" get deployment aegis-core -o yaml > "$BACKUP/previous-core.yaml"
printf '%s\n' "$OLD_IMAGE" > "$BACKUP/old-image"
echo "Fetching code from GitHub..."
curl -fsSL "$BASE/stage14/ai_reasoner.py" -o "$TMP/ai_reasoner.py"
curl -fsSL "$BASE/stage14/app.js" -o "$TMP/app.js"
python3 -m py_compile "$TMP/ai_reasoner.py"
python3 - "$TMP/ai_reasoner.py" "$TMP/app.js" <<'PY'
import pathlib,sys
source=pathlib.Path(sys.argv[1]).read_text()
script=pathlib.Path(sys.argv[2]).read_text()
assert "MAX_ASSESSMENT_OPERATIONS = 240" in source
assert "next_offset" in source and "offset:int=Query(" in source
assert '"enable_thinking":False' in source
assert "result.next_offset" in script and "while(true)" in script
print("Preflight: Qwen3 batching and non-thinking JSON verified")
PY
if command -v node >/dev/null 2>&1; then node --check "$TMP/app.js"; fi
if kubectl -n "$NS" get pod "$BUILDER" >/dev/null 2>&1; then
  echo "Builder pod exists: $BUILDER" >&2; exit 1
fi
cat > "$TMP/Dockerfile" <<EOF
FROM $OLD_IMAGE
COPY --chown=999:999 ai_reasoner.py /app/ai_reasoner.py
USER 999:999
EOF
curl -fsSL "$BASE/stage06/local/builder-pod.yaml" -o "$TMP/builder.yaml"
sed -i "s/name: aegis-image-builder/name: $BUILDER/g" "$TMP/builder.yaml"
kubectl -n "$NS" apply -f "$TMP/builder.yaml"
CREATED=1
kubectl -n "$NS" wait --for=condition=Ready "pod/$BUILDER" --timeout=240s
for i in $(seq 1 40); do
  if kubectl -n "$NS" exec "$BUILDER" -- docker info >/dev/null 2>&1; then break; fi
  sleep 3
done
kubectl -n "$NS" exec "$BUILDER" -- docker info >/dev/null
kubectl --request-timeout=10m -n "$NS" exec "$BUILDER" -- \
  ctr --address /host-containerd.sock -n k8s.io images export /tmp/kalil-batch-base.tar "$OLD_IMAGE"
kubectl --request-timeout=10m -n "$NS" exec "$BUILDER" -- docker load -i /tmp/kalil-batch-base.tar
kubectl -n "$NS" exec "$BUILDER" -- mkdir -p /workspace
kubectl -n "$NS" cp "$TMP/ai_reasoner.py" "$BUILDER:/workspace/ai_reasoner.py"
kubectl -n "$NS" cp "$TMP/Dockerfile" "$BUILDER:/workspace/Dockerfile"
kubectl --request-timeout=30m -n "$NS" exec "$BUILDER" -- \
  docker build --network=none --pull=false -t "$NEW_IMAGE" /workspace
kubectl --request-timeout=10m -n "$NS" exec "$BUILDER" -- sh -ec \
  'docker save -o /tmp/kalil-batch-v3.tar localhost/aegis/core:stage14-qwen3-batching-v3 && ctr --address /host-containerd.sock -n k8s.io images import /tmp/kalil-batch-v3.tar'
echo "Updating Core backend..."
kubectl -n "$NS" set image deployment/aegis-core core="$NEW_IMAGE"
rollback(){
  echo "Restoring previous Core and web configuration..." >&2
  kubectl -n "$NS" set image deployment/aegis-core core="$OLD_IMAGE" || true
  kubectl -n "$NS" rollout status deployment/aegis-core --timeout=300s || true
  kubectl -n "$NS" apply -f "$BACKUP/previous-web.yaml" || true
  kubectl -n "$NS" rollout restart deployment/kalisec-web || true
  kubectl -n "$NS" rollout status deployment/kalisec-web --timeout=300s || true
}
if ! kubectl -n "$NS" rollout status deployment/aegis-core --timeout=300s; then
  rollback; exit 1
fi
if ! kubectl -n "$NS" exec deployment/aegis-core -- python -c \
 'import inspect,ai_reasoner; s=inspect.getsource(ai_reasoner.create_ai_plan) if hasattr(ai_reasoner,"create_ai_plan") else inspect.getsource(ai_reasoner.install_ai); assert "next_offset" in s; print("AI batch API present")'; then
  rollback; exit 1
fi
echo "Updating only the app.js key of the existing web ConfigMap..."
python3 - "$TMP/app.js" "$TMP/web-patch.json" <<'PY'
import json,pathlib,sys
source=pathlib.Path(sys.argv[1]).read_text()
pathlib.Path(sys.argv[2]).write_text(json.dumps({"data":{"app.js":source}}))
PY
if ! kubectl -n "$NS" patch configmap kalisec-web-html --type merge --patch-file "$TMP/web-patch.json"; then
  rollback; exit 1
fi
kubectl -n "$NS" rollout restart deployment/kalisec-web
if ! kubectl -n "$NS" rollout status deployment/kalisec-web --timeout=300s; then
  rollback; exit 1
fi
cat > "$BACKUP/ROLLBACK.sh" <<EOF
#!/usr/bin/env bash
set -euo pipefail
kubectl -n kalisec-core set image deployment/aegis-core core="$OLD_IMAGE"
kubectl -n kalisec-core rollout status deployment/aegis-core --timeout=300s
kubectl -n kalisec-core apply -f "$BACKUP/previous-web.yaml"
kubectl -n kalisec-core rollout restart deployment/kalisec-web
kubectl -n kalisec-core rollout status deployment/kalisec-web --timeout=300s
EOF
chmod +x "$BACKUP/ROLLBACK.sh"
echo "Batching fix deployed. No database or model changes."
echo "Rollback: $BACKUP/ROLLBACK.sh"
