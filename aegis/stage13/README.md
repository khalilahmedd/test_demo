# KALIL/SEC Stage 13 — Python-based discovery and scenario/payload planning

**Product direction:** Autonomous security assessment orchestration is the primary purpose of KALIL/SEC. Analysts should not need to invent and enter every test manually. Stage 12's manual-result forms are a fallback for documenting independently executed tests, **not** the primary workflow.

This first Python engine creates safe **candidate scenarios and concrete payload-variation templates** without contacting targets. It is deterministic and offline; an LLM is not required or claimed. The original approved v0.2 dashboard design remains intact.

## Architecture

1. **Discover:** Ingest approved, sanitized OpenAPI 3.x JSON, Postman collections, HAR exports, WSDL, or saved HTML forms. Extract methods, paths, operation names and available field names. The standalone CLI saves `endpoints.json`.
2. **Classify:** Apply surface-specific rules for authentication, authorization/BOLA, role restrictions, business-state idempotency, input boundaries, safe SQL probe hypothesis, HTML reflection, CORS, CSRF, SOAP XML robustness and parser behavior. Rules are candidate hypotheses, not findings.
3. **Plan:** Every candidate includes baseline request metadata, changed payload/identity/header, expected secure behavior, prerequisite fixtures, test oracle and an explicit `NOT_EXECUTED` state. The CLI writes `plan.json`, `plan.csv` and `coverage.md`.
4. **Portal integration:** `POST /api/assessments/{id}/plan` examines already imported PostgreSQL operations and stores idempotent draft candidates in `assessment.plan_candidates` (V004). `GET /api/assessments/{id}/plan` lists the candidates including baseline/variation JSON. **AI Planner** screen is now the **Security Scenario Planner** and exposes an on-demand *Suggest scenarios & payloads* button.
5. **Execution (future stage):** Approved isolated workers will capture baseline, submit bounded variations, compare normalized responses, verify authorization and business-state changes, store redacted evidence, and classify outcomes. No such worker is enabled in Stage 13. Future runner must never send requests without explicit scope/test identity/limits/approval.

## Run standalone Python script (no network access)

On a machine with Python 3.10+:

```bash
cd ~/kalil-stage13
python3 kalil_planner.py --input sample-openapi.json --format openapi --output ./out
python3 -m unittest -v test_planner.py
```

Input can be a sanitized `.json`, `.har`, `.wsdl`, `.xml` or `.html` file. Supported `--format` values: `auto`, `openapi`, `postman`, `har`, `wsdl`, `html`.

Output:
- `out/endpoints.json` — normalized discovered operations (no request bodies or header secrets)
- `out/plan.json` — candidate test cases with baseline, payload variation, risk rationale and prerequisites
- `out/plan.csv` — sortable candidate register
- `out/coverage.md` — discovered scope, unexecuted status, unresolved limitations

**Current limitation:** The PostgreSQL Stage 11/12 importer retained method/path/name but did not yet preserve OpenAPI field/schema detail. Therefore the portal planner starts with operation-level tests and marks unknown field mapping explicitly. Standalone CLI reads parameters directly from OpenAPI/Postman/HAR and gives more granular field-level payload suggestions. Parameter schema enrichment of the PG inventory is a separate next-stage task.

## Deploy Stage 13 to your existing RKE2 cluster

Run on Master01:

```bash
cd ~
curl -fL https://raw.githubusercontent.com/khalilahmedd/test_demo/kali-sec-installers/aegis/stage13/install-from-github.sh -o install-stage13.sh
chmod +x install-stage13.sh
./install-stage13.sh
```

The installer supports **either** the healthy Stage 11 `stage11-delete-fix-v2` Core image **or** Stage 12 `stage12-assessment-workflow-v1`, already cached on Worker02. It installs additive V003 + V004 migrations (idempotent), extends the original FastAPI app with the planner and existing assessment/test workflow, and rebuilds a uniquely tagged local image without Docker Hub. The existing frontend/Ingress/Core configs are backed up under `~/kalil-stage13-rollback-*`, with a `ROLLBACK.sh` file. PostgreSQL migrations remain applied after application rollback.

## Portal verification

1. Open `https://kalisec.ashalholding.com` and log in.
2. In an existing assessment, register a Web/REST/SOAP application if necessary and import a **sanitized** OpenAPI, Postman, HAR, or WSDL inventory (no real tokens/passwords).
3. Click **Generate Plan** on the assessment (or open **AI Planner → Suggest scenarios & payloads**).
4. Confirm draft candidates appear, with the exact application, operation, priority, baseline and changed payload instructions.
5. Open **Payload & baseline** to view mutation details, expected behavior and verification steps.
6. Click Generate again: it should report `added: 0` for identical inputs, preserving existing drafts. All cases remain `not_executed`.
7. Confirm no outbound scan traffic is generated, no artificial findings appear, and existing assessment/project records remain intact.

### Security constraints

- Written scope and target authorization are mandatory before future test execution.
- Default behavior: **never send traffic**, never fetch external URLs, never automatically execute Nuclei or payloads.
- Only safe payload templates are proposed, and authorization/business-state tests need isolated identities and disposable fixtures.
- No Python source from uploaded specifications is executed; WSDL DTDs/entities are rejected.
- A generic 500 error, reflection alone, or status 200 alone is **not** evidence of exploitability.
- Scripts do not store HAR bodies, credentials, or authentication headers in output; path-only operation inventory may still contain identifiers, so sanitize input before processing.
- Source code and UI are stage-level, not yet an enterprise-grade autonomous scanner. QA and red-team validation must precede enabling active execution.

## Next engineering sequence

**Stage 14:** persist richer schema/parameter evidence during discovery and auto-generate typed payload variants (JSON/XML/forms, header/query/path/body) mapped to real fields and selected identities; add analyst approval/limits UI. **Stage 15:** sandboxed authorized baseline/variation executor with response differencing, business-state verification, redacted evidence and outcome classification. **Stage 16:** private AI-driven prioritization/critique and reviewed knowledge retrieval, with deterministic safety gates retained.

