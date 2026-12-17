#!/usr/bin/env bash
# KALIL/SEC Stage15 — narrowly scoped Qwen3 JSON hotfix for deployed Stage14.
# Only replaces ai_reasoner.py in the Core image. No DB, web ConfigMap,
# Ingress, AI model Pod, or PostgreSQL changes.
set -euo pipefail
NS=kalisec-core
DEPLOY=aegis-core
BUILDER=kalil-qwen-json-hotfix-builder
OLD_IMAGE=localhost/aegis/core:stage14-qwen3-reasoner-v1
NEW_IMAGE=localhost/aegis/core:stage14-qwen3-json-hotfix-v2
BASE=https://raw.githubusercontent.com/khalilahmedd/test_demo/kali-sec-installers/aegis
TMP=$(mktemp -d)
CREATED=0
cleanup() {
  if [[ "$CREATED" == 1 ]]; then
    kubectl -n "$NS" delete pod "$BUILDER" --ignore-not-found --wait=false >/dev/null 2>&1 || true
  fi
  rm -rf "$TMP"
}
trap cleanup EXIT
CURRENT=$(kubectl -n "$NS" get deployment "$DEPLOY" -o jsonpath='{.spec.template.spec.containers[?(@.name=="core")].image}')
if [[ "$CURRENT" != "$OLD_IMAGE" ]]; then
  echo "Refusing hotfix: expected $OLD_IMAGE, found $CURRENT" >&2
  exit 1
fi
kubectl -n "$NS" rollout status "deployment/$DEPLOY" --timeout=120s
kubectl -n "$NS" get pod "$BUILDER" >/dev/null 2>&1 && {
  echo "Existing builder pod: $BUILDER; inspect before rerun" >&2; exit 1;
}
echo "Downloading verified GitHub hotfix module..."
curl -fsSL "$BASE/stage14/ai_reasoner.py" -o "$TMP/ai_reasoner.py"
python3 -m py_compile "$TMP/ai_reasoner.py"
grep -Fq '"chat_template_kwargs":{"enable_thinking":False}' "$TMP/ai_reasoner.py" || {
  echo "Hotfix source lacks non-thinking JSON request configuration" >&2;exit 1;
}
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
  ctr --address /host-containerd.sock -n k8s.io images export /tmp/kalil-qwen-base.tar "$OLD_IMAGE"
kubectl --request-timeout=10m -n "$NS" exec "$BUILDER" -- docker load -i /tmp/kalil-qwen-base.tar
kubectl -n "$NS" exec "$BUILDER" -- mkdir -p /workspace
kubectl -n "$NS" cp "$TMP/ai_reasoner.py" "$BUILDER:/workspace/ai_reasoner.py"
kubectl -n "$NS" cp "$TMP/Dockerfile" "$BUILDER:/workspace/Dockerfile"
kubectl --request-timeout=30m -n "$NS" exec "$BUILDER" -- \
  docker build --network=none --pull=false -t "$NEW_IMAGE" /workspace
kubectl --request-timeout=10m -n "$NS" exec "$BUILDER" -- sh -ec \
  'docker save -o /tmp/kalil-qwen-hotfix.tar localhost/aegis/core:stage14-qwen3-json-hotfix-v2 && ctr --address /host-containerd.sock -n k8s.io images import /tmp/kalil-qwen-hotfix.tar'
echo "Updating only the Core image..."
kubectl -n "$NS" set image "deployment/$DEPLOY" core="$NEW_IMAGE"
if ! kubectl -n "$NS" rollout status "deployment/$DEPLOY" --timeout=300s; then
  echo "Rollout failed. Restoring previous image..." >&2
  kubectl -n "$NS" set image "deployment/$DEPLOY" core="$OLD_IMAGE"
  kubectl -n "$NS" rollout status "deployment/$DEPLOY" --timeout=300s || true
  exit 1
fi
if ! kubectl -n "$NS" exec "deployment/$DEPLOY" -- python -c \
 'import inspect,ai_reasoner; src=inspect.getsource(ai_reasoner._call_qwen); assert "enable_thinking" in src and "False" in src; print("Qwen JSON hotfix module loaded")'; then
  echo "Verification failed, rolling back." >&2
  kubectl -n "$NS" set image "deployment/$DEPLOY" core="$OLD_IMAGE"
  kubectl -n "$NS" rollout status "deployment/$DEPLOY" --timeout=300s || true
  exit 1
fi
echo "KALIL/SEC Qwen3 structured JSON hotfix applied successfully."
echo "Rollback command: kubectl -n $NS set image deployment/$DEPLOY core=$OLD_IMAGE"
echo "No model, web UI, DB, or Ingress changes made."
