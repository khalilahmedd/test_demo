#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
NS=kalisec-core
POD=aegis-image-builder
IMAGE=localhost/aegis/core:stage06-local
kubectl -n "$NS" apply -f local/builder-pod.yaml
kubectl -n "$NS" wait --for=condition=Ready "pod/$POD" --timeout=300s
for i in $(seq 1 30); do
  if kubectl -n "$NS" exec "$POD" -- docker info >/dev/null 2>&1; then break; fi
  sleep 3
done
kubectl -n "$NS" exec "$POD" -- docker info >/dev/null
kubectl -n "$NS" exec "$POD" -- mkdir -p /workspace
kubectl -n "$NS" cp app.py "$POD:/workspace/app.py"
kubectl -n "$NS" cp requirements.txt "$POD:/workspace/requirements.txt"
kubectl -n "$NS" cp Dockerfile "$POD:/workspace/Dockerfile"
kubectl --request-timeout=30m -n "$NS" exec "$POD" -- sh -ec '
  docker build -t localhost/aegis/core:stage06-local /workspace
  docker save -o /tmp/aegis-core.tar localhost/aegis/core:stage06-local
  ctr --address /host-containerd.sock --namespace k8s.io images import /tmp/aegis-core.tar
  ctr --address /host-containerd.sock --namespace k8s.io images list | grep -F localhost/aegis/core:stage06-local
'
kubectl -n "$NS" delete pod "$POD" --wait=false
echo "Image imported into containerd on Worker 02. No registry was used."
