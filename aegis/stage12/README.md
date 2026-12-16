# KALIL/SEC Stage 12 — real manual assessment register, findings and draft reports

This expands the working Stage 11 portal and preserves its original user-approved v0.2 dashboard design. PostgreSQL 18 is the only database. Existing projects, applications, operations and session settings are unchanged.

## Functional scope (implemented in this release)

- **Security Test Register:** create manual test cases under the selected assessment and application, optionally linking to an operation. All statuses are tracked: `Not Tested`, `PASS`, `FAIL`, `Needs Confirmation`, `Inconclusive`, `Skipped`. Updates preserve observations and are audited. PASS/FAIL require a meaningful observed result or sanitized evidence reference.
- **Findings:** create an analyst-reviewed observation under an assessment with status `Needs Confirmation` by default. Statuses are `Open`, `Needs Confirmation`, `Retest Pending`, `Fixed`, `Accepted Risk`, and `False Positive`; category, severity, description and remediation are persisted in `assessment.findings` behind tenant RLS. A confirmed Open finding requires at least a substantive evidence summary; this does NOT automatically prove the issue.
- **Reports:** view or download per-assessment draft Markdown including applications, all manual test outcomes (including uncertain/skipped) and analyst findings. Exports are labeled DRAFT and must be reviewed before distribution.
- **Retest Queue:** findings moved to Retest Pending appear dynamically. Status changes are audited, not automatically verified.
- **Dashboard:** overview findings and retest counters derive from the PostgreSQL tables; no synthetic vulnerability records are used.
- **Assessment Detail:** shows all applications and aggregates manual test and finding records for the project.

## Explicitly not implemented in Stage 12
- Automated active testing, verified business-state replay, automated AI execution, Burp Montoya integration, Nuclei execution, passive HTML/HAR vulnerability confirmation.
- Evidence attachments, encrypted object storage, external synchronization, SSO/MFA and approved offline knowledge update engine. These require separate security and governance design.
- Automated evidence classification or claims that a detected issue is exploitable.

## Database

`V003__findings.sql` is an **additive, idempotent migration** creating `assessment.findings`, with organization-scoped RLS and foreign keys to assessment projects and applications. Grants only the runtime's SELECT/INSERT/UPDATE permissions on `assessment.test_cases` and `assessment.findings`; no UPDATE on `assessment.projects`.

## Deploy on Master01 (Stage 11 must be healthy)

```bash
cd ~
curl -fL https://raw.githubusercontent.com/khalilahmedd/test_demo/kali-sec-installers/aegis/stage12/install-from-github.sh -o install-stage12.sh
chmod +x install-stage12.sh
./install-stage12.sh
```

The installer applies V003 as the database administrator, rebuilds the Core API from the cached `localhost/aegis/core:stage11-delete-fix-v2` Worker02 image without Docker Hub, checks registered routes, and only then updates the frontend. It stores rollback configs in `~/kalil-stage12-rollback-YYYYMMDD-HHMMSS/ROLLBACK.sh`.

Database migrations are **forward-only**; the rollback restores the old image/frontend/Ingress but leaves the additive findings table intact.

## Validation checklist

1. `kubectl -n kalisec-core rollout status deployment/aegis-core` and `deployment/kalisec-web`.
2. Open `https://kalisec.ashalholding.com`, authenticate, refresh the browser.
3. Create or select an assessment with a registered application, then use **Manual Test**. Choose the application; enter title, priority, category, expected behavior and observed outcome. Save as `Needs Confirmation`.
4. Open **Notes** on the test; set PASS/FAIL with a substantive observation; save and refresh to verify persistence. Test that PASS without observation is rejected.
5. Open **Findings → New Finding**. Store an evidence summary and create `Needs Confirmation`. Set `Retest Pending` and confirm it appears in **Retests**.
6. Open **Reports**, download Markdown for the assessment, and confirm the report contains all executed manual tests (including PASS/FAIL/uncertain) and the finding status.
7. Confirm the Dashboard findings/retest counts reflect stored data.
8. Verify an unrelated organization's records are inaccessible in a dedicated multi-tenant authorization test before production use.

If the API fails:
```bash
kubectl -n kalisec-core logs deployment/aegis-core --since=5m --tail=120
```

Do not manually delete rows or bypass RLS to repair an assessment.

**Development release only:** Session auth still uses a local admin account. Production work includes OIDC/MFA, evidence immutability, review/approval workflow and application ownership policies.
