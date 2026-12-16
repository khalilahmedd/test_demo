#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
NS=kalisec-core
: "${OIDC_ISSUER:?Set the real OIDC_ISSUER before deployment}"
: "${OIDC_AUDIENCE:?Set OIDC_AUDIENCE}"
: "${OIDC_JWKS_URL:?Set the real OIDC_JWKS_URL}"
kubectl -n "$NS" get secret aegis-core-runtime >/dev/null
kubectl -n "$NS" create configmap aegis-core-config \
  --from-literal=OIDC_ISSUER="$OIDC_ISSUER" \
  --from-literal=OIDC_AUDIENCE="$OIDC_AUDIENCE" \
  --from-literal=OIDC_JWKS_URL="$OIDC_JWKS_URL" \
  --dry-run=client -o yaml | kubectl apply -f -
kubectl apply -f k8s-local.yaml
kubectl -n "$NS" rollout status deploy/aegis-core --timeout=300s
kubectl -n "$NS" get pods -l app=aegis-core -o wide
