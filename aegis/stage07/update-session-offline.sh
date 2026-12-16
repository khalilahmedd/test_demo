#!/usr/bin/env bash
# Rebuild the Stage 06 API from its already-imported Worker 02 OCI image.
# Does not pull a Python base image or use a private registry.
set -euo pipefail
NS=kalisec-core
POD=aegis-image-builder
BASE_IMAGE=localhost/aegis/core:stage06-local
NEW_IMAGE=localhost/aegis/core:stage07-session-v1
ROOT=https://raw.githubusercontent.com/khalilahmedd/test_demo/kali-sec-installers/aegis
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
echo "Downloading version-controlled session fix..."
curl -fsSL "$ROOT/stage06/app.py" -o "$TMP/app.py"
curl -fsSL "$ROOT/stage06/local/builder-pod.yaml" -o "$TMP/builder-pod.yaml"
curl -fsSL "$ROOT/stage07/index.html" -o "$TMP/index.html"
cat > "$TMP/Dockerfile" <<EOF
FROM $BASE_IMAGE
COPY --chown=999:999 app.py /app/app.py
USER 999:999
EOF

kubectl -n "$NS" get deploy aegis-core >/dev/null
kubectl -n "$NS" get deploy kalisec-web >/dev/null
if ! kubectl -n "$NS" get pod "$POD" >/dev/null 2>&1; then
  kubectl -n "$NS" apply -f "$TMP/builder-pod.yaml"
fi
kubectl -n "$NS" wait --for=condition=Ready "pod/$POD" --timeout=240s
for i in $(seq 1 40); do
  if kubectl -n "$NS" exec "$POD" -- docker info >/dev/null 2>&1; then break; fi
  sleep 3
done
kubectl -n "$NS" exec "$POD" -- docker info >/dev/null

echo "Exporting the existing Core API image from Worker 02 containerd..."
kubectl --request-timeout=10m -n "$NS" exec "$POD" -- \
  ctr --address /host-containerd.sock --namespace k8s.io images export \
  /tmp/aegis-base.tar "$BASE_IMAGE"
echo "Loading the image into the in-cluster builder..."
kubectl --request-timeout=10m -n "$NS" exec "$POD" -- docker load -i /tmp/aegis-base.tar
kubectl -n "$NS" exec "$POD" -- mkdir -p /workspace
kubectl -n "$NS" cp "$TMP/app.py" "$POD:/workspace/app.py"
kubectl -n "$NS" cp "$TMP/Dockerfile" "$POD:/workspace/Dockerfile"
echo "Building session fix from the existing image (no registry access)..."
kubectl --request-timeout=30m -n "$NS" exec "$POD" -- \
  docker build --pull=false --network=none -t "$NEW_IMAGE" /workspace
echo "Importing patched image into RKE2 containerd..."
kubectl --request-timeout=10m -n "$NS" exec "$POD" -- sh -ec \
  'docker save -o /tmp/aegis-session.tar localhost/aegis/core:stage07-session-v1 && ctr --address /host-containerd.sock --namespace k8s.io images import /tmp/aegis-session.tar'
echo "Updating Core API Deployment..."
kubectl -n "$NS" set image deployment/aegis-core core="$NEW_IMAGE"
# The image tag may already be set: always force Pod recreation so containerd
# loads the freshly imported image, rather than reusing the old running Pod.
kubectl -n "$NS" rollout restart deployment/aegis-core
kubectl -n "$NS" rollout status deployment/aegis-core --timeout=240s

echo "Updating dashboard HTML after backend is Ready..."
kubectl -n "$NS" create configmap kalisec-web-html \
  --from-file=index.html="$TMP/index.html" \
  --dry-run=client -o yaml | kubectl apply -f -
kubectl -n "$NS" rollout restart deployment/kalisec-web
kubectl -n "$NS" rollout status deployment/kalisec-web --timeout=240s

echo "Removing temporary privileged builder..."
kubectl -n "$NS" delete pod "$POD" --ignore-not-found=true --wait=false
echo "Session update deployed. Login once and refresh to verify cookie-based persistence."
