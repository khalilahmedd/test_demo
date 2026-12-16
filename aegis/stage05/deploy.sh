#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

NAMESPACE="${NAMESPACE:-kalisec-data}"
DB_AUTH_SECRET="${DB_AUTH_SECRET:-kalisec-db-app-auth}"
JOB_NAME="aegis-db-migrate-v001"

kubectl -n "$NAMESPACE" get secret "$DB_AUTH_SECRET" >/dev/null

kubectl -n "$NAMESPACE" create configmap aegis-db-migration-v001 \
  --from-file=V001__foundation.sql --dry-run=client -o yaml | kubectl apply -f -

sed "s/name: kalisec-db-app-auth/name: $DB_AUTH_SECRET/g" migration-job.yaml | kubectl apply -f -

if ! kubectl -n "$NAMESPACE" wait --for=condition=complete "job/$JOB_NAME" --timeout=300s; then
  echo "Migration did not complete. Latest pod state and logs:"
  kubectl -n "$NAMESPACE" get pods -l "job-name=$JOB_NAME" -o wide || true
  kubectl -n "$NAMESPACE" logs "job/$JOB_NAME" --all-containers=true --tail=100 || true
  exit 1
fi
kubectl -n "$NAMESPACE" logs "job/$JOB_NAME"
