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

kubectl -n "$NAMESPACE" wait --for=condition=complete "job/$JOB_NAME" --timeout=180s
kubectl -n "$NAMESPACE" logs "job/$JOB_NAME"
