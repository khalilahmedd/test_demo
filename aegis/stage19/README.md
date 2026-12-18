# KALIL/SEC Stage19 — Assessment Context and Evidence

Prepared 18 December 2026 (Africa/Cairo).

Stage19 adds an **Assessment Evidence** page to the existing portal. It joins an
operation, selected request/response records, declared role and policy context,
an optional existing scenario, and optional captured source into one immutable
record. The current private Qwen3-32B model can summarize that saved evidence with
citations and explicit gaps. Progress and results are stored in PostgreSQL.

This is the next foundation for useful assessment analysis. It does not finish
the complete DAST, SAST, SCA or final-report vision. It imports existing evidence;
it does not run Burp, send traffic to an application, execute scanner commands,
or automatically turn a model response into a confirmed finding.

## 1. How the two screenshots influenced this increment

The first screenshot advertises NEMES-IIS against CVE-2026-142748. The Microsoft
CNA record identifies that CVE as a .NET Framework remote code execution issue.
An advisory's existence and a social demonstration do not establish that a
particular assessed deployment is affected. We reviewed the advisory identity,
not exploit implementation. A future advisory-to-component mapping should keep
product/version evidence and applicability separate from a finding.

The second screenshot shows Decepticon. Its current project documentation calls
for explicit evidence artifacts, retained blockers and unfinished coverage, and
separation of task completion from a security verdict. Its knowledge graph
documentation also distinguishes recorded observations from hypotheses. Those
principles informed Stage19's saved contexts, bounded jobs, citation validation,
missing-context display and unreviewed analysis state. Decepticon, HexStrike and
the screenshot exploit utility are not installed or invoked by this package.

Primary references reviewed:

