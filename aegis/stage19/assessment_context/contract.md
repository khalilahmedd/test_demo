# Stage19 — Assessment Context and Evidence v1

Implementation contract, 18 December 2026. Requires deployed Stage18 image.
This module imports existing Burp saved-items XML as inert evidence, records
explicit assessor context, links captured source, and reviews a bounded manifest
with the current private Qwen3. It never sends traffic to imported URLs, runs
tools or repository code, generates exploit steps, or automatically confirms a
finding. Original evidence remains private and immutable; normalized display and
model context redact common credentials. This is not complete DLP.

## Integration ownership

Backend: `assessment_context/evidence.py`, `evidence_worker.py`,
`V008__assessment_context.sql`, backend/parser/DB tests and fictional sample XML.
Frontend: `assessment_context/assessment_context.js`, JS tests and offline preview.
Root: `assessment_context/evidence_qwen.py`, integration installer/rollback,
package/bootstrap/README and model integration tests. Root owns this contract.

Use existing `code_explorer` private_json/read_json_request/canonical_bytes;
existing app scoped_connection, tenant_context, require_portal_role, portal_audit.
Use owner+organization FORCE RLS with `kalisec.code_subject`. Fixed existing local
identity and one Core process/replica. All POST require X-Kalisec-Request:1 and
application/json. Responses no-store. No raw secrets/errors in logs.

## Limits and evidence

Burp XML: UTF8 only, maximum 4MiB raw XML, 100 items, 512KiB decoded message each,
4MiB total decoded data. Accept only known Burp internal structural DTD
ELEMENT/ATTLIST declarations, then strip that DTD before tree parsing. Reject
entities, external DTDs/references, other declarations, invalid base64, control-heavy XML,
unsupported roots/ambiguous duplicate fields and size/depth quota violations.
Each `<item>` with request and response becomes a distinct indexed record,
including repeated identical requests. Preserve original bytes/hash. Import is
atomic; no silently skipped invalid records. Use bounded parse child with no
network, CPU/memory/file limits and timeout, as Stage18's pattern. XML validation
must also reject UTF16/entity tricks; require exact UTF8 decoding before parse.
Parse HTTP as inert data. Body preview only for supported textual content;
compressed/binary/unavailable/truncated content explicitly labeled. Redact
authorization/proxy-authorization/cookie/set-cookie, sensitive query/form/JSON
fields and common token patterns. Original download is authenticated and audited.
Do not return raw evidence in list/detail JSON. No links that navigate to targets.

Maximum 20 imports, 100 contexts and 100 review jobs per owner. Two pending review
jobs per owner. Idempotency keys prevent duplicate imports and review submissions.
Duplicate HTTP records within one import remain separate. Reusing a key with a
different input is 409. Quotas enforced under owner advisory lock.

## Routes: /api/assessment-context

GET /capabilities -> {capabilities:[{id,name,version,state,detail}],checked_at}.
Only implemented local functions available; Qwen configured/disabled state is
distinct from runtime readiness (unknown until a request). No fake SAST/DAST.

GET /operations?application_id=UUID -> {operations:[{id,application_id,assessment_id,
name,method,path,source}],truncated}. Bound500. Registered metadata only; full
schemas/examples are not retained in existing inventory and must be labeled so.

POST /imports -> {application_id,label,xml_base64,idempotency_key} ->
{artifact,duplicate} 201/200. Upload JSON max6MiB. Parsing in bounded child;
stored import and all records committed atomically. Artifact includes id,
application_id,assessment_id,label,sha256,item_count,created_at,parser_version.
GET /imports?application_id=UUID -> {artifacts:[artifact],truncated}.
GET /imports/{id} -> {artifact,records:[{id,index,method,path,status,captured_at,
request_sha256,response_sha256,request_preview,response_preview,limitations}],
limitations}. Preview is normalized/redacted; original retained separately.
GET /imports/{id}/original -> XML attachment, scoped and audited.

POST /contexts -> {operation_id,title,role_label,workflow_step,expected_behavior,
policy_reference,scenario_id,evidence_ids,source_selection,idempotency_key}
-> {context,duplicate} 201/200. Required keys; optional text may be empty;
scenario_id nullable, evidence_ids list max4, source_selection null or
{snapshot_id,node_id,question}. Context label max200, role120, workflow200,
expected_behavior1500,policy_reference500. Expected behavior may be empty and
must then appear in missing context. scenario_id is an existing plan_candidates
ID; validate operation/application/assessment match and owner scope for evidence.
Source snapshot must belong to same application and current owner; retrieve
actual ranges through Stage18 SourceRepository.source_context. No arbitrary paths.
All selected evidence and associations validated server-side. No auto-matching
records to operations; user mapping is labeled assessor-declared. Warn on method/
path mismatch as a limitation, without claiming runtime equivalence.

