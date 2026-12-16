#!/usr/bin/env bash
# Update project naming/deletion and KALIL/SEC branding on existing Stage09.
# Uses only an image already present on Worker02 (no Docker Hub pull).
set -euo pipefail
NS=kalisec-core
DATA_NS=kalisec-data
BUILDER=aegis-image-builder
BASE=localhost/aegis/core:stage06-local
IMAGE=localhost/aegis/core:stage09-project-controls-v1
ROOT=https://raw.githubusercontent.com/khalilahmedd/test_demo/kali-sec-installers/aegis
TMP=$(mktemp -d)
BACKUP="$HOME/kalisec-project-controls-backup-$(date +%Y%m%d-%H%M%S)"
CREATED_BUILDER=0
mkdir -p "$BACKUP"
cleanup() {
  if [[ "$CREATED_BUILDER" == "1" ]]; then
    kubectl -n "$NS" delete pod "$BUILDER" --ignore-not-found=true --wait=false >/dev/null 2>&1 || true
  fi
  rm -rf "$TMP"
}
trap cleanup EXIT
kubectl -n "$NS" get deployment aegis-core >/dev/null
kubectl -n "$NS" get deployment kalisec-web >/dev/null
echo "Backing up current web and backend deployments..."
kubectl -n "$NS" get cm kalisec-web-html -o jsonpath='{.data.index\.html}' > "$BACKUP/index.html"
kubectl -n "$NS" get deploy aegis-core -o yaml > "$BACKUP/aegis-core-deployment.yaml"
OLD_IMAGE=$(kubectl -n "$NS" get deploy aegis-core -o jsonpath='{.spec.template.spec.containers[?(@.name=="core")].image}')
printf '%s\n' "$OLD_IMAGE" > "$BACKUP/previous-image"
test -s "$BACKUP/index.html"
curl -fsSL "$ROOT/stage06/app.py" -o "$TMP/app.py"
curl -fsSL "$ROOT/stage09/index.html" -o "$TMP/index.html"
curl -fsSL "$ROOT/stage09/runtime-grants.sql" -o "$TMP/runtime-grants.sql"
curl -fsSL "$ROOT/stage06/local/builder-pod.yaml" -o "$TMP/builder-pod.yaml"
echo "Applying DELETE permission for admin-authorized Core API..."
PRIMARY=$(kubectl -n "$DATA_NS" get cluster kalisec-pg -o jsonpath='{.status.currentPrimary}')
test -n "$PRIMARY"
kubectl -n "$DATA_NS" exec -i "$PRIMARY" -c postgres -- psql -U postgres -d kalisec -v ON_ERROR_STOP=1 -X < "$TMP/runtime-grants.sql"
cat > "$TMP/Dockerfile" <<EOF
FROM $BASE
COPY --chown=999:999 app.py /app/app.py
USER 999:999
EOF
echo "Preparing temporary Worker02 offline image builder..."
if kubectl -n "$NS" get pod "$BUILDER" >/dev/null 2>&1; then
  echo "Existing image builder Pod detected; refusing to delete a Pod we did not create." >&2
  exit 1
fi
kubectl -n "$NS" apply -f "$TMP/builder-pod.yaml"
CREATED_BUILDER=1
kubectl -n "$NS" wait --for=condition=Ready "pod/$BUILDER" --timeout=240s
for i in $(seq 1 40); do
  if kubectl -n "$NS" exec "$BUILDER" -- docker info >/dev/null 2>&1; then break; fi
  sleep 3
done
kubectl -n "$NS" exec "$BUILDER" -- docker info >/dev/null
echo "Loading existing $BASE from Worker02 containerd..."
kubectl --request-timeout=10m -n "$NS" exec "$BUILDER" -- \
  ctr --address /host-containerd.sock --namespace k8s.io images export /tmp/kalisec-base.tar "$BASE"
kubectl --request-timeout=10m -n "$NS" exec "$BUILDER" -- docker load -i /tmp/kalisec-base.tar
kubectl -n "$NS" exec "$BUILDER" -- mkdir -p /workspace
kubectl -n "$NS" cp "$TMP/Dockerfile" "$BUILDER:/workspace/Dockerfile"
kubectl -n "$NS" cp "$TMP/app.py" "$BUILDER:/workspace/app.py"
echo "Building new image without registry access..."
kubectl --request-timeout=30m -n "$NS" exec "$BUILDER" -- docker build --pull=false --network=none -t "$IMAGE" /workspace
kubectl --request-timeout=10m -n "$NS" exec "$BUILDER" -- sh -ec \
  'docker save -o /tmp/kalisec-project-controls.tar localhost/aegis/core:stage09-project-controls-v1 && ctr --address /host-containerd.sock --namespace k8s.io images import /tmp/kalisec-project-controls.tar'
echo "Updating backend to uniquely tagged image..."
kubectl -n "$NS" set image deployment/aegis-core core="$IMAGE"
kubectl -n "$NS" rollout status deployment/aegis-core --timeout=300s
kubectl -n "$NS" exec deployment/aegis-core -- python -c \
  "from app import app; r={ (x.path,tuple(sorted(x.methods or ()))) for x in app.routes }; assert any(p=='/v1/projects/{project_id}' and 'DELETE' in m for p,m in r); print('Delete project endpoint available')"
echo "Updating KALIL/SEC portal..."
kubectl -n "$NS" create configmap kalisec-web-html \
  --from-file=index.html="$TMP/index.html" --dry-run=client -o yaml | kubectl apply -f -
kubectl -n "$NS" rollout restart deployment/kalisec-web
kubectl -n "$NS" rollout status deployment/kalisec-web --timeout=300s
cat > "$BACKUP/ROLLBACK.sh" <<EOF
#!/usr/bin/env bash
set -euo pipefail
kubectl -n kalisec-core set image deployment/aegis-core core="$OLD_IMAGE"
kubectl -n kalisec-core rollout status deployment/aegis-core --timeout=300s
kubectl -n kalisec-core create configmap kalisec-web-html --from-file=index.html="$BACKUP/index.html" --dry-run=client -o yaml | kubectl apply -f -
kubectl -n kalisec-core rollout restart deployment/kalisec-web
kubectl -n kalisec-core rollout status deployment/kalisec-web --timeout=300s
EOF
chmod +x "$BACKUP/ROLLBACK.sh"
echo "Success. Open https://kalisec.ashalholding.com and refresh."
echo "Rollback script: $BACKUP/ROLLBACK.sh"
