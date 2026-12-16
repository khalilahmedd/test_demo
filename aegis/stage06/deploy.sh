#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
: "${IMAGE_DIGEST:?Set IMAGE_DIGEST to an approved OCI image reference with @sha256:...}"
: "${OIDC_ISSUER:?Set OIDC_ISSUER}"
: "${OIDC_AUDIENCE:?Set OIDC_AUDIENCE}"
: "${OIDC_JWKS_URL:?Set OIDC_JWKS_URL}"
[[ "$IMAGE_DIGEST" == *@sha256:* ]] || { echo "Image must be digest-pinned"; exit 1; }
kubectl get namespace kalisec-core >/dev/null
kubectl -n kalisec-core get secret aegis-core-runtime >/dev/null
kubectl -n kalisec-core create configmap aegis-core-config \
  --from-literal=OIDC_ISSUER="$OIDC_ISSUER" \
  --from-literal=OIDC_AUDIENCE="$OIDC_AUDIENCE" \
  --from-literal=OIDC_JWKS_URL="$OIDC_JWKS_URL" \
  --dry-run=client -o yaml | kubectl apply -f -
sed "s|REPLACE_WITH_APPROVED_IMAGE_DIGEST|$IMAGE_DIGEST|g" k8s.yaml | kubectl apply -f -
kubectl -n kalisec-core rollout status deployment/aegis-core --timeout=240s
kubectl -n kalisec-core get pods,svc -l app=aegis-core -o wide