GET /scenarios?operation_id=UUID -> {scenarios:[{id,title}],truncated} max100.
GET /contexts?application_id=UUID -> {contexts:[context],truncated} max100.
GET /contexts/{id} -> {context,manifest,manifest_sha256,reviews:[review],jobs:[job]}.
Context: id,application_id,assessment_id,operation_id,title,role_label,
workflow_step,created_at,manifest_sha256. Manifest is immutable, <=12000 JSON UTF8
bytes, with explicit omission/truncation counts. Persist exact canonical bytes
and digest. Required manifest fields: schema_version='kalisec.context.v1',
operation,declared_context,evidence,source_evidence,missing_context,limitations,
references,coverage. `coverage` records deterministic supplied/omitted counts.
`references` is a list of {id,kind,label}; all observation citations
must belong to this list. Kind operation,evidence,source,policy. Source evidence
IDs/ranges exact from Stage18, stable evidence IDs from DB. Bound selected text
deterministically and mark truncation; never infer that omitted content is absent.
No secrets from raw HTTP headers/cookies in the manifest. User notes/source may
still contain sensitive material; preview exposes exactly what reaches model.

POST /contexts/{id}/reviews -> {idempotency_key} -> {job,duplicate} 202.
GET /jobs -> {jobs:[job],truncated} latest50.
GET /jobs/{id} -> {job}.
POST /jobs/{id}/cancel -> {} -> {job}. Cancel queued jobs only; running model
request cancellation unavailable and explicit 409. No generic worker termination.
Job: id,context_id,title,status,stage,error_code,attempts,created_at,updated_at,
review_id. Status queued,running,succeeded,failed,cancelled. Stages queued,
waiting_for_model,reviewing,saving,complete,failed,cancelled. Durable stored jobs,
900s lease; expired jobs fail, not automatic rerun. A busy shared Qwen slot can
be requeued with bounded waiting (max10min total) and progress tracked; never
duplicates a generation already submitted. Other failures terminal, explicit.

GET /contexts/{id}/export -> Markdown attachment containing manifest identity,
declared expectations, selected evidence provenance, missing data, Qwen drafts,
and job states. Clearly a context/evidence dossier, not a final security report.

## Qwen interface owned by root

`evidence_qwen.review(manifest, runtime=None, opener=None)` returns
{response,model,input_json,input_sha256,profile_version,review_state:'unreviewed'}.
Only fixed private Qwen endpoint/model, existing ai_reasoner.INFERENCE_SLOT and
/slots idle guard; disable thinking, max700 output tokens,480s socket timeout,
strict schema and bounded output. No tools, no execution, no payloads.
Response exact keys: summary(str<=800),observations(max4[{text<=600,reference_ids:
1..8 unique allowed IDs}]),missing_context(max6 str<=300),conclusion enum
('evidence_insufficient','context_summary'),limitations(max4 str<=300).
No automated confirmed vulnerability verdict. Validate citations and output.
input_json is canonical manifest bytes including a generation_profile field
added by the reviewer; <=16000 bytes. Save exact input and hash plus model result.
Busy raises HTTPException429 EVIDENCE_MODEL_BUSY before generation; no subsequent
error treated as safe retry. Reviewer validates source/evidence IDs supplied.

`install_assessment_context(app)` creates app.state.assessment_context_repository,
registers routes and runner. Runner disabled by KALIL_EVIDENCE_RUNNER=false in
offline tests. Use fixed LOCAL_ORG_ID/LOCAL_USERNAME as Stage18. Role checked on
every job claim and finish. Review and job-success commit atomically. Evidence,
contexts and model reviews immutable. A model draft does not update plan_candidates,
test_cases or findings. Existing portal behavior preserved.

## Frontend

New page 'Assessment Evidence' appended after existing portal overlays. Use
existing api/route/navigation helpers and delegated listeners; dynamic content
escaped and inert, no inline imported HTML. Applications via /api/applications.
Show operation selection, import XML, evidence record selection, context form,
optional scenario and captured source selector, exact manifest preview, durable
Qwen job status, saved review and export. Source selectors use existing
/api/source-code/captures and capture detail/files for valid node IDs.
Explicit save context precedes review. Readable missing-context state. Poll GET
only while needed; browser refresh resumes job visibility without POST replay.
Avoid automatic network actions or model requests on navigation. Prototype
preview uses fictional evidence and mocked local API only, clearly labeled.
