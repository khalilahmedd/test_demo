# KALIL/SEC Stage 15 — Private Qwen3-32B inference on Worker01

**Deployment status:** GitHub manifests created. The user has downloaded the official Qwen3 GGUF to Worker01, but llama.cpp server image has **not** yet been imported, and the inference pod has **not** been deployed. No Kubernetes mutation has been performed by the author.

## Verified input from Worker01

- Node: `lts-worker-01.ad.ashalholding.com`; 32 vCPUs, 125 GiB RAM; AVX2, FMA and AVX-512F available.
- Root filesystem: 94 GiB total, 63 GiB free after model download.
- Already downloaded GGUF: `/home/cluster-admin/kalisec-ai-staging/Qwen3-32B-Q4_K_M.gguf`.
- SHA-256: `efd971561896866f0e910cce52761ca77b1b138090c7f15fe284676d57d1f689` (matches official upstream `Qwen/Qwen3-32B-GGUF` artifact).
- The separate `/dev/sdb` 200 GB disk is mounted for PostgreSQL. **Do not modify it.**
- Existing Core API: `localhost/aegis/core:stage14-qwen3-reasoner-v1`, `KALIL_QWEN_ENABLED` disabled until a healthy inference service is confirmed.

## On Worker01 — move verified model into its final read-only location

The model directory was already created by the user. The move below is on the same root filesystem (no duplicate 20 GB copy). Ensure no other process is using the download.

```bash
sudo mkdir -p /var/lib/kali-sec/ai/models
sudo mv /home/cluster-admin/kalisec-ai-staging/Qwen3-32B-Q4_K_M.gguf \
  /var/lib/kali-sec/ai/models/Qwen3-32B-Q4_K_M.gguf
sudo chmod 755 /var/lib/kali-sec/ai /var/lib/kali-sec/ai/models
sudo chmod 644 /var/lib/kali-sec/ai/models/Qwen3-32B-Q4_K_M.gguf
echo 'efd971561896866f0e910cce52761ca77b1b138090c7f15fe284676d57d1f689  /var/lib/kali-sec/ai/models/Qwen3-32B-Q4_K_M.gguf' | sudo sha256sum -c -
sudo df -h /var/lib/kali-sec/ai/models
```

Directory access must allow the container's unprivileged UID=10001 to traverse parents, while restricting modification. Check **SELinux** labels and AVC denials before any policy change. Do **not** disable SELinux. Where proper tooling and a policy have been approved, label this *AI-only* host path for containers instead of altering the PostgreSQL mount.

## On Worker01 — import official CPU llama.cpp image

The official upstream docs identify `ghcr.io/ggml-org/llama.cpp:server` as the AMD64 `llama-server` container.

```bash
sudo /var/lib/rancher/rke2/bin/ctr \
  --address /run/k3s/containerd/containerd.sock \
  --namespace k8s.io images pull --platform linux/amd64 \
  ghcr.io/ggml-org/llama.cpp:server

sudo /var/lib/rancher/rke2/bin/ctr \
  --address /run/k3s/containerd/containerd.sock \
  --namespace k8s.io images list | grep 'ghcr.io/ggml-org/llama.cpp:server'
```

If the corporate proxy prevents containerd image pulls, use a separately approved connected machine to download the official image, scan/pin its registry digest, export an OCI archive and import it into Worker01 containerd. Do not bypass TLS verification. **Pin the image by immutable digest for production**; the `:server` tag is used here only for first startup validation. The pod sets `imagePullPolicy: Never` so Kubernetes cannot silently download another tag.

Optional preflight script from this directory:

```bash
chmod +x verify-worker01.sh
./verify-worker01.sh
```

## On Master01 — deploy only after image and model verification

