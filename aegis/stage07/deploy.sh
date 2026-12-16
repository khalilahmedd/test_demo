#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
NS=kalisec-core
kubectl -n "$NS" get deploy aegis-core >/dev/null
kubectl -n "$NS" get secret ashal-cert >/dev/null
kubectl -n "$NS" create configmap kalisec-web-html --from-file=index.html --dry-run=client -o yaml | kubectl apply -f -
kubectl apply -f web.yaml
kubectl -n "$NS" rollout status deploy/kalisec-web --timeout=300s
kubectl -n "$NS" rollout restart deploy/kalisec-web
kubectl -n "$NS" rollout status deploy/kalisec-web --timeout=300s
kubectl apply -f ingress.yaml
kubectl -n "$NS" get deployments,services,ingresses
