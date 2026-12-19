# KALIL CPU model services — additive deployment v1

Prepared 19 December 2026, Africa/Cairo.

This package prepares the four additional agreed models on CPU alongside the existing Qwen3-32B service. GPU capacity is a later performance enhancement. It creates model infrastructure; KALIL's repository settings, workflow canvas, tool adapters, document retrieval, model routing and report features have their own implementation and acceptance status.

**Validation status:** scripts and fictional-response tests were checked locally. No Kubernetes deployment, container/model load or numerical inference was performed in the target cluster while preparing this package. A successful `install` means the new Services are Ready; `verify_models.py` checks individual inference. Representative quality and the actual KALIL feature integrations still need acceptance.

## 1. What is included

| Component | Selected model | Files | Initial CPU limit | Memory request / limit | Context |
| --- | --- | --- | ---: | ---: | ---: |
| Existing general model | Qwen3-32B Q4_K_M | Existing model retained | Existing configuration | Existing configuration | Existing configuration |
| Embedding | Qwen3-Embedding-0.6B Q8_0 | 0.639 GB | 1 | 2 / 4 GiB | 2,048 |
| Reranking | Qwen3-Reranker-0.6B converted Q8_0 | 0.639 GB | 1 | 2 / 4 GiB | 2,048 |
| Coding | Qwen3-Coder-30B-A3B-Instruct Q4_K_M | 17.988 GB | 4 | 24 / 32 GiB | 4,096 |
| Vision | Qwen3-VL-8B-Instruct Q4_K_M plus F16 projector | 6.187 GB combined | 2 | 10 / 16 GiB | 4,096 |

The four additions request **8 CPU and 38 GiB RAM**, with **56 GiB combined memory limits**. These are initial deployment budgets, not measured consumption. They do not change the current Qwen deployment's CPU limit or grant exclusive physical cores. Current scheduling headroom, memory use and filesystem capacity are checked before deployment.

Five additional GGUF files total **25,453,537,952 bytes**, approximately **25.45 GB / 23.71 GiB**. The downloader requires the remaining bytes plus **8 GiB free reserve**. Allow additional space for container images and future report/source data. Check the actual AI filesystem: a 200 GB PostgreSQL disk is not proof of separate AI capacity.

All four additions use one immutable CPU llama.cpp image. Exact image/model revisions, sizes, checksums and provenance are in `artifacts/models.json`; primary references and API details are in `SOURCES.md`. No weights or container layers are included in this ZIP. The two GGML-published conversions are identified separately from Qwen-published GGUF files.

PaddleOCR remains a separately evaluated document-processing candidate. It is not one of these five selected models and is not included here.

## 2. Operating expectations

The previously reported Worker01 has 32 VMware vCPU and about 125 GiB RAM. The historical Qwen3-32B observation showed approximately 3.9 decoded tokens/second at that moment. It is a baseline observation, not a prediction for the new models.

The CPU profile is intended for small, low-concurrency requests and initial evaluation. Each new service has one inference slot. All four can remain loaded if capacity checks pass, but the current application does not yet have a common admission queue across the five models. Avoid submitting heavy generation/image work simultaneously during acceptance. The existing Qwen lock only covers its current callers.

The API clients must bound input, image size, candidate count and output tokens. The server's `--n-predict` is a default, not an application authorization boundary. A single server slot does not establish a bounded global job queue. The application integration must add explicit busy handling, deadlines, cancellation and fairness before broad use.

## 3. Requirements

- On Master01: Python 3.9+ and working `kubectl` administration access to the existing cluster.
- On the model worker: Python 3.9+, permission to write a new directory on the existing AI model filesystem, and outbound HTTPS to the public model download service or an approved offline transfer.
- Existing namespace `kalisec-ai`, Deployment `qwen3-inference`, one stable Ready replica and one `/models` mount. The package discovers its node and storage instead of assuming a new disk device.
- Existing Core Deployment `kalisec-core/aegis-core`, container `core`, with Python available for private smoke checks.
- A currently Ready, schedulable AMD64 node, usable metrics and sufficient requested-resource and memory headroom. The package checks for node pressure and untolerated scheduling taints.
- Existing model storage must be hostPath or a Bound local/hostPath PV. `ReadWriteOncePod` and remote CSI storage need a different transfer design and are deliberately not guessed.
- Existing network policies must permit the intended Core-to-model access. The installer does not rewrite Core's egress policy, namespace Pod Security or existing model policies to force installation.

**No activation of `kalisec-ai-venv` is needed.** These scripts use the Python standard library; model inference runs in containers. The prepared CPU infrastructure does not require the Stage20 image specifically and does not solve or bypass its independent upgrade checks.

