# Qwen3 CPU inference reliability patch (v4)

## What the evidence establishes

On the existing 32-vCPU Worker01, the same llama.cpp task advanced from 644 to
684 to 722 decoded tokens over two approximately ten-second intervals. CPU usage
was 19.877 cores, consistent with the configured 20 inference threads. The model
was actively generating. The observed decode rate is approximately 3.9 tokens
per second; snapshot request overhead means this is an estimate.

The old gateway allowed 2,800 output tokens, used a 300-second urllib timeout,
and processed up to twelve operations and twenty-four candidate drafts per call.
A response reaching that token cap could require about twelve minutes of
decoding at the observed rate, excluding prompt processing. The old 503 response
also covered other network failures, so it does not establish the exact cause
of the reported failure.

## Changes

| Setting | Previous | v4 |
| --- | --- | --- |
| Operations per model request | 12 | 2 |
| Candidate limit per request | 24 | 2, one valid draft for each supplied operation |
| Output token limit | 2,800 | 1,200 |
| Backend blocking network timeout | 300 seconds | 480 seconds |
| Ingress read/send timeout | 420 seconds after the previous UI fix | 600 seconds |
| Busy handling | Up to 20 waits of 15 seconds | A 600-second wait budget, retrying only HTTP 429 |
| Maximum assessment inventory | 240 operations | 240 operations |
| Saved-result display | After the complete browser loop | Refresh after each successful batch |
| Failure classification | Timeout/connection errors both 503 | Timeout 504, connection 503, upstream/invalid output 502 |
| Diagnostic logs | Generic request status | Random request ID, elapsed time, outcome, safe usage counts |

Sixteen operations now require eight sequential requests. This improves the
fit between individual requests and the measured CPU capacity. It does not
guarantee a completion time or increase the underlying model's token throughput.

The private destination, proxy bypass, tenant-scoped database access, role
checks, scope checks and draft-only behavior are preserved. No target HTTP
requests are executed by this patch.

Partial or truncated model output is rejected before candidate persistence.
A batch missing a valid draft for one of its supplied operations is rejected.
Previously committed batches remain in PostgreSQL.

## Deployment

The supported starting image is
`localhost/aegis/core:stage14-qwen3-batching-v3`, with the existing single Core
replica pinned to Worker02. The installer uses the existing local image builder
on that node, builds from the locally cached v3 image, and imports the result
into the same node's containerd.

1. Close AI Planner browser tabs to stop further submissions.
2. Run the installer from Master01's normal shell. The Hugging Face virtual
   environment is not needed.
3. After successful rollout, hard-refresh the portal, open one AI Planner tab,
   select the existing assessment, and start generation once.

```bash
cd ~

curl -fL \
  https://raw.githubusercontent.com/khalilahmedd/test_demo/ca7d7ddcfa1ff0986f7d972f6b5fc690b3a88e10/aegis/stage15/install-qwen-cpu-v4.sh \
  -o install-qwen-cpu-v4.sh

bash install-qwen-cpu-v4.sh
```

The installer pins all application, test and builder source downloads to commit
`c50943d3fae8a8eb8c77417086c90545489f637f`. It compiles the Python files, checks the JavaScript when
Node is present, and runs the eleven offline Python tests inside the new image
with networking disabled. A failed test stops deployment.

Before changing the running application, it observes three consecutive idle
model samples five seconds apart, waiting up to fifteen minutes. A monitoring
failure or persistent busy model stops the rollout. This observation is not an
atomic admission lock; all planner tabs must remain closed during installation.

The installer prepares rollback files before changing application resources.
Only the Core image, app.js ConfigMap key and two Ingress timeout annotations are
changed. Qwen3, PostgreSQL, persistent storage and the imported inventory are not
reconfigured. The existing local builder is privileged; this patch reuses that
deployment mechanism rather than introducing a different build system.

The new Core image is `localhost/aegis/core:stage14-qwen3-cpu-v4`.

## Verification and rollback

The installer checks that the new Core module has the expected limits and waits
for both application deployments to roll out. This does not prove that a live
Qwen3 planning request has completed.

During generation, new metadata logs include:

- `qwen_request_start`
- `qwen_response_metadata`
- `qwen_request_end`, with an outcome and elapsed duration

A successful model response is logged as `outcome=received`. Saving candidates
still requires subsequent schema/scope validation and the database transaction.
A successful planning POST and the displayed stored candidates are the end-to-end
evidence.

An executable rollback path is printed under
`~/kalil-qwen-cpu-v4-backup-TIMESTAMP/ROLLBACK.sh`. Close planner tabs before a
manual rollback. The script restores the previous Core image, the changed
Ingress values, and the previous app.js value. It checks that Core and app.js
have not been independently replaced before restoring them. Review any reported
rollback failure rather than assuming restoration completed.

## Verification already performed during preparation

The actual frontend handler was exercised with simulated requests and timers:
single-operation final batch, sixteen-operation pagination, 240-operation
pagination, busy-then-success, no retry of 504, bounded repeated 429, and invalid
cursor rejection all passed. JavaScript syntax parsing passed.

The Python gateway, tests and Bash installer received independent source review.
No Python or shell runtime was available in the authoring session, and no live
cluster access was available. The Python tests have not been reported as passed
in that session: the installer executes them before the deployment mutation.

Optional local frontend regression command:

```bash
node test_planner_ui.js app.js
```

## Remaining architectural limits

This is still synchronous inference with browser-driven continuation.
The urllib timeout controls blocking network operations; it is not an absolute
wall-clock job deadline. A closed browser may leave an already-started backend
call running. The inference semaphore is per Python process, so this profile
continues to require the existing single-process/single-replica setup.

There is no durable queue, automatic recovery across browser disconnects,
cancellation, or idempotent resume. Restarting planning starts at offset zero;
title-based candidate deduplication does not guarantee semantic deduplication
of differently worded drafts. Those capabilities require a separately designed,
persistent job workflow.
