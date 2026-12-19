# Validation record

Prepared on 19 December 2026, Africa/Cairo.

## Completed locally

| Area | Result | What the result establishes |
| --- | --- | --- |
| Cluster planning / installation / rollback fixtures | 24 tests passed | Resource accounting, selectors, storage mapping, additive configuration, resumability, ownership checks and guarded cleanup behaved as expected against synthetic Kubernetes records |
| Downloader | 11 tests passed | Local HTTP fixtures exercised interrupted/resumed downloads, range checks, checksum verification, refusal to overwrite mismatched files, path/permission handling and the free-space reserve |
| Model verifier | 20 tests passed | Synthetic responses exercised API authentication, bounded reads/deadlines, sequential inference, baseline idle checks, dimensions/norms, reranking indices/scores and fictional coding/vision checks |
| Python compatibility | All package Python files parsed with Python 3.9 grammar | Source syntax is compatible with the user's Python 3.9 environment; this does not establish all platform behavior |
| Artifact manifest | Four new models, five files, immutable revisions and SHA-256 values recorded | Public upstream artifact identities and selected download sizes were verified; complete weights were not downloaded locally |
| Runtime source / image metadata | Pinned CPU image and source inspected | Documented entrypoint/flags and the selected embedding, reranking and multimodal implementation paths exist in the pinned runtime |

Combined test command:

```bash
python3 -m unittest discover -s tests -p 'test_*.py' -v
```

Result: **55 tests passed**. Tests use local fixtures and a local test HTTP server, not the user's cluster or assessment targets.

## Review corrections included

- Existing additive NetworkPolicy allow rules that select the new pods are detected; a new deny policy alone cannot override them.
- Capacity accounting does not ignore foreign pods with a similar label. Resume adjusts only observed memory from the owned model pods.
- Stable deployment-controller revision annotations do not falsely invalidate install state; operational changes still do.
- Interrupted Secret creation can resume without persisting API-key plaintext in the install state.
- Rollback retains resources when identity/configuration drift exists, and waits for model Deployment deletion before removing shared network/identity resources.
- Current scheduling taints, PostgreSQL path descendants and unsupported storage layouts are checked explicitly.

## Outstanding live gates

No local Docker/containerd or Kubernetes client context was available for a representative deployment. No image was started, no complete model weights were downloaded, and no numerical model inference was executed in this environment.

The user-side run must establish:

1. Current worker capacity, AI filesystem location/free space, image registry access and compatible file/SELinux permissions.
2. Server-side resource acceptance, image startup, model loading and readiness with the actual node/CNI/admission configuration.
3. Core-to-service connectivity, intended NetworkPolicy enforcement, valid authentication and rejection of invalid credentials.
4. One real harmless inference for each model, using the supplied verifier.
5. Representative latency, memory use, task quality and concurrent workload behavior.
6. Actual integration into KALIL's PDF, source, image, evidence and job workflows.

The first four gates establish deployment and small-sample inference availability. They do not mark feature integrations, task quality or production capacity complete. GPU sizing should use the measured workload after these checks.
