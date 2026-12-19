# KALIL CPU models — install directly from GitHub

Prepared 19 December 2026, Africa/Cairo.

No browser upload, SCP, Git clone or Python virtual environment is required. Both servers download the small deployment package directly from GitHub. Model weights are then downloaded on the worker. The existing Qwen3-32B model is retained.

The bootstrap is download-only. Kubernetes deployment happens only when the explicit `cluster.py install` command is run on Master01.

## Release identity

- Source commit: `d232c9277dd47e4f3f6924f68ae8ce52cef68f52`.
- Package ZIP SHA-256: `cd9cadfd5402a9dee0c9842dcd2a2b0a165575b0ac063fa00a2e5ce1845c55e3`.
- Bootstrap commit: `50e248b0ebcb51dce4737d28b8bd8ed03f8afd53`.
- Bootstrap SHA-256: `49b8351bbfd2e73ee32ebef36a108624ebf4fcfc1d2c8cb89b98d86f472422bf`.
- Deployment code validation: 55 local tests passed. Bootstrap checks and public download validation are recorded separately in the release notes.
- Actual cluster startup, numerical inference and representative performance remain to be checked on the target worker.

## 1. Master01: download and perform the read-only preflight

Run this entire block on **LTS-Master-01**:

```bash
(
set -euo pipefail
cd "$HOME"

curl -fL --retry 3 --connect-timeout 15 --max-time 120 \
  https://raw.githubusercontent.com/khalilahmedd/test_demo/50e248b0ebcb51dce4737d28b8bd8ed03f8afd53/aegis/cpu-models-v1/download-from-github.sh \
  -o get-kalisec-cpu-models-v1.sh

printf '%s  %s\n' \
  '49b8351bbfd2e73ee32ebef36a108624ebf4fcfc1d2c8cb89b98d86f472422bf' \
  'get-kalisec-cpu-models-v1.sh' | sha256sum -c -

bash ./get-kalisec-cpu-models-v1.sh

cd "$HOME/kalisec-cpu-models-v1"
sha256sum -c SHA256SUMS
python3 cluster.py preflight --plan cpu-plan.json
)
```

The final output should identify the model node, current capacity and **Download destination on that worker**. This step does not create Kubernetes resources.

The next worker commands assume preflight identifies Worker01 and this directory:

```text
/var/lib/kali-sec/ai/models/kalisec-cpu-v1
```

If preflight prints another node/path or stops with an error, use that actual result before proceeding. Do not create an unrelated model directory merely to make a command pass. The existing PostgreSQL disk is not the model-download destination.

## 2. Worker01: download the same small deployment package

Switch to **LTS-Worker-01**, identified by preflight, and run:

```bash
(
set -euo pipefail
cd "$HOME"

curl -fL --retry 3 --connect-timeout 15 --max-time 120 \
  https://raw.githubusercontent.com/khalilahmedd/test_demo/50e248b0ebcb51dce4737d28b8bd8ed03f8afd53/aegis/cpu-models-v1/download-from-github.sh \
  -o get-kalisec-cpu-models-v1.sh

printf '%s  %s\n' \
  '49b8351bbfd2e73ee32ebef36a108624ebf4fcfc1d2c8cb89b98d86f472422bf' \
  'get-kalisec-cpu-models-v1.sh' | sha256sum -c -

bash ./get-kalisec-cpu-models-v1.sh

cd "$HOME/kalisec-cpu-models-v1"
sha256sum -c SHA256SUMS
)
```

The bootstrap creates `$HOME/kalisec-cpu-models-v1`. Repeating it accepts unchanged package files and retains generated plan/state files. A changed packaged file is reported instead of overwritten.

## 3. Worker01: inspect AI storage, then download the four new models

First inspect the existing model filesystem:

```bash
findmnt -T /var/lib/kali-sec/ai/models
df -hT /var/lib/kali-sec/ai/models
```

For the path confirmed above, start the resumable download:

```bash
(
set -euo pipefail
cd "$HOME/kalisec-cpu-models-v1"

sudo python3 download_models.py \
  --destination /var/lib/kali-sec/ai/models/kalisec-cpu-v1
)
```

The five additional files total approximately **25.45 GB**: coder, vision, its projector, embedding and reranker. The existing Qwen3-32B file is not downloaded again. The downloader checks free space, requires an additional 8 GiB reserve, and validates each final size and SHA-256.

At a historical rate near 1 MB/s, the download may take roughly seven hours. Keep the terminal session available. If disconnected, run the same command again; verified files are reused and matching partial files resume. A hash mismatch or different existing file is retained for inspection rather than overwritten.

## 4. Worker01: pull the pinned CPU runtime into RKE2

This uses the RKE2 containerd path/socket previously used on this worker:

```bash
(
set -euo pipefail
cd "$HOME/kalisec-cpu-models-v1"

TASK_LLAMA_IMAGE=$(python3 - <<'PY'
import json
from pathlib import Path
manifest = json.loads(Path('artifacts/models.json').read_text())
print(manifest['runtime']['image'])
PY
)

sudo /var/lib/rancher/rke2/bin/ctr \
  --address /run/k3s/containerd/containerd.sock \
  --namespace k8s.io \
  images pull --platform linux/amd64 \
  "$TASK_LLAMA_IMAGE"
)
```

This downloads one pinned CPU image used by all four additions. No GPU driver or Python inference environment is installed on the host.

## 5. Master01: install the new model services

Return to **LTS-Master-01**. Pause new planner/model submissions during rollout and acceptance. An already-running request is not cancelled by closing its browser tab.

```bash
(
set -euo pipefail
cd "$HOME/kalisec-cpu-models-v1"

python3 cluster.py install \
  --plan cpu-plan.json \
  --state cpu-install-state.json \
  --endpoints model-endpoints.json
)
```

The installer rechecks current capacity and the saved deployment/storage identities. It creates the four additions sequentially: embedding, reranker, coder, vision. Their combined requests are 8 CPU and 38 GiB memory, with 56 GiB combined memory limits. These are initial budgets, not benchmark results.

It creates separate private ClusterIP Services, tokenless service identity, an inference authentication Secret and a policy scoped to the new model pods. Existing Core, portal, Qwen3-32B and PostgreSQL workloads are not patched.

If the command stops, retain `cpu-install-state.json`. Resume by repeating this **install** command after resolving the reported condition. Do not rerun preflight over a partially created installation or delete its state. If the original Core/model configuration changed before any resources were created, a fresh preflight can capture the new starting state.

## 6. Master01: verify real inference

Once all four new Deployments are Ready:

```bash
(
set -euo pipefail
cd "$HOME/kalisec-cpu-models-v1"
python3 verify_models.py
)
```

The verifier checks baseline health/idleness, each new model identity and authentication, and then sends one harmless fictional-data request to each model. It checks normalized embedding dimensions, relevant passage ordering, a tiny code example and the colour of a generated test image.

It prints validation facts and elapsed time. It does not print the Secret or generated response bodies. Failed inference requests are not automatically retried.

An idle observation is not a global work lock. Avoid starting additional planner jobs while this check runs. If it reports that the existing model is busy, let the existing request finish before rerunning acceptance.

## 7. Master01: collect deployment and resource status

```bash
kubectl -n kalisec-ai get pods -o wide

kubectl -n kalisec-ai top pods --containers

kubectl top nodes
```

Expected new Deployment names:

```text
qwen3-embedding-cpu
qwen3-reranker-cpu
qwen3-coder-cpu
qwen3-vision-cpu
```

Keep the verifier output and resource readings for the next integration step. Successful model service checks do not establish that the KALIL UI now routes PDF, code or image tasks to the new services. Those feature adapters and shared job handling remain separate work; GPU capacity is a later performance enhancement.

## Troubleshooting and rollback

If one new Deployment does not start, inspect that specific resource, for example:

```bash
kubectl -n kalisec-ai describe deployment qwen3-coder-cpu

kubectl -n kalisec-ai get pods -o wide

kubectl -n kalisec-ai logs deployment/qwen3-coder-cpu \
  -c llama-server --tail=80
```

If it has not reached the main container, inspect its Pod events and `check-model-files` init-container output. Do not disable SELinux or existing policies to force a start; use the specific error to identify the unmet condition.

To remove only the unchanged resources owned by this CPU installation, run on Master01:

```bash
cd "$HOME/kalisec-cpu-models-v1"
python3 cluster.py rollback --state cpu-install-state.json
```

Rollback preserves model files, existing Qwen/Core/web/database resources, namespace and storage. It stops for independent configuration changes rather than deleting resources it can no longer verify.
