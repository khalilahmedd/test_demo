#!/usr/bin/env bash
# Recover Stage09 from a successful offline image build where Deployment reused
# an existing local image tag and did not recreate its Pod.
set -euo pipefail
NS=kalisec-core
BASE=https://raw.githubusercontent.com/khalilahmedd/test_demo/kali-sec-installers/aegis/stage09
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
curl -fsSL "$BASE/index.html" -o "$TMP/index.html"
BACKUP="${HOME}/aegis-stage09-recover-$(date +%Y%m%d-%H%M%S)"
mkdir -p "$BACKUP"
kubectl -n "$NS" get configmap kalisec-web-html -o jsonpath='{.data.index\.html}' > "$BACKUP/index.html"
test -s "$BACKUP/index.html"
echo "Saved current dashboard in $BACKUP/index.html"
echo "Force restart backend to run already-built local Stage09 code..."
kubectl -n "$NS" rollout restart deployment/aegis-core
kubectl -n "$NS" rollout status deployment/aegis-core --timeout=300s
echo "Confirm the expected endpoints are registered..."
kubectl -n "$NS" exec deployment/aegis-core -- python -c "from app import app; required={'/v1/portal/overview','/v1/applications','/v1/inventory','/v1/knowledge/sources'}; existing={r.path for r in app.routes}; assert required.issubset(existing), required-existing; print('Stage09 advanced API routes registered')"
echo "Switching dashboard from Stage07 to Stage09..."
kubectl -n "$NS" create configmap kalisec-web-html --from-file=index.html="$TMP/index.html" --dry-run=client -o yaml | kubectl apply -f -
kubectl -n "$NS" rollout restart deployment/kalisec-web
kubectl -n "$NS" rollout status deployment/kalisec-web --timeout=300s
echo "Advanced Stage09 dashboard deployed: https://kalisec.ashalholding.com"
echo "To restore Stage07 HTML: kubectl -n $NS create configmap kalisec-web-html --from-file=index.html=$BACKUP/index.html --dry-run=client -o yaml | kubectl apply -f - && kubectl -n $NS rollout restart deployment/kalisec-web"
