# AEGIS/SEC Original Portal v0.4 — Migration Track

## Source identified
The original `paps` implementation is `AEGIS_SEC_Private_Security_Portal_MVP_v0.4_Multilanguage_Comments.zip`, with a Python FastAPI backend, HTML/CSS/JS application and SQLite database. It includes Web/REST/SOAP assessment inventory, OpenAPI/Postman/WSDL/HAR import, rule-based planning, passive analysis, findings, evidence/retests, reports, and curated offline knowledge updates.

**Do not overwrite live Stage 07 yet.** Current live https://kalisec.ashalholding.com uses the separate Stage 06 /v1 PostgreSQL API. The original source uses incompatible /api routes and sqlite3. We need explicit persistence/API migration before cutover.

## Source promotion from recovered ZIP
The original code ZIP is available in the ChatGPT file library as:
`AEGIS_SEC_Private_Security_Portal_MVP_v0.4_Multilanguage_Comments.zip`.
The self-contained preview bundle is available from the current ChatGPT conversation. On a machine with git push access to this repo, extract its `private-security-portal/` source into `aegis/original-portal/` and the `preview/` manifests into `aegis/original-preview/`. Commit them to `kali-sec-installers`.

## Safe preview, no public Ingress
- The preview bundle's `preview/build-and-deploy.sh` builds on RKE2 Worker 02 using the temporary Docker-in-Docker builder and imports into the node's containerd; no private registry.
- It runs one replica with separate ephemeral SQLite and separate randomly generated preview Basic credentials in namespace `kalisec-core`.
- Access only via `kubectl -n kalisec-core port-forward svc/aegis-original-preview 18080:8080` and local SSH forwarding when needed.
- Never use real evidence/assessment data in this disposable preview.

## PostgreSQL convergence work
1. Create versioned migrations aligning original assessments, operations, test plans, findings, evidence, history, passive observations and curated KB with the existing Stage 05 schema.
2. Reuse trusted Stage 06 local login and bearer auth; remove Basic auth from the target unified service.
3. Add tenant-aware row-level policies with restricted runtime roles and proper authorization checks.
4. Implement compatibility `/api/*` routes or update the original frontend to `/v1/*` across all flows.
5. Add functional and tenant isolation tests, offline import validation, evidence lifecycle and signed KB update tests.
6. Switch the existing Ingress root path only after confirming parity, preserving /v1 API and TLS.

No public exposure of original SQLite preview and no deletion of working Stage 07 resources until cutover.
