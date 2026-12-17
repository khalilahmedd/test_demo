#!/usr/bin/env bash
# Stage15 Worker01 model integrity and containerd image preflight.
# Read-only checks: does not pull images or change the node.
set -euo pipefail
GGUF=/var/lib/kali-sec/ai/models/Qwen3-32B-Q4_K_M.gguf
EXPECTED=efd971561896866f0e910cce52761ca77b1b138090c7f15fe284676d57d1f689
CTR=/var/lib/rancher/rke2/bin/ctr
SOCK=/run/k3s/containerd/containerd.sock
echo "Node: $(hostname -f)"
echo "Model:"
sudo test -r "$GGUF" || { echo "Missing model at $GGUF" >&2; exit 1; }
printf '%s  %s\n' "$EXPECTED" "$GGUF" | sudo sha256sum -c -
echo "Storage:"
sudo df -h "$GGUF"
echo "SELinux:"
if command -v getenforce >/dev/null 2>&1; then getenforce; fi
echo "Model security label:"
sudo ls -Z "$GGUF" || true
echo "Containerd images:"
sudo "$CTR" --address "$SOCK" -n k8s.io images list | grep -F 'ghcr.io/ggml-org/llama.cpp:server' || {
  echo "Official llama.cpp server image is not imported into Worker01 containerd." >&2
  exit 1
}
echo "PRECHECK PASS. Do not enable the Core Qwen flag until the Pod is Ready."
