# Stage 08 — Advanced AEGIS/SEC portal integration (in progress)

The original dashboard in the user's localhost screenshot is the **product blueprint**. Its v0.4 code is contained in the recovered chat archive `AEGIS_SEC_Original_Portal_Migration_Preview.zip` (not committed to GitHub yet). It is a FastAPI+SQLite self-contained prototype with 12 knowledge source groups, assessments, applications, REST/SOAP/Web inventory, passive inspector, comments inspector, findings, reports and retests.

## Current state
- Stage 05 PostgreSQL HA, vector, RLS is installed.
- Stage 06 Core API uses local authentication, existing PostgreSQL and Stage 07 secure cookie update.
- Stage 07 minimal web dashboard remains the currently exposed Ingress.
- Original v0.4 code is **not deployed**; it was intended as the original interface/functional reference.
- The v0.4 SQLite API and Stage 06 PostgreSQL API are incompatible.
- Do not switch Ingress to the original SQLite app or copy the frontend without matching APIs.

## Work implemented in this stage
- `V002__advanced_portal.sql` adds versioned tenant-isolated PostgreSQL domain tables for applications, operations, test cases, passive observations and comment inspection, plus curated knowledge records.
- Existing V001 tables and API are not dropped or changed.
- This SQL is source for future migrations and **has not been applied to the cluster**.

## After migration
1. Publish the recovered original source through its `publish-to-github.sh` from a Git-authenticated machine.
2. Create explicit migration Job based on Stage 05 after reviewing V002 permissions, uniqueness and RLS.
3. Port original /api backend functions one by one into the trusted Stage 06 service, with tenant isolation, audit and authorization checks.
4. Implement session-authenticated advanced frontend with navigation and real endpoints. Preserve HttpOnly cookie and per-request CSRF protection.
5. Build via RKE2 Worker 02 as a temporary lab solution and test imports, plans, evidence, reports and isolation.
6. Preserve old web Deployment and ingress for rollback; only then switch / to new frontend.

## Security gates
- Active scanning is not enabled by the presence of the UI. Authorization approval required.
- Imported files/knowledge are untrusted: enforce size/type constraints, parser sandboxing, provenance checks and offline ingestion.
- `knowledge.records` requires separate administrator-managed write grants.
- No raw secrets or sensitive evidence in Git.
- Existing Worker 02 DNS issue and Internet dependency of image builds must be resolved before availability claims.