## 4. Download directly from GitHub on both hosts

Manual file transfer is not required. Use the immutable `download-from-github.sh` URL and matching checksum in the GitHub release's `GITHUB_INSTALL.md` or the accompanying terminal instructions. Download the script with `curl`, verify its SHA-256, and run it with `bash` on Master01 and on the model worker. No Git client or Python virtual environment is required.

The bootstrap retrieves this small package from a pinned source commit, verifies its archive checksum and every packaged file, and places it in `$HOME/kalisec-cpu-models-v1`. It does not download model weights or run Kubernetes commands. It accepts identical existing package files, refuses changed files, and preserves generated plan/install-state files. A bootstrap download can therefore be repeated without discarding rollback state.

After the bootstrap completes, verify the local package on each host:

```bash
cd "$HOME/kalisec-cpu-models-v1"
sha256sum -c SHA256SUMS
```

Keep the plan and install-state files on Master01; they are created privately and contain no API-key plaintext. Follow the remaining sections in order, using the worker and storage directory printed by preflight.

## 5. Master01 — discover the current deployment

```bash
cd "$HOME/kalisec-cpu-models-v1"
python3 cluster.py preflight --plan cpu-plan.json
```

This step is read-only against Kubernetes. It records the existing Core/model identities, model node, volume, current resource headroom and new-service profile. It prints the **actual worker download directory**. It also checks intended resource names for collisions and identifies current Core egress policies.

Expected directory for the previously reported hostPath is:

```text
/var/lib/kali-sec/ai/models/kalisec-cpu-v1
```

Use the path printed by your preflight. If it differs, use that printed path in the worker commands below. Do not format a disk, repurpose PostgreSQL storage, or disable SELinux/network policies to satisfy this package.

If preflight stops, its error identifies the remaining deployment condition. No existing workload has been changed. The plan file can be inspected locally; it omits deployment environment values and Secret contents.

## 6. Model worker — check storage and download

On the node printed by preflight, first inspect the parent AI model directory. For the expected path:

```bash
findmnt -T /var/lib/kali-sec/ai/models
df -hT /var/lib/kali-sec/ai/models
```

The parent directory must already exist and be the intended AI storage. The downloader creates only its new bundle directory and model subdirectories; it does not provision disks or change parent ownership.

```bash
cd "$HOME/kalisec-cpu-models-v1"
sudo python3 download_models.py \
  --destination /var/lib/kali-sec/ai/models/kalisec-cpu-v1
```

The downloader uses public, immutable model URLs, not an HF token. It verifies every final size and SHA-256, resumes matching partial files and refuses to replace an existing incorrect file. Completed files are readable by the non-root model containers. Only newly created paths have their permissions set; existing model storage permissions are retained.

At the previously observed download rate near 1 MB/s, this additional 25.45 GB may take roughly seven hours. Actual speed can vary. Rerun the same command after a connection interruption; it retains verified files and matching partials.

Optional small-model-first download:

```bash
sudo python3 download_models.py \
  --destination /var/lib/kali-sec/ai/models/kalisec-cpu-v1 \
  --model embedding --model reranker
```

The cluster installer still expects all four models. Finish the default download before installation. To verify an offline-transferred directory or recheck completed files without downloading or writing:

```bash
sudo python3 download_models.py \
  --destination /var/lib/kali-sec/ai/models/kalisec-cpu-v1 \
  --verify-only
```

Keep the exact filenames and directory hierarchy when transferring offline. Registry access for the image is independent of model downloads; an approved internal mirror must preserve the pinned digest and be tested separately.

## 7. Master01 — create the additional services

Pause planner/model submissions during rollout and acceptance. This avoids adding heavy work while the existing Qwen request is running; it does not cancel a request that has already started.

```bash
cd "$HOME/kalisec-cpu-models-v1"
python3 cluster.py install \
  --plan cpu-plan.json \
  --state cpu-install-state.json \
  --endpoints model-endpoints.json
```

The installer rechecks identities, current memory and capacity. It performs server-side validation, then creates only the following resources in `kalisec-ai`:

- ServiceAccount `kalisec-models-cpu`, with token automount disabled and no RBAC grant.
- Immutable Secret `kalisec-models-cpu-auth`, with a randomly generated inference key.
- NetworkPolicy `kalisec-models-cpu-network`, selecting only the new suite: Core-selector ingress on port 8080 and no model-initiated egress. Enforcement depends on the cluster's functioning NetworkPolicy implementation. Matching existing allow policies are rejected rather than silently weakening the intended boundary.
- Four ClusterIP Services: `qwen3-embedding`, `qwen3-reranker`, `qwen3-coder`, `qwen3-vision`.
- Four Deployments with the same names plus `-cpu`, loaded sequentially in that order.

