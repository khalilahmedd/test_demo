#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
NS=kalisec-data
kubectl -n "$NS" get secret kalisec-db-app-auth >/dev/null
kubectl -n "$NS" create configmap aegis-db-migration-v002 \
  --from-file=V002__advanced_portal.sql --dry-run=client -o yaml | kubectl apply -f -
kubectl -n "$NS" get job aegis-db-migrate-v002 >/dev/null 2>&1 && {
 echo "V002 Job already exists; inspect it instead of blindly retrying."
 kubectl -n "$NS" get job aegis-db-migrate-v002
 exit 1
}
kubectl apply -f migration-job.yaml
if ! kubectl -n "$NS" wait --for=condition=complete job/aegis-db-migrate-v002 --timeout=300s; then
 kubectl -n "$NS" get pods -l job-name=aegis-db-migrate-v002 -o wide || true
 kubectl -n "$NS" logs job/aegis-db-migrate-v002 --all-containers=true --tail=100 || true
 exit 1
fi
kubectl -n "$NS" logs job/aegis-db-migrate-v002 --all-containers=true --tail=100
