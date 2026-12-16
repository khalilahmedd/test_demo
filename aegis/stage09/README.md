# Stage 09 — AEGIS/SEC advanced portal shell + live inventory

Stage 09 replaces the minimal Stage 07 frontend with a richer portal inspired by the user's **original local v0.4 AEGIS/SEC blueprint** (sidebar, palette, Knowledge Base grid), using the existing enterprise PostgreSQL/RLS Core API.

**Important:** The visual shell here is a first native PostgreSQL implementation modeled on the blueprint, not a claim that the entire original v0.4 FastAPI/SQLite backend has been migrated.

## Functional in Stage 09
- Authentication restored across browser refresh via Stage 07 HttpOnly cookie implementation.
- Dashboard with live counts of projects, applications, inventory operations, test cases.
- Assessments: list and create real PostgreSQL-backed assessment projects.
- Applications + filtered Web/REST/SOAP views: list and create records scoped to an assessment project.
- API inventory: list and manually register REST/SOAP operations.
- Knowledge Base: show the 12 planned vetted source groups, read approved import counts from `knowledge.sources`/`knowledge.records`. No automatic fetch or execution.
- Settings: read-only deployment status and known constraints.

## Deliberately not implemented yet
The navigation includes future modules: Burp Bridge, Passive Inspector, AI Planner, Findings, Reports, Retests. Their views disclose that they are not yet operational. Automated importers, active scans, agentic testing and trusted AI inference are NOT enabled. No simulated findings.

## GitHub source changes
- `aegis/stage06/app.py`: `/v1/portal/overview`, `/v1/applications`, `/v1/inventory`, `/v1/knowledge/sources`; tenant-scoped RLS, role authorization, create audit.
- `aegis/stage09/index.html`: responsive advanced portal frontend.
- `aegis/stage09/runtime-grants.sql`: least-privilege table grants for `aegis_runtime`.
- `aegis/stage09/deploy.sh`: master01 deployment script.

## Install on Master01

```bash
mkdir -p ~/aegis-stage09 && cd ~/aegis-stage09
curl -fL https://raw.githubusercontent.com/khalilahmedd/test_demo/kali-sec-installers/aegis/stage09/deploy.sh -o deploy.sh
chmod +x deploy.sh
./deploy.sh
```

The deployment requires the already successful V002 migration and the existing Worker02 local OCI images. It builds without downloading `python:3.12-slim` from Docker Hub. It temporarily creates the privileged `aegis-image-builder` Pod; the offline helper deletes it on success. Ensure the temporary Pod is removed after any unsuccessful build.

## Verification
1. Confirm `kubectl -n kalisec-core rollout status deploy/aegis-core` and `deploy/kalisec-web`.
2. Open `https://kalisec.ashalholding.com`, sign in, refresh and confirm session retention.
3. Create a project, add one application, register a REST/SOAP operation.
4. Confirm counts in Dashboard, Web/REST/SOAP views and API Inventory.
5. Check `kubectl -n kalisec-core logs deployment/aegis-core --tail=100` for any errors.
6. Validate RLS boundary and application role checks before production.

## Rollback
`deploy.sh` writes a dated backup directory under `~/aegis-stage09-rollback-*` including the previous `index.html`, API Deployment YAML, Ingress YAML and old image tag. After deployment the directory contains `ROLLBACK.txt` with exact instructions to restore the previous web ConfigMap and Core API image. V002 data is preserved.
 
## Security status
This is **not** an enterprise production-ready release yet. The Stage 06 local single-user auth, in-process lockout counter, unrevocable JWT before expiry, absence of SSO/MFA, incomplete object/evidence store, and local-image-on-single-worker limitation must be addressed before regulated production use. SELinux was changed manually during DNS diagnostics; the root cause is not proven, and enforcing mode should eventually be restored with an approved networking fix.
