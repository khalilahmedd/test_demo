#!/usr/bin/env bash
set -euo pipefail
# Stage 07 session persistence. Applies backend first, then web frontend.
cd "$(dirname "$0")"
NS=kalisec-core
BASE=https://raw.githubusercontent.com/khalilahmedd/test_demo/kali-sec-installers/aegis
mkdir -p /tmp/aegis-session-update/local
curl -fL "$BASE/stage06/app.py" -o /tmp/aegis-session-update/app.py
curl -fL "$BASE/stage06/Dockerfile" -o /tmp/aegis-session-update/Dockerfile
curl -fL "$BASE/stage06/requirements.txt" -o /tmp/aegis-session-update/requirements.txt
curl -fL "$BASE/stage06/local/builder-pod.yaml" -o /tmp/aegis-session-update/local/builder-pod.yaml
curl -fL "$BASE/stage06/local/build-on-cluster.sh" -o /tmp/aegis-session-update/local/build-on-cluster.sh
curl -fL "$BASE/stage07/index.html" -o /tmp/aegis-session-update/index.html
chmod +x /tmp/aegis-session-update/local/build-on-cluster.sh
kubectl -n "$NS" get secret aegis-local-auth >/dev/null
kubectl -n "$NS" get secret aegis-core-runtime >/dev/null
cd /tmp/aegis-session-update
./local/build-on-cluster.sh
kubectl -n "$NS" rollout restart deployment/aegis-core
kubectl -n "$NS" rollout status deployment/aegis-core --timeout=300s
kubectl -n "$NS" create configmap kalisec-web-html --from-file=index.html --dry-run=client -o yaml | kubectl apply -f -
kubectl -n "$NS" rollout restart deployment/kalisec-web
kubectl -n "$NS" rollout status deployment/kalisec-web --timeout=300s
echo "Session update deployed. Log in once, refresh page, and validate session restoration."
