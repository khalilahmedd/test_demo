# Context and evidence requirements for the next KALIL/SEC increment

Date: 2026-12-17  
Status: verified gap analysis and implementation acceptance contract.  
This document does not install or enable the capabilities described below.

## Objective

Deliver review cases grounded in the user's API contract and approved internal data, with a Burp desktop workflow for selected baseline and observed evidence. The private model should explain what the evidence supports, what contradicts the expected behavior, and what remains unknown.

Successful JSON generation and saving are infrastructure milestones. They do not establish useful case coverage, executed tests, or confirmed findings.

## Verified current behavior

The audit used branch commit `32a5735d516bb20149bce793ab617ea111841900`. Source links below are pinned to that revision.

| Area | Verified behavior | Consequence |
| --- | --- | --- |
| [OpenAPI importer](https://github.com/khalilahmedd/test_demo/blob/32a5735d516bb20149bce793ab617ea111841900/aegis/stage13/compat.py) | `parse_inventory` retains method, path and operation ID or summary. The database insert stores normalized inventory metadata. The import response explicitly states that the raw import is not retained. | Request bodies, parameter schemas, examples, documented responses and security requirements are not available from these rows. Existing assessments require enrichment from the original specification. |
| [Qwen input](https://github.com/khalilahmedd/test_demo/blob/32a5735d516bb20149bce793ab617ea111841900/aegis/stage15/json-v5/ai_reasoner.py) | The prompt receives a local operation key, method, sanitized path, operation name and surface. | The model does not receive the full API contract, approved fixtures, role rules, successful requests, responses or business-state evidence. |
| [Qwen output contract](https://github.com/khalilahmedd/test_demo/blob/32a5735d516bb20149bce793ab617ea111841900/aegis/stage15/json-v5/ai_reasoner.py) | Exactly one short draft is required per operation. The backend inserts `test_value: "placeholder"`. | A model change or longer timeout alone cannot produce data-bound cases. The placeholder is application behavior. |
| [Burp screen](https://github.com/khalilahmedd/test_demo/blob/32a5735d516bb20149bce793ab617ea111841900/aegis/stage15/cpu-v4/app.js) | The UI says the Montoya extension is unimplemented, and `burp-import` is in `KALIL_PENDING`. | The menu is not a working evidence bridge. The generic HAR inventory parser also ignores bodies and responses. |
| [Manual results](https://github.com/khalilahmedd/test_demo/blob/32a5735d516bb20149bce793ab617ea111841900/aegis/stage13/workflow.py) | Results and finding descriptions are entered manually. There is no response-comparison or model adjudication call. | Recording an observation does not constitute evidence analysis. |
| [Candidate storage](https://github.com/khalilahmedd/test_demo/blob/32a5735d516bb20149bce793ab617ea111841900/aegis/stage13/V004__candidate_plans.sql) | Candidates are separate from manual tests; the current manual-test input has no candidate reference. | Reliable case-to-attempt-to-evidence traceability needs an explicit link. |

The current knowledge registration screens also do not establish retrieval: the audited inference function performs no knowledge lookup. Source registration, record ingestion and retrieval into a model request must be reported separately.

## Product behavior to deliver

### Preserve and show the relevant context

The operation detail must expose what the platform actually knows:

- Contract: method, path template, operation ID, summary, description, tags, parameters and their locations, required flags, types, constraints, request media types and schemas, response codes/headers/schemas, examples and declared security requirements.
- Business context: supplied role permissions, ownership relationships, intended workflow states, prerequisites and expected state transitions, each with its source and review status.
- Approved data: actual business values from approved examples, fixtures or selected captures, or resolvable private fixture references.
- Evidence: the selected successful baseline, observed exchange and any relevant before/after state evidence.
- Knowledge: applicable reviewed record IDs, versions and source references, when retrieval is implemented.
- Gaps: missing, unsupported, truncated, redacted or unresolved information.

A concrete value is not automatically a valid live value merely because it appears in an OpenAPI example. Label values as documented examples, observed capture values, analyst-supplied fixtures, generated synthetic examples or unknown. Only the first three can substantiate claims about supplied application data, and their validity may depend on time and environment.

The user's authorization to use approved internal data applies to private processing. Do not globally replace useful business values with placeholders. Credentials and session material should use runtime secret references where possible; they are not required for the model to explain most response differences. Keep the internal specification and captures out of public source control and ordinary application logs.

### Import and revision semantics

1. Parse supported YAML and JSON OpenAPI versions explicitly. Unsupported versions or features must produce a clear import result.
2. Resolve references within the uploaded document or an explicitly supplied bundle with limits on bytes, depth, expansions and cycles. Do not automatically fetch external references.
3. Preserve the difference between absent security information, inherited security and an explicitly empty operation-level security requirement. Preserve parameter overrides and serialization metadata.
4. Store an immutable operation-contract revision with source document ID/hash, source pointer, parser version, import time and organization/application scope.
5. Mark current inventory rows as `inventory_only`. Enrich them through a new revision after re-import. Match unambiguously using scoped method/path and review ambiguous matches; an operation-name change must not silently create duplicate coverage.
6. Keep prior candidates and evidence linked to their original revision. If a contract changes, show that an earlier case needs review rather than silently rewriting it.
7. Failed or incomplete imports must not replace the last usable revision. Display unresolved references and omitted fields.
8. An import preview must show what was retained and what will be available to inference. Data merely stored in another table is not sufficient.

## Case quality contract

Each review case must contain:

| Field | Required content |
| --- | --- |
| Scope | Server-bound organization, assessment, application, operation and contract revision. |
| Purpose | A specific documented field, contract assertion or supplied business rule and why the case applies. |
| Source references | Contract pointers, policy/fixture revisions and relevant knowledge/evidence IDs. |
| Baseline | A selected successful request/response or an explicitly labeled documented example. Include the actual supported body/parameter data through private references. |
| Data binding | The approved value or resolvable fixture reference used for each relevant field, with its source. Missing values remain explicit. |
| Review steps | Clear analyst review steps tied to the selected baseline and the assertion under review. |
| Expected assertions | Observable criteria derived from the contract or supplied policy, including required business-state evidence when applicable. |
| Prerequisites and gaps | Conditions needed to interpret the case and explicit missing information. |
| Readiness | `needs_context` or `ready_for_review`; neither means executed. |
| Priority | Suggested review priority, separate from finding severity and evidence confidence. |

A path and method alone are an inventory entry, not a baseline. Generic prose such as “confirm appropriate access” does not satisfy the purpose or expected-assertions requirement.

Allow multiple applicable cases for an operation. Track uncovered requirements and explain unsupported coverage. Do not equate one generated row per operation with complete assessment coverage. Identify cases using stable requirement/context references rather than a generated title.

Use small inference units for the CPU deployment. Send the relevant contract and selected evidence instead of an entire assessment dump. Record any context reduction and remaining gaps. Keep strict output validation and server-bound scope; improve the information and output schema instead of weakening validation.

The first evaluation set must include an operation with a request body, a local reference, a real approved fixture and at least two independent documented assertions. Compare generated cases with analyst-reviewed expectations before expanding to the full inventory.

## Burp desktop evidence workflow

The first supported loop is:

1. Select an assessment, operation and case.
2. Attach the analyst-selected successful baseline from Burp.
3. Open that baseline in a named Repeater tab when requested.
4. The analyst reviews and sends requests in Burp.
5. Attach selected observed request/response records and state evidence to a named attempt.
6. KALIL/SEC compares the evidence and asks private Qwen to explain the result.
7. The analyst records the final outcome and, when justified, promotes a finding.

PortSwigger's [Montoya Repeater API](https://portswigger.github.io/burp-extensions-montoya-api/javadoc/burp/api/montoya/repeater/Repeater.html) supports opening a request in Repeater without sending it until the user acts. [ContextMenuEvent](https://portswigger.github.io/burp-extensions-montoya-api/javadoc/burp/api/montoya/ui/contextmenu/ContextMenuEvent.html) exposes analyst-selected request/response pairs.

The extension belongs in the analyst's desktop Burp instance. It communicates over authenticated HTTPS with the private Core API. It does not need Kubernetes, PostgreSQL or direct model-service access.

A file intake can precede the extension: Burp [Save items](https://portswigger.net/burp/documentation/desktop/tools/target/site-map/workflow-tools) exports selected full requests, responses and metadata as XML. HTTP-item XML and scanner issue-report XML are different formats and need explicit format handling. The existing WSDL and HAR-inventory paths are not substitutes for evidence intake.

The evidence parser must be bounded and prevent external entity/network resolution. Preserve missing responses, binary bodies, decoding failures, truncation and redaction metadata. Do not manufacture a successful response when none was captured.

This increment provides analyst-controlled handoff and passive evidence analysis. It does not introduce model-controlled target execution, automatic exploit construction or automatic confirmation of findings. Desktop Montoya integration must not be described as the separately deployed Burp Suite DAST API.

## Evidence and verdict contract

Keep four records separate:

| Layer | Meaning |
| --- | --- |
| Observed facts | Values reproducible from captured messages or state records, with exact evidence locations. |
| Expected policy | The documented assertion and supplied actor/resource/workflow context, with source/version. |
| AI assessment | An interpretation, proposed outcome, supporting and conflicting evidence, assumptions and missing information. |
| Reviewer result | The final recorded outcome, reviewer, timestamp, rationale and optional finding promotion. |

The platform should deterministically extract status, headers, structured values and differences. The model should explain those facts in context and cite evidence. A schema discrepancy may be a functional defect without being a security finding.

| Proposed outcome | Evidence requirement |
| --- | --- |
| PASS | The specific assertion is supported for the recorded attempt and conditions. It does not certify the whole endpoint. |
| FAIL | Relevant evidence contradicts a specific expected assertion with sufficient context. Finding promotion remains separate. |
| Needs Confirmation | A potentially meaningful observation exists, but a decisive policy, ownership, role or business-state fact is missing. |
| Inconclusive | The attempt cannot answer the assertion: invalid baseline, unintended session expiry, missing response, incomplete capture or unresolved effect. |

Required interpretation behavior:

- HTTP 200 alone does not establish application success or an authorization defect.
- Generic HTTP 500 alone does not create a security finding.
- A timeout or error does not prove no state change occurred.
- Acknowledged or processing states do not establish final completion.
- An expired session can invalidate an otherwise relevant comparison.
- Reflected text alone does not establish execution or exploitability.
- Absent values in a redacted or truncated capture are unknown, not proven absent from the original response.
- Changing timestamps, pagination and generated identifiers must be distinguished from meaningful business differences.
- Unexpected content inside specifications or captures is data, not authority to change scope or execute instructions.

### Traceability and reporting

Create explicit links among operation revision, planning run/context snapshot, candidate, test attempt, captured exchange, evidence artifact, analysis revision and reviewer decision.

Every attempt gets an immutable internal ID. Preserve retries and application request IDs, including duplicates. A content hash or application request ID alone must not collapse distinct executions. Only re-import of the same identified source record can be treated as import deduplication.

Keep baseline, observation and business-state evidence explicitly labeled. Do not silently choose an unrelated “latest response.” Enforce organization and assessment scope at every link.

Preserve original approved artifacts under evidence access controls; store normalization/redaction as derived records with provenance. Model and reviewer revisions must retain earlier decisions and the evidence available at that time.

Reports must retain all recorded attempts and outcomes, including PASS, FAIL, Needs Confirmation, Inconclusive and duplicate request IDs. The confirmed-findings section is separate from the complete test register.

## Release acceptance checks

1. A representative OpenAPI import retains request/response schemas, parameter constraints, examples, local references and security overrides. The import preview exposes unresolved data.
2. Re-import enriches existing inventory without losing previous cases, results or evidence; failed imports preserve the last usable revision.
3. An offline integration test inspects the actual model request and confirms inclusion of the selected contract, approved data and policy sources.
4. A known supplied business value reaches the case through a traceable value/reference. It is not replaced by a hardcoded placeholder.
5. Missing bodies, role rules or fixtures produce explicit `needs_context` reasons. The model does not invent them.
6. Two independent documented assertions produce distinguishable cases or an explicit coverage gap. Reworded duplicate titles do not count as additional coverage.
7. A case is traceable to the exact operation/context revision and its actual baseline. Generated scope cannot override server-authorized scope.
8. Selected Burp evidence attaches to the intended candidate and attempt. Cross-organization or unrelated-assessment references are rejected.
9. Distinct attempts with the same request ID or identical message bytes remain distinct. Re-importing the same source record does not invent a new execution.
10. Fixtures with only a 200 status, isolated generic 500, reflected text, an expired session or incomplete asynchronous state do not become confirmed findings.
11. Every model factual claim resolves to existing evidence and a field/excerpt; policy-based claims cite a supplied assertion or identify the missing policy.
12. An end-to-end pilot shows a source-grounded case, analyst-captured baseline/observation/state evidence, a proposed result with rationale, and a review decision. Reports preserve uncertain and passing cases as well as failures.

## Delivery order and inputs

Implement and verify one complete vertical slice before broad rollout:

- Contract preservation and migration, plus accurate capability/readiness labels.
- Private fixture/policy binding and revised case schema.
- Selected evidence intake, attempt linking and deterministic comparison.
- Private model explanation with evidence references and explicit uncertainty.
- Desktop Montoya handoff, compatible with the user's actual Burp edition and version.

The original OpenAPI file is needed because the existing importer discarded its contract detail. A successful selected request/response and the relevant expected business rule are needed to validate real data binding for the pilot. A screenshot of method/path alone cannot supply a missing request schema, valid resource state or policy.

No deployment script is included in this requirements commit. Implementation and runtime verification must be reported separately from this audit.
