# KALIL agreed scope and delivery register

Prepared 18 December 2026, Africa/Cairo. This companion register preserves the agreed two-phase roadmap and distinguishes code delivered, evidence of live deployment, and work still missing. Stage numbers are not evidence that every earlier feature was included.

## Last observed live state

The user's runtime check showed the Qwen output contract `fixed-operation-keys-v5`, Code Explorer, source uploads and Stage19 assessment-evidence routes. It showed no PDF document/search routes, no pypdf parser and neither PDF table. That confirms a real missing-module upgrade gap. The assistant has not subsequently accessed the cluster or observed a Stage20 rollout.

## What this release changes

| Area | Before Stage20 | Delivered in this package | Completion evidence still required |
| --- | --- | --- | --- |
| GitLab settings | Source capture exists; configuration requires a version-restricted CLI | General administrator UI for servers, repository connections, credentials, TLS trust and read test | Save a connection in the deployed UI, test a reference and capture the intended source revision |
| Private PDF library | Absent in the supplied runtime check | Bundled forward-compatible private-PDF-v2 prerequisite | Upload, inspect, review and search the fictional PDF |
| PDFs supplied to the current model | Upload/search alone did not reach Qwen | Report Knowledge: selected reviewed passages, frozen page citations and the existing durable Qwen review jobs | One deployed Qwen answer with accurate selected-page citations |
| Tool availability | Navigation and plans did not establish actual integrations | Status API and Settings table distinguish modules, adapters, engines and execution | Deployed table matches actual installed routes; missing tools remain visible as missing |

Local Python, JavaScript, PostgreSQL and composed-runtime checks are recorded in VALIDATION.md. They do not substitute for the checks in the last column.

## Agreed Phase 1 scope still outstanding

| Agreed area | Current state | Remaining work |
| --- | --- | --- |
| Full API definitions and supplied examples | Existing import retains operation metadata; original schemas/examples are not restored by this release | Preserve and version complete OpenAPI definitions; explicit re-import and operation linkage; supply actual field/schema/example context |
| Detailed assessment scenarios | Existing Qwen planner retained | Use complete definitions, reviewed policy and actual supplied data; show missing inputs; remove generic invented placeholders |
| Workflow and permissions designer | Not delivered | Visual editing, roles, ownership/tenant relationships, business states and a synchronized reviewed permission model |
| ZAP | Not integrated | Structured evidence/report adapter and versioned tool connection work |
| JMeter | Not integrated | Structured JTL evidence adapter and mapping of performance/control observations to assessment records |
| Playwright | Not integrated | Saved browser-journey and trace evidence integration, with authentication handoffs and incomplete coverage |
| Semgrep | Manual source references only | Supported structured SAST output import, source revision/file mapping and reviewed disposition |
| Gitleaks | Manual source references only | Structured secret-result intake with careful sensitive-content handling and revision linkage |
| SCA / SBOM | Manual source references only | Selected SCA source, component/version evidence, SBOM import, affected-source/build mapping |
| Burp | Saved HTTP-items XML import | Optional selected licensed product connection; runtime and scanner-result adapters are separate work |
| Open Suite | No integration | Confirm the exact intended project and supported evidence/API contract before implementation |
| Endpoint inventory | Imported operations/source analysis available | Correlate observed browser, source, API and saved tool evidence; distinguish observed endpoints from merely suggested routes |
| OTP / CAPTCHA journeys | Not delivered | Record authentication handoffs and limitations; represent blocked/incomplete coverage |
| Rate limits / concurrency / idempotency / authentication protection | No complete structured workflow | Reviewed control expectations, imported/recorded observations, expected/observed results and assessor decisions |
| Findings and remediation | Evidence summaries remain unreviewed | Assessor disposition, confirmed findings with impact, false-positive handling, remediation, retest linkage and audit |
| Final correlated report | Not delivered | Test register, all outcomes including blocked/inconclusive/untested, reviewed findings, evidence references, remediation and retests |
| Historical PDF retrieval at scale | Manual reviewed passage selection and lexical search | Pagination/filtering beyond the current 200-record list; improved context assembly; semantic retrieval reserved for Phase 2 |
| Enterprise deployment completion | Existing scoped runtime and incremental hardening | Full SSO/MFA/organization lifecycle, operational backup/restore and acceptance against the complete enterprise requirements |

The next useful implementation order is complete API definition preservation, structured tool-result imports and mappings, workflow/permission review, findings lifecycle, then correlated reporting. Tool installation alone will not establish the evidence relationships required by the product.

## Phase boundary remains unchanged

Phase 1 uses only the deployed Qwen3-32B. It can explain selected text, source excerpts and structured diagrams. It cannot directly interpret screenshot pixels. This release adds no model-based OCR, embedding, reranker, coding specialist or vision model.

Phase 2 retains the agreed evaluation shortlist: Qwen3-Embedding-0.6B, Qwen3-Reranker-0.6B, Qwen3-VL-8B-Instruct and Qwen3-Coder-30B-A3B-Instruct, with PaddleOCR evaluated as a separate document-processing component. They remain proposed additions, not deployed capabilities or guaranteed quality improvements.

Historical bank PDFs are private reference documents. Uploading them is not model training. Their selected reviewed passages can inform the current model's answer, with provenance, but cannot establish a finding in a different application.

## Definition of complete

A capability is complete only when its implemented API, UI, storage/evidence relationships and representative live acceptance all work. A successful rollout, a menu item, an available binary, a configured URL or a valid citation identifier alone is insufficient.
