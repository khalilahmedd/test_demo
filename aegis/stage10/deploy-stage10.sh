#!/usr/bin/env bash
# KALIL/SEC Stage 10: original v0.2 frontend + PostgreSQL compatibility API.
# Execute on Master01 in extracted package directory; no SQLite and no Docker Hub.
set -euo pipefail
cd "$(dirname "$0")"
NS=kalisec-core
DATA_NS=kalisec-data
BUILDER=kalil-stage10-image-builder
BASE_IMAGE=localhost/aegis/core:stage06-local
NEW_IMAGE=localhost/aegis/core:stage10-blueprint-pg-v1
REPO=https://raw.githubusercontent.com/khalilahmedd/test_demo/kali-sec-installers/aegis
BK="$HOME/kalil-stage10-rollback-$(date +%Y%m%d-%H%M%S)"
TMP=$(mktemp -d)
CREATED_BUILDER=0
cleanup(){
 if [[ "$CREATED_BUILDER" == 1 ]]; then
  kubectl -n "$NS" delete pod "$BUILDER" --ignore-not-found=true --wait=false >/dev/null 2>&1 || true
 fi
 rm -rf "$TMP"
}
trap cleanup EXIT
mkdir -p "$BK"
echo "Backing up currently running Stage09 configuration: $BK"
kubectl -n "$NS" get cm kalisec-web-html -o yaml > "$BK/web-configmap.yaml"
kubectl -n "$NS" get deploy aegis-core -o yaml > "$BK/core-deployment.yaml"
kubectl -n "$NS" get ingress aegis-core -o yaml > "$BK/ingress.yaml"
OLD_IMAGE=$(kubectl -n "$NS" get deploy aegis-core -o jsonpath='{.spec.template.spec.containers[?(@.name=="core")].image}')
cat > "$BK/previous-image" <<< "$OLD_IMAGE"
echo "Checking local source files..."
test -s portal/index.html && test -s portal/styles.css && test -s portal/app.js && test -s compat.py
if kubectl -n "$NS" get pod "$BUILDER" >/dev/null 2>&1; then
 echo "Pod $BUILDER already exists; inspect/delete it manually before running." >&2; exit 1
fi
# Existing database V002 tables remain intact. Only privileges are extended.
PRIMARY=$(kubectl -n "$DATA_NS" get cluster kalisec-pg -o jsonpath='{.status.currentPrimary}')
test -n "$PRIMARY"
kubectl -n "$DATA_NS" exec -i "$PRIMARY" -c postgres -- \
  psql -U postgres -d kalisec -X -v ON_ERROR_STOP=1 < runtime-grants.sql

curl -fsSL "$REPO/stage06/app.py" -o "$TMP/app.py"
printf '\nfrom compat import install as install_blueprint_compat\ninstall_blueprint_compat(app)\nfrom compat import install_import\ninstall_import(app)\n' >> "$TMP/app.py"
cp compat.py "$TMP/compat.py"
cat > "$TMP/Dockerfile" <<EOF
FROM $BASE_IMAGE
COPY --chown=999:999 app.py /app/app.py
COPY --chown=999:999 compat.py /app/compat.py
USER 999:999
EOF
# Existing RKE2 builder manifest with a different Pod name, no external pull.
curl -fsSL "$REPO/stage06/local/builder-pod.yaml" -o "$TMP/builder-pod.yaml"
sed -i "s/name: aegis-image-builder/name: $BUILDER/g" "$TMP/builder-pod.yaml"
kubectl -n "$NS" apply -f "$TMP/builder-pod.yaml"
CREATED_BUILDER=1
kubectl -n "$NS" wait --for=condition=Ready "pod/$BUILDER" --timeout=240s
for i in $(seq 1 40); do
  if kubectl -n "$NS" exec "$BUILDER" -- docker info >/dev/null 2>&1; then break; fi
  sleep 3
done
kubectl -n "$NS" exec "$BUILDER" -- docker info >/dev/null
kubectl --request-timeout=10m -n "$NS" exec "$BUILDER" -- \
  ctr --address /host-containerd.sock -n k8s.io images export /tmp/kalil-base.tar "$BASE_IMAGE"
kubectl --request-timeout=10m -n "$NS" exec "$BUILDER" -- docker load -i /tmp/kalil-base.tar
kubectl -n "$NS" exec "$BUILDER" -- mkdir -p /workspace
kubectl -n "$NS" cp "$TMP/app.py" "$BUILDER:/workspace/app.py"
kubectl -n "$NS" cp "$TMP/compat.py" "$BUILDER:/workspace/compat.py"
kubectl -n "$NS" cp "$TMP/Dockerfile" "$BUILDER:/workspace/Dockerfile"
kubectl --request-timeout=30m -n "$NS" exec "$BUILDER" -- \
  docker build --network=none --pull=false -t "$NEW_IMAGE" /workspace
kubectl --request-timeout=10m -n "$NS" exec "$BUILDER" -- sh -ec \
  'docker save -o /tmp/kalil-stage10.tar localhost/aegis/core:stage10-blueprint-pg-v1 && ctr --address /host-containerd.sock -n k8s.io images import /tmp/kalil-stage10.tar'

# First deploy only backend, verify new routes before modifying user-facing interface.
kubectl -n "$NS" set image deployment/aegis-core core="$NEW_IMAGE"
kubectl -n "$NS" rollout status deployment/aegis-core --timeout=300s
kubectl -n "$NS" exec deployment/aegis-core -- python -c \
 'from app import app; req={"/api/overview","/api/assessments","/api/knowledge"}; paths={r.path for r in app.routes}; assert req.issubset(paths),req-paths; print("Blueprint PostgreSQL API routes loaded")'

echo "Exposing /api/* only through Core API (no Ingress host/TLS change)..."
kubectl -n "$NS" patch ingress aegis-core --type=json -p \
 '[{"op":"add","path":"/spec/rules/0/http/paths/0","value":{"path":"/api","pathType":"Prefix","backend":{"service":{"name":"aegis-core","port":{"number":8080}}}}}]'

kubectl -n "$NS" annotate ingress aegis-core nginx.ingress.kubernetes.io/proxy-body-size="3m" --overwrite
echo "Publishing exact original blueprint assets with KALIL/SEC + PostgreSQL adaptations..."
kubectl -n "$NS" create configmap kalisec-web-html \
 --from-file=index.html=portal/index.html \
 --from-file=styles.css=portal/styles.css \
 --from-file=app.js=portal/app.js \
 --from-file=sample-knowledge-bundle.json=portal/sample-knowledge-bundle.json \
 --dry-run=client -o yaml | kubectl apply -f -
kubectl -n "$NS" rollout restart deployment/kalisec-web
kubectl -n "$NS" rollout status deployment/kalisec-web --timeout=300s
cat > "$BK/ROLLBACK.sh" <<EOF
#!/usr/bin/env bash
set -euo pipefail
kubectl -n kalisec-core set image deployment/aegis-core core="$OLD_IMAGE"
kubectl -n kalisec-core rollout status deployment/aegis-core --timeout=300s
kubectl -n kalisec-core apply -f "$BK/web-configmap.yaml"
kubectl -n kalisec-core apply -f "$BK/ingress.yaml"
kubectl -n kalisec-core rollout restart deployment/kalisec-web
kubectl -n kalisec-core rollout status deployment/kalisec-web --timeout=300s
EOF
chmod +x "$BK/ROLLBACK.sh"
echo "Stage10 deployed: https://kalisec.ashalholding.com"
echo "Rollback: $BK/ROLLBACK.sh"