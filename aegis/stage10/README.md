# KALIL/SEC Stage 10 — original v0.2 blueprint / PostgreSQL integration

This package incorporates the user-approved source from `AEGIS_SEC_Private_Security_Portal_MVP_v0.2_Passive_Inspector(1).zip`. It keeps the original dashboard's HTML/CSS/JS composition, cards and side navigation. It **does not install or reference SQLite**, and it never imports synthetic demo data. The backend is the existing Stage09 FastAPI Core service using PostgreSQL HA and tenant RLS.

## Supported in this cutover
- Secure login and refresh persistence through existing same-origin HttpOnly session cookies.
- Actual blueprint Dashboard, Assessments, Applications, API Inventory, Web/REST/SOAP, Knowledge Base UI.
- Read existing Stage08 projects and inventory from PostgreSQL.\n- Import bounded OpenAPI/Postman/HAR/WSDL inventory directly into PostgreSQL; raw source files are not stored.
- Import bounded (2 MB) OpenAPI JSON, Postman JSON, HAR JSON and WSDL inventory into normalized PostgreSQL operations (raw files not saved).
- Create Web/REST/SOAP assessments in PostgreSQL (creates a project plus initial application), with API-side normalized duplicate-name rejection and transactional audit.
- Delete empty assessments with confirmation, admin-only authorization, and audit. Existing records with inventory/tests/evidence cannot be deleted; not cascaded.
- Read registered test cases and passive observations. Counts of findings remain 0 until the actual Findings domain is implemented.

## Not connected — intentionally blocked
- Synthetic demo loader, live Burp Bridge (HAR file inventory import is supported), passive inspection execution, AI planner, creating/editing findings/tests, knowledge bundle ingestion, report generation.
- Visual architecture status components are labels, not live monitoring telemetry.

## Deploy directly from GitHub (Master01)

```bash
curl -fL https://raw.githubusercontent.com/khalilahmedd/test_demo/kali-sec-installers/aegis/stage10/install-from-github.sh -o install-from-github.sh
chmod +x install-from-github.sh
./install-from-github.sh
```

This installer downloads the complete, now-committed Stage10 source. The deployment uses Worker02's cached OCI image, preserving the old frontend and API until the new API route check passes.

## Deploy from the optional ZIP
Copy/extract this package to Master01. From its directory:

```bash
chmod +x deploy-stage10.sh
./deploy-stage10.sh
```

The script reads the existing Stage09 Core source directly from the repository, appends `compat.py`, builds on Worker02 from an existing RKE2 local OCI base image (Docker Hub not required), validates the new API routes, then patches the existing Ingress with a `/api` prefix and publishes the original frontend assets via the existing `kalisec-web` NGINX ConfigMap. It **does not apply new migrations** or overwrite Stage08 tables. It saves the old deployment and ConfigMap to a dated backup directory and prints a rollback script path.

## GitHub
The full Stage10 source is already published in `khalilahmedd/test_demo`, branch `kali-sec-installers`, under `aegis/stage10/`. The optional package includes a publishing helper for source maintenance. Do not commit secrets or real assessment evidence.

## Security notes
- No SQLite production use.
- The existing Stage06 local admin and JWT session are not a substitute for production SSO/MFA and revocation.
- Database identity enforcement remains server-side and tenant-scoped.
- The temporary privileged builder mounts the host containerd socket and must be removed after use.
- Returning to SELinux Enforcing is still necessary after proper DNS troubleshooting.