# KALIL/SEC Stage 11 — Assessment ownership, deletion safety, clickable dashboard

This is an additive update of the real **v0.2 original blueprint** running in Stage 10, using PostgreSQL only. It does **not** use SQLite and does not reset any existing assessment or inventory.

## User requested fixes

1. **Delete assessment failure**: Stage 10 deletion checks the `assessment.comment_inspections` table, while the Stage 10 grants omitted SELECT on it. Stage 11 adds that permission. Existing org_admin-only authorization, transactional/audited deletion, and refusal to cascade evidence remain unchanged. Since we don't have the actual HTTP status or Core API traceback, this is a suspected contributing failure, not a confirmed root cause. The frontend now displays HTTP status codes for non-JSON errors.
2. **Assessment first, applications second**: `POST /api/assessments` now creates only the parent project; a new `POST /api/applications` registers a Web/REST/SOAP application with a mandatory `project_id`. The application registration dialog selects an existing assessment and the assessment detail page shows all linked applications. Existing records are untouched.
3. **Clickable dashboard cards**: All six metric cards navigate via the existing UI router to Assessments, API Inventory, Findings, Knowledge Base or Retests. Clicking does not invent results; modules without implementation continue to display their explicit staged/not-connected state.

**Additional correction:** OpenAPI/Postman/HAR/WSDL import now asks the analyst to select a specific application if an assessment contains multiple registered apps. Counts for operations/tests aggregate across all applications under the assessment.

## Deploy from Master01

```bash
cd ~
curl -fL https://raw.githubusercontent.com/khalilahmedd/test_demo/kali-sec-installers/aegis/stage11/install-from-github.sh -o install-stage11.sh
chmod +x install-stage11.sh
./install-stage11.sh
```

Requires Stage 10 already running, the existing local Stage 10 OCI image cached on Worker 02, and existing `/api` Ingress route. Installer builds a uniquely tagged Stage 11 image from the local Stage 10 image, avoiding Docker Hub.

It backs up the Stage 10 Core Deployment, web ConfigMap, and Ingress in `~/kalil-stage11-rollback-...` and produces `ROLLBACK.sh`. It only switches the frontend after new API routes load and the new Pod rolls out.

## Verify before making changes to existing records
1. Log in to `https://kalisec.ashalholding.com`. Refresh and verify session persists.
2. Click **Active assessments** dashboard card → should open Assessments. Click **Operations discovered** → API Inventory. Other cards route to their matching pages.
3. Click **New Assessment**. Only a project name is requested. Create one project (do not reuse an existing name).
4. Click a Web Application / REST API / SOAP API tile on the Dashboard. The dialog MUST request an existing parent assessment, app name, target and environment.
5. Register one application. In **Applications**, it must show the selected parent assessment; in the assessment detail, the new application must appear.
6. Try deleting an **empty** assessment (no operations, tests, evidence). Confirm the dialog. Verify an audit event and count change.
7. Try deleting an assessment with imported operations; it should be blocked with HTTP 409 and no data loss.
8. Import inventory under an assessment with multiple applications; you must choose the intended application.

If deletion still fails, immediately run on Master01:
```bash
kubectl -n kalisec-core logs deployment/aegis-core --since=5m --tail=120
```
and use the browser Network tab to capture the DELETE `/api/assessments/{id}` response status/body (redact cookies). Do not delete directly in PostgreSQL.

## Existing assessments
The three preexisting Unified Portal projects are not auto-deduplicated or deleted. Duplicate prevention is retained in the API for new project creation.

## Known limitations
This is a regulated-platform development release, not production-complete. The original prototype's AI planner, Burp Bridge, passive inspection engine, findings editing, and report generation are still gated pending their security, evidence and authorization implementations. The prior cluster DNS/SELinux investigation is also not yet closed.


## 2026-12-17 — Confirmed delete fix (Stage 11 v2)
The user provided a FastAPI traceback from `DELETE /api/assessments/{assessment_id}`:
`psycopg.errors.InsufficientPrivilege: permission denied for table projects` on `SELECT ... FOR UPDATE`.
PostgreSQL requires additional `UPDATE` privilege for locking selects. KALIL/SEC's `aegis_runtime` role intentionally lacks broad `UPDATE` privileges. The confirmed fix removes `FOR UPDATE` from the delete lookup (and `FOR KEY SHARE` from the parent assessment lookup during application registration). Referential integrity is still enforced by PostgreSQL foreign keys and the deletion runs within a transaction with an audit event. No UPDATE permission is granted.

Also removes the locking-select clause from the equivalent `/v1/projects/{project_id}` delete endpoint. The installer now builds an immutable-by-tag `localhost/aegis/core:stage11-delete-fix-v2` image to force a new Kubernetes rollout.

Re-run `install-from-github.sh` to apply v2. If deletion returns another error, inspect backend logs for further database privileges, references, or RLS policies rather than deleting directly in PostgreSQL.
