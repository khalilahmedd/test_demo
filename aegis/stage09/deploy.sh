#!/usr/bin/env bash
# Stage 09 advanced AEGIS/SEC UI and PostgreSQL inventory.
# Run on Master01 using a cluster-admin shell. No public Internet access from the builder.
set -euo pipefail
NS=kalisec-core
DATA_NS=kalisec-data
ROOT=https://raw.githubusercontent.com/khalilahmedd/test_demo/kali-sec-installers/aegis
BACKUP_DIR="${HOME}/aegis-stage09-rollback-$(date +%Y%m%d-%H%M%S)"
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
mkdir -p "$BACKUP_DIR"
echo "Saving Stage 07 web and API rollback metadata to $BACKUP_DIR"
kubectl -n "$NS" get configmap kalisec-web-html -o jsonpath='{.data.index\.html}' > "$BACKUP_DIR/index.html"
kubectl -n "$NS" get deployment aegis-core -o yaml > "$BACKUP_DIR/aegis-core-deployment.yaml"
kubectl -n "$NS" get deployment kalisec-web -o yaml > "$BACKUP_DIR/kalisec-web-deployment.yaml"
kubectl -n "$NS" get ingress aegis-core -o yaml > "$BACKUP_DIR/ingress.yaml"
OLD_IMAGE=$(kubectl -n "$NS" get deployment aegis-core -o jsonpath='{.spec.template.spec.containers[?(@.name=="core")].image}')
test -s "$BACKUP_DIR/index.html"
printf '%s\n' "$OLD_IMAGE" > "$BACKUP_DIR/previous-core-image.txt"
echo "Previous backend image: $OLD_IMAGE"
echo "Fetching GitHub-published Stage 09 and offline builder..."
curl -fsSL "$ROOT/stage09/index.html" -o "$TMP/index.html"
curl -fsSL "$ROOT/stage09/runtime-grants.sql" -o "$TMP/runtime-grants.sql"
curl -fsSL "$ROOT/stage07/update-session-offline.sh" -o "$TMP/update-session-offline.sh"
echo "Applying narrow Stage 09 database privileges..."
PRIMARY=$(kubectl -n "$DATA_NS" get cluster kalisec-pg -o jsonpath='{.status.currentPrimary}')
test -n "$PRIMARY"
kubectl -n "$DATA_NS" exec -i "$PRIMARY" -c postgres -- \
  psql -U postgres -d kalisec -X -v ON_ERROR_STOP=1 < "$TMP/runtime-grants.sql"

echo "Rebuilding API code from locally cached Python image..."
chmod +x "$TMP/update-session-offline.sh"
"$TMP/update-session-offline.sh"

# Stage07 helper reuses a fixed local image tag. 'set image' may be a no-op
# when the Deployment already references that tag, leaving an old Pod running.
# Force a new Pod after the updated image has been imported into Worker02.
echo "Forcing Core API Pod recreation to load the freshly imported local image..."
kubectl -n "$NS" rollout restart deployment/aegis-core
kubectl -n "$NS" rollout status deployment/aegis-core --timeout=300s
echo "Confirming Core API Pod is running updated Stage09 source..."
kubectl -n "$NS" exec deployment/aegis-core -- \
  python -c "import inspect, app; assert '/v1/portal/overview' in {r.path for r in app.app.routes}, 'Old API source still running'"

echo "Checking API route registration before frontend switch..."
kubectl -n "$NS" exec deployment/aegis-core -- \
  python -c "from app import app; required={'/v1/portal/overview','/v1/applications','/v1/inventory','/v1/knowledge/sources'}; existing={r.path for r in app.routes}; assert required.issubset(existing), required-existing; print('Advanced API routes loaded')"

echo "Publishing advanced portal web UI to existing web ConfigMap..."
kubectl -n "$NS" create configmap kalisec-web-html \
  --from-file=index.html="$TMP/index.html" --dry-run=client -o yaml | kubectl apply -f -
kubectl -n "$NS" rollout restart deployment/kalisec-web
kubectl -n "$NS" rollout status deployment/kalisec-web --timeout=300s
echo "Stage 09 ready at https://kalisec.ashalholding.com"
echo "Rollback backups: $BACKUP_DIR"
cat > "$BACKUP_DIR/ROLLBACK.txt" <<EOF
To restore the saved web UI:
kubectl -n kalisec-core create configmap kalisec-web-html --from-file=index.html=$BACKUP_DIR/index.html --dry-run=client -o yaml | kubectl apply -f -
kubectl -n kalisec-core rollout restart deployment/kalisec-web
kubectl -n kalisec-core rollout status deployment/kalisec-web
To restore the prior API image (available locally on Worker02):
kubectl -n kalisec-core set image deployment/aegis-core core=$OLD_IMAGE
kubectl -n kalisec-core rollout status deployment/aegis-core
Database V002 and narrow grants are non-destructive; do not drop these during UI rollback.
EOF