- [Microsoft CNA record, CVE-2026-142748](https://github.com/CVEProject/cvelistV5/blob/main/cves/2026/142xxx/CVE-2026-142748.json)
- [Decepticon artifact and handoff conventions](https://github.com/BitterSecurity/Decepticon/blob/77df1319fd403791ddbd2ebf077b09631c7c77f9/docs/agent-file-conventions.md)
- [Decepticon knowledge graph and evidence guidance](https://github.com/BitterSecurity/Decepticon/blob/77df1319fd403791ddbd2ebf077b09631c7c77f9/docs/knowledge-graph.md)
- [PortSwigger: saving a request and response as XML](https://portswigger.net/burp/documentation/desktop/tools/message-editor#save-item)
- [PortSwigger: exporting selected saved items with base64 messages](https://portswigger.net/burp/documentation/dast/user-guide/scanning-apis/adding-apis/adding-single-api)

## 2. What is implemented

| Capability | Behavior in Stage19 |
|---|---|
| Existing Burp evidence | Import selected saved request/response items from a UTF-8 XML file. Original bytes are retained and hashed. Duplicate exchanges remain separate records. |
| Native XML compatibility | Known Burp structural ELEMENT/ATTLIST declarations are accepted. External DTDs and entities are rejected. This is format parsing, not DTD validation. |
| Inert evidence display | Methods, paths, statuses, capture metadata and redacted previews are displayed as text. Imported destinations are never contacted. |
| Explicit assessment context | Select the operation and declare the role, workflow step, expected behavior and policy reference. The application records that these are assessor declarations. |
| Existing scenario link | Optionally associate one existing scenario that belongs to the same operation, application and assessment. Its title is not proof of execution. |
| Captured source link | Optionally select a Stage18 capture and file or symbol from the same application. Exact retrieved ranges, line numbers, revision and hashes are retained when they fit the context. |
| Inspectable model input | Save the immutable context, inspect its manifest and reference index, then request model review separately. The exact supplied JSON and generation profile are retained with the review. |
| Current model only | Use the configured private Qwen3-32B service and shared inference slot. No new model or public inference provider is introduced. |
| Durable jobs | Queued, waiting, reviewing, saving and terminal states are stored. Leaving the page does not delete queued work. The UI polls status with GET requests. |
| Cited analysis | Each observation must reference an ID that was supplied. Invalid, incomplete or uncited responses are rejected. Valid output remains an unreviewed draft. |
| Evidence dossier | Export an inert Markdown dossier with context, selected evidence, hashes, references, gaps, saved reviews and processing history. This is not the final client security report. |

### What this improves in the earlier scenario output

The previous inventory importer retains operation name, HTTP method and path.
It does **not** retain the complete OpenAPI document, parameter definitions,
request bodies, examples or response schemas. Stage19 cannot reconstruct those
discarded fields. It makes that gap explicit and adds a way to supply actual
captured request/response data and declared expectations.

For example, a fictional context can associate:

- The operation `GET /v1/groups/{groupId}/members`.
- A captured request using the supplied fixture ID `demo-group-01`.
- Its existing response body and response status.
- The declared role `Fixture reader` and the expected group policy.
- A relevant captured source function, if one is available.

Qwen can describe this supplied evidence and its limitations. A successful HTTP
response alone cannot establish correct authorization, object ownership or a
business-state change. The model has no access to missing policy or identity
facts unless they are supplied. Stage19 does not replace missing evidence with
invented values or automatically overwrite older candidate scenarios.

## 3. Deployment prerequisites

Run the installer from the ordinary shell on **LTS-Master-01**, using the existing
`cluster-admin` Kubernetes context. The earlier Hugging Face Python environment
is not needed for these commands. The package uses the system `python3` and
`kubectl`; Python application dependencies remain in the existing Core image.

Required deployed image:

```text
localhost/aegis/core:stage18-source-intake-v1
```

Stage19 does not install Stage18 on your behalf. Complete the Stage18 rollout
first, then check:

```bash
kubectl -n kalisec-core rollout status deployment/aegis-core
kubectl -n kalisec-core rollout status deployment/kalisec-web
kubectl -n kalisec-core get deployment aegis-core \
  -o jsonpath='{.spec.template.spec.containers[?(@.name=="core")].image}{"\n"}'
```

The installer verifies the existing single Core replica on Worker02, the
restricted `aegis_runtime` database role, the Stage18 frontend overlay, and Core
memory of at least a 512Mi request and 2Gi limit. It uses the existing cached
`docker:27-dind` builder and local containerd image workflow. The temporary
privileged builder is restricted to that build job and has no service-account
token. Runtime Core retains its existing non-root image configuration.

The existing Qwen service, AI model storage, PostgreSQL storage, source connector
mounts, memory settings and ingress annotations are reused. The migration adds
the `assessment_context` schema; the application upgrade changes the Core image
and appends the new portal overlay.

## 4. Install the downloaded package

Copy the supplied ZIP to Master01. Extract it in a fresh directory; do not mix
its contents into an older Stage18 or Stage19 directory.

```bash
unzip KALIL_SEC_Stage19_Assessment_Context_v1.zip
cd KALIL_SEC_Stage19_Assessment_Context_v1
bash install-assessment-context-v1.sh
```

If using the separately provided GitHub bootstrap, download the **pinned release
commit** URL supplied with this delivery. The bootstrap downloads a pinned source
commit and checks the packaged SHA-256 inventory before invoking this same
installer. The inventory detects changed bytes; it is not a cryptographic
signature or independent publisher attestation.

During installation, stop submitting new AI Planner, Source Code and Assessment
Evidence work. The installer observes three consecutive idle samples of the
model and durable jobs, waiting up to 15 minutes. This is an observation period,
not a global maintenance lock. Closing a tab alone does not cancel a saved job.

The new image is built with networking disabled. An offline fictional smoke
check runs inside that image before the additive schema and application rollout.
The installer then checks route registration and both deployment rollouts.

Expected image after success:

```text
localhost/aegis/core:stage19-assessment-context-v1
```

The script prints a private backup directory and a `ROLLBACK.sh` path. Keep that
directory until the live acceptance check is complete.

## 5. First acceptance check — fictional data

1. Hard-refresh the portal and open **Assessment Evidence**.
2. Select an existing fictional or dedicated test application. The import does
   not create an application or operation automatically.
3. Import `samples/fictional-burp-native-dtd.xml` with a descriptive label. The
   simpler `samples/fictional-burp-items.xml` contains the same two exchanges.
4. Confirm that two separate records appear even though their requests are
   identical. Their original request hashes should match; their record IDs and
   item indices should differ.
5. Inspect the previews. The sample bearer credential, cookie, query credential
   and JSON access token should appear redacted. The original XML download is
   intentionally the unmodified source artifact.
6. Select one or both records. Choose the corresponding existing operation.
   If the operation differs from the fixture method/path, the context must
   explicitly report the association mismatch.
7. Enter a title, role, workflow step, expected behavior and policy reference.
   Optionally select a same-application scenario and captured source component.
8. Save the context. Inspect **complete saved context**, the reference index,
   missing inputs and any omissions before requesting a review.
9. Request **Review saved context with Qwen3** once. Observe a saved job. Navigate
   away and return; the same job should remain visible without another model
   submission.
10. A successful review must display cited observations and **Unreviewed** status.
    Inspect the exact supplied model context and input hash. Export the dossier.

A failed model job must show a specific error and preserve the saved context.
It must not create a confirmed finding, silently discard evidence, or repeatedly
resubmit generation after an upstream timeout. The first live inference review
remains an acceptance step; it was not run against your private cluster during
package preparation.

## 6. Import your existing Burp records

In Burp, select the existing items you want to retain from HTTP history or the
site map, use **Save items**, and enable **Base64-encode requests and responses**.
Save a UTF-8 `.xml` file. PortSwigger documents this XML export as including the
request, response and associated metadata; the base64 option preserves message
bytes through XML serialization. See the official references above.

Use **Assessment Evidence** to import that file into the appropriate application.
The application and record-to-operation association are explicit selections.
Choose at most four relevant records for each saved context. Use several small
contexts for distinct workflow steps or different roles.

This increment supports saved-items XML, not a Burp project file, scanner issue
XML, HAR, PDF, or a pasted raw HTTP request. Missing responses are recorded as
unavailable. Unsupported XML structures fail the complete import, with no
partially saved artifact.

### Preview coverage

Supported body previews include ordinary UTF-8 JSON, form-urlencoded data and
plain text. Encoded, binary, markup and unsupported bodies are preserved in the
original XML but omitted from normalized previews with explicit limitation
codes. SOAP/XML response bodies therefore do not yet participate in the model
context in this increment. Compressed and chunked bodies are not decompressed
by this importer.

Headers, sensitive query/form/JSON fields and common token patterns receive
credential redaction. This is not complete data-loss prevention. Declared notes,
selected source and unrecognized business fields may still contain sensitive
information. Inspect the manifest before a private model review. The original
XML can contain credentials; its download is authenticated, owner-scoped and
audited, and is separate from ordinary JSON list/detail responses.

## 7. Identity, persistence and job behavior

All new tables enforce organization and owner row-level security, including
FORCE RLS. HTTP routes retain the portal's read/write roles. Imports, contexts
and reviews are immutable through this runtime interface. SHA-256 constraints,
scoped relationships and transaction checks retain record identity and require
complete import/review transactions. Database administrators remain outside the
runtime role's isolation boundary; this is not an externally signed evidence
chain or a replacement for database backup and access controls.

Idempotency applies to the same submission key and content. A repeated request
with that key returns the original record; conflicting content returns a
conflict. Distinct records inside an export remain distinct, including repeated
requests. A deliberate new submission key can create a new import or review.

One evidence review runs at a time for the current portal owner, sharing the
existing model slot with the planner and source explanation path. A busy result
detected before generation can be requeued for a bounded period. Transport,
validation and upstream failures after generation begins are terminal. Queued
jobs can be cancelled; a running inference request cannot be cancelled from
this page. An interrupted job eventually expires instead of being silently
replayed.

The worker follows the current single local portal identity and one-process Core
deployment. This release does not introduce SSO, multi-owner worker scheduling,
horizontal inference scaling, a visual role-flow editor, or a complete
organization retention policy.

## 8. Resource and format limits

| Limit | Value |
|---|---:|
| Original XML upload | 4 MiB |
| JSON upload envelope | 6 MiB |
| Items in one XML export | 100 |
| Each decoded HTTP request or response | 512 KiB |
| Total decoded HTTP messages per export | 4 MiB |
| Concurrent XML parser children | 1 |
| Parser child address space / wall timeout | 256 MiB / 20 seconds |
| Selected evidence per context | 4 records |
| Immutable context | 12,000 UTF-8 bytes |
| Supplied model JSON envelope | 16,000 UTF-8 bytes |
| Model output budget | 700 tokens |
| Model socket / total review deadline | 480 / 540 seconds |
| Durable job lease | 900 seconds |
| Pre-generation busy waiting window | 600 seconds from job creation |
| Imports / saved contexts / review jobs per owner | 20 / 100 / 100 |
| Queued or running review jobs per owner | 2 |

The context builder shortens previews or omits whole source ranges when necessary
and records those changes before saving. The reviewer uses that saved context
without further silent truncation. A byte limit is not an exact tokenizer limit;
an unusually token-dense input may still be rejected by the existing inference
server. A smaller context can be saved explicitly in that case.

These quotas bound the current increment. There is no evidence deletion or
retention-management UI in this release. Do not describe the quota as unlimited
production retention or scale.

## 9. Rollback

Use the exact `ROLLBACK.sh` path printed by the installer. It observes active
jobs before a normal rollback, then restores the prior Core image and portal
JavaScript only when those fields still match this installation's values.
Independent edits are preserved and reported for attention.

The installer also attempts recovery of owned application fields if a live
rollout fails. Its internal recovery path skips waiting on a potentially broken
application so that the previous image can be restored. It reports any recovery
conflict; it does not conceal a partial rollback.

The additive schema, imported artifacts, contexts and reviews remain in
PostgreSQL. Stage18 cannot display Stage19 evidence, but rollback does not erase
it. Restoring the application is not a database restore.

## 10. Validation and release status

The package contains parser, backend, frontend, model-boundary, migration and
upgrade/rollback tests. Fictional fixtures exercise duplicate preservation,
credential redaction, hostile XML rejection, scoped associations, immutable
hashes, durable jobs, citations and bounded output. A database acceptance harness
executes the actual migration and repository queries against PostgreSQL via
PGlite. The release validation record reports the completed checks and their
limits.

The frontend was exercised with a Node DOM harness; its standalone preview uses
only fictional data, embeds the same overlay, and blocks network connections.
Real browser rendering and the private RKE2 deployment were not exercised in the
preparation environment. A passing offline suite does not certify your live
cluster, actual model response quality or imported third-party data.

## 11. Following pieces

After the live acceptance check, the next useful context enhancement is retaining
complete API definitions and their examples, then linking reviewed expectations
and recorded business outcomes to the evidence register. Other separate pieces
include existing SAST/SCA result imports, PDF knowledge with page citations,
visual role/workflow mapping, and a reviewed reporting lifecycle. Phase 1 keeps
the current private model. Additional models should be introduced through a
separate evaluated phase, with explicit data routing and measured benefit.

Stage19 adds no automatic active testing or autonomous exploitation workflow.
Its capability panel reports what this increment actually provides and keeps
configuration distinct from model readiness.