```bash
curl -fL \
  https://raw.githubusercontent.com/khalilahmedd/test_demo/kali-sec-installers/aegis/stage15/qwen3-inference.yaml \
  -o qwen3-inference.yaml
kubectl apply --dry-run=server -f qwen3-inference.yaml
kubectl apply -f qwen3-inference.yaml
kubectl -n kalisec-ai rollout status deployment/qwen3-inference --timeout=1200s
kubectl -n kalisec-ai get pods -o wide
kubectl -n kalisec-ai get endpoints qwen3-inference
kubectl -n kalisec-ai logs deployment/qwen3-inference --tail=80
```

This creates only the inference Deployment, ClusterIP Service and a namespace-level ingress policy targeting its pod. CPU request 16 / limit 24, RAM request 40 GiB / limit 64 GiB, context 8192, parallel 1, 20 llama.cpp threads. Worker01 is fixed by `nodeSelector`. The model directory mounts read-only, the container uses a non-root UID, no service account token, a read-only root filesystem and a temporary emptyDir. This is a **single-node non-HA proof of serving**, not the finished production deployment.

The `NetworkPolicy` permits inbound TCP 8080 only from the `kalisec-core` namespace. RKE2 Canal enforcement needs to be checked in a connectivity test. There is no external LoadBalancer or Ingress.

## On Master01 — test inference from the existing Core Pod

Only after the inference Deployment is Ready:

```bash
kubectl -n kalisec-core exec deployment/aegis-core -- python -c '
import json,urllib.request
url="http://qwen3-inference.kalisec-ai.svc.cluster.local:8080"
with urllib.request.urlopen(url+"/health",timeout=20) as r:
    print("health:",r.status,r.read(500).decode())
req=urllib.request.Request(
 url+"/v1/chat/completions",
 data=json.dumps({"model":"Qwen3-32B","messages":[
   {"role":"user","content":"Respond with the word READY."}
 ],"max_tokens":32,"stream":False}).encode(),
 headers={"Content-Type":"application/json"})
with urllib.request.urlopen(req,timeout=300) as r:
    print("chat:",r.status,r.read(3000).decode())
'
```

If Core uses proxy environment variables, unset proxy variables for this private request. If the model returns a different alias or fails structured output, check `GET /v1/models` from Core, and match `KALIL_QWEN_MODEL`. Observe `kubectl logs` and memory usage; CPU inference may take some time.

## Finally — explicitly enable Stage14 Qwen3 integration

Only after the private health/chat test passes:

```bash
kubectl -n kalisec-core set env deployment/aegis-core \
  KALIL_QWEN_ENABLED=true \
  KALIL_QWEN_URL=http://qwen3-inference.kalisec-ai.svc.cluster.local:8080 \
  KALIL_QWEN_MODEL=Qwen3-32B
kubectl -n kalisec-core rollout status deployment/aegis-core
```

Open KALIL/SEC → AI Planner → Generate with Qwen3. The model proposes JSON *candidate* scenarios; no target request execution is enabled.

## Operational caveats

1. Model weights must not be downloaded a second time onto the already space-constrained root filesystem.
2. AI path is a hostPath: single-node, non-HA and tied to Worker01; do not use this as the final enterprise HA storage pattern.
3. Image tag must be pinned to a verified SHA-256 digest prior to broader production rollout; perform vulnerability scanning and provenance review.
4. The current inference Service has no authentication/mTLS termination. It is private and restricted by Kubernetes policy but must be secured with a dedicated authenticated gateway prior to multi-tenant production use.
5. Do not disable SELinux or change PostgreSQL ownership/mount points. If permission errors occur, use SELinux audit logs and approved file-context adjustments.
6. Model reasoning can be slow on CPU; run a bounded benchmark before increasing context or concurrency.
7. Stage14 Qwen3 prompts are grounded only in imported operation metadata, not yet full parameter schemas or RAG knowledge; do not mistake generated suggestions for confirmed findings.
8. Model image import may fail behind corporate proxy; handle that as an image-supply-chain issue, not a reason to weaken TLS.
