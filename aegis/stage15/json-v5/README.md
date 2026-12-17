# Qwen3 strict draft contract (v5)

## Why this patch exists

The deployed CPU-v4 gateway completed two inference requests in approximately
165 and 111 seconds. Both reported finish=stop, parsed JSON successfully, and then
returned the application error:

> Qwen3 did not return one valid draft for every operation; this batch was not saved

That establishes a batch-validation failure after successful model transport and
JSON extraction. The old logs do not identify which specific draft field or
coverage condition failed. This patch does not claim to reconstruct that missing
evidence.

CPU-v4 requested plain json_object output, while application validation required
exact operation identifiers, exact baseline methods/paths, exact allowed enums,
and complete batch coverage. The request did not constrain that full contract.

## What v5 changes

- Requests llama.cpp schema-constrained JSON using the nested json_schema wrapper.
- Uses one required request-local key per operation: op_1, and op_2 for a two-operation batch.
- Defines exact required draft fields, fixed category/priority enums, and bounded text/arrays.
- Constructs operation IDs and baseline method/path from the authorized inventory batch.
- Supplies the existing literal fixture placeholder on the server.
- Rejects duplicate JSON keys, missing or extra operations/fields, invalid values, and incomplete output.
- Records fixed rejection-reason labels and counts without logging raw model text, unknown keys, operation IDs, or API paths.
- Uses one request ID across inference, validation, and saved-batch log events.

The database insertion path, tenant and role checks, and final organization/project/
operation recheck are retained. Candidate prose remains untrusted draft content
for human review. No target requests or tests are executed.

The model output is now a keyed object, not a scenarios array. Internally it is
converted to the same validated candidate structure consumed by the existing
database and frontend.

The two-operation batch size, 1,200-token limit and 480-second backend timeout
remain unchanged. The installer changes only the Core image; CPU-v4's frontend,
Ingress settings, model service and database stay in place.

## Supported schema features

The schema uses object properties/required/additionalProperties, string length
bounds/enums, and a short array of strings. It avoids prefixItems, uniqueItems,
conditional schemas and remote references. The prompt describes the shape because
llama.cpp's response schema is not automatically injected into the prompt.

Primary documentation:

- https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md
- https://github.com/ggml-org/llama.cpp/blob/master/grammars/README.md

Core's own validator remains authoritative even when a server accepts the schema
request; a structured response does not prove semantic correctness of a draft.

## Deployment from the existing CPU-v4 installation

Close AI Planner tabs first. Run on Master01 in the normal shell:

```bash
(
  set -e
  cd "$HOME"

  curl -fL \
    https://raw.githubusercontent.com/khalilahmedd/test_demo/108280c135fff2804358f8663bfe1aad20aff3b9/aegis/stage15/install-qwen-json-v5.sh \
    -o install-qwen-json-v5.sh

  bash install-qwen-json-v5.sh
)
```

The installer is pinned to source revision `3e7f49f438890b866138926039028d1d18d42cee`. It:

1. Checks the expected localhost/aegis/core:stage14-qwen3-cpu-v4 base image,
   single replica and Worker02 node placement.
2. Builds the new image using the existing local builder.
3. Executes twenty offline Python tests in the new image with networking disabled.
4. Waits for a stable idle model.
5. Sends one benign two-slot READY fixture to the private model to check request-format compatibility.
6. Confirms the model is idle again.
7. Prepares rollback and uses an image/name JSON-patch test before changing Core.
8. Waits for rollout and checks the loaded output contract.

The schema probe uses no assessment data, allows up to 128 output tokens, and has
a 120-second socket timeout. It verifies the expected fixture and normal finish.
Because the prompt supplies the desired JSON, it demonstrates accepted request
format and returned shape; it does not independently prove enforcement of every
possible schema constraint. A failed probe stops before the live Core change.

New image: `localhost/aegis/core:stage14-qwen3-json-v5`.

## Live verification

Open one AI Planner tab, select the existing assessment and generate once.

The first successful batch should produce all four stages:

```text
qwen_request_end ... outcome=received
qwen_validation_ok ... expected=2 valid=2
qwen_batch_saved ... accepted=2 added=...
POST .../ai-plan?offset=0 ... 200 OK
```

The added count can differ from the accepted count when an existing candidate
conflicts with the current database uniqueness rule. The next offset for a
two-operation batch is 2. Candidates should appear using the existing CPU-v4
frontend's per-batch refresh.

A validation failure instead emits `qwen_validation_rejected` with fixed
reason counts, such as `invalid_category` or `missing_operation_slot`, and
returns those safe reason labels in the UI error. The batch is not partially saved.

The model call is still synchronous and browser continuation is not a durable
queue. This patch adds no resumable job system or semantic deduplication.

## Rollback

The installer prints:
`~/kalil-qwen-json-v5-backup-TIMESTAMP/ROLLBACK.sh`

Close planner tabs before running a manual rollback. The script restores only
the previous Core image and refuses to replace an independently changed image.
It waits for the restored deployment to roll out. Failures after the live change
trigger an automatic rollback attempt; inspect its output.

## Verification performed during preparation

The module, all twenty tests, probe and installer received independent source
review, with no blocking issue identified. No Python or Bash execution or live
cluster access was available in the authoring session. The tests and probe are
executable deployment gates, not claimed successes on the user's cluster.
Full assessment generation and persistence still require the live verification
above after deployment.