The model mount is read-only. The new pods run as UID/GID 65532, with no added capabilities, no privilege escalation, a read-only root filesystem and a small writable `/tmp`. Each startup checks that its files are readable. Existing storage that is incompatible with those permissions must be fixed through its intended storage policy; the installer does not change host ownership or SELinux mode.

No new Ingress, NodePort, privileged pod or GPU resource is created. The existing Core, portal, Qwen3-32B Deployment/Service and database are not patched.

If image pull fails, inspect that new Pod's events and the worker's registry connectivity. If startup fails, inspect that model's logs and file permissions. A readiness failure stops subsequent deployments; it does not trigger a rebuild or restart of the current application.

The same `install` command resumes a partial installation when the saved identities and configuration still match. Preserve `cpu-install-state.json`. If Core/model configuration changed while models downloaded, produce a new preflight plan **before any installation resources were created**; once a partial install exists, resolve it using its original state instead of overwriting the record.

## 8. Master01 — validate actual inference

```bash
python3 verify_models.py
```

This script uses Python inside Core to reach the new Services. It reads only the named new Secret and passes the key through exec stdin, never an argument or printed value. It prints sanitized facts and elapsed time, not generated text or credentials.

Before each inference it observes the existing Qwen `/health` and `/slots`. A busy or unverifiable baseline stops the check. An idle observation is not a lock against a later concurrent submission.

Each selected service must have the expected model alias, accept the valid key, and reject both missing and incorrect keys. Then exactly one fictional-data request is sent:

- Embedding: two finite, normalized 1024-dimensional vectors, with query instructions applied only to the query.
- Reranker: the relevant fictional passage ranks above an unrelated passage; original indices and finite scores are checked. These scores are relevance values, not confidence that a security finding is valid.
- Coder: a short explanation of a fictional `add_one` function produces the expected result.
- Vision: a locally generated, solid-red PNG is recognized through the actual image/projector path.

No inference is automatically retried. Each inference has a 600-second wall deadline. To resume only a check that did not complete:

```bash
python3 verify_models.py --model vision
```

Check current resource use after acceptance:

```bash
kubectl -n kalisec-ai get pods -o wide
kubectl -n kalisec-ai top pods --containers
kubectl top nodes
```

Keep the successful verifier output and resource observations. They establish small-sample service functionality, not production throughput or document/code quality. Large screenshots, long source files and many parallel requests need a representative evaluation before increasing limits.

## 9. Application integration still required

`model-endpoints.json` records the four private URLs, exact API aliases, revisions and the Secret reference. It is an integration contract, not an automatic change to Core configuration.

The current application continues to call Qwen3-32B. Connecting the added services requires:

1. Permission-scoped PDF chunks/vector indexing, consistent embedding instructions, reranking and preserved document/page citations.
2. A source-explanation adapter that selects the right revision/excerpts and records coder provenance.
3. A visual-evidence upload/review adapter, image-size limits and stored uncertainty/source references.
4. Bounded jobs across the applicable callers, with deadlines, cancellation, error reporting and measured contention.
5. Representative output review and feature-level acceptance.

Uploading penetration-test PDFs supplies reference material through retrieval. It does not fine-tune model weights. Historical findings remain references and do not establish findings in another application.

## 10. Precise rollback

On Master01:

```bash
python3 cluster.py rollback --state cpu-install-state.json
```

Rollback validates the cluster, resource UIDs, ownership and operational configuration. If a resource changed independently, it retains the installation for review. Guarded deletion uses UID/resource-version preconditions, and model Deployments must finish foreground deletion before shared network/identity resources are removed.

Weights, the namespace, PVCs, the baseline Qwen model, Core, web portal and PostgreSQL remain. The package never deletes a resource merely because it has a matching label or reused name.

## 11. GPU enhancement

After CPU acceptance, measure time to first response, generation speed, image prefill, retrieval latency, peak memory and queue behavior on representative workloads. GPU capacity can then accelerate the heavy generation/vision services. This will require a compatible runtime/image, actual GPU assignment to the worker, device support and resource declarations; changing a CPU container flag alone is insufficient.

The logical service names and evidence/model-version contracts can remain stable through that migration. The GPU upgrade does not remove the need for the unfinished product integrations or change findings/review semantics.

## 12. Local package checks

From this directory:

```bash
python3 -m unittest discover -s tests -p 'test_*.py' -v
```

These tests use fixtures and a local test HTTP server. They do not download model weights, access a target application, or run a Kubernetes deployment. See `VALIDATION.md` for the completed local validation record and outstanding live gates.
