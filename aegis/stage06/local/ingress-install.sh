#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
NS=kalisec-core
HOST="${HOST:-aegis.ashalholding.com}"
: "${INGRESS_CLASS:?Set INGRESS_CLASS=nginx or traefik based on kubectl get ingressclass}"
kubectl get ingressclass "$INGRESS_CLASS" >/dev/null
kubectl -n "$NS" get secret ashal-cert >/dev/null
# Confirm that the TLS certificate actually covers HOST before applying.
CERT_NAMES=$(kubectl -n "$NS" get secret ashal-cert -o jsonpath='{.data.tls\.crt}' | base64 -d | openssl x509 -noout -ext subjectAltName)
echo "$CERT_NAMES"
echo "Ensure this certificate covers $HOST before proceeding."
: "${CERT_HOST_VERIFIED:?Set CERT_HOST_VERIFIED=yes after checking certificate SANs}"
[[ "$CERT_HOST_VERIFIED" == yes ]] || exit 1
sed -e "s/REPLACE_HOST/$HOST/g" -e "s/REPLACE_INGRESS_CLASS/$INGRESS_CLASS/g" ingress-template.yaml |
  kubectl apply -f -
kubectl -n "$NS" get ingress aegis-core
