#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
NS=kalisec-core
kubectl -n "$NS" get secret aegis-core-runtime >/dev/null
kubectl -n "$NS" get secret aegis-local-auth >/dev/null
kubectl -n "$NS" get configmap aegis-pg-ca >/dev/null
kubectl apply -f k8s-local.yaml
kubectl -n "$NS" rollout restart deploy/aegis-core
kubectl -n "$NS" rollout status deploy/aegis-core --timeout=300s
kubectl -n "$NS" get pods -l app=aegis-core -o wide
