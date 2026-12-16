# AEGIS/SEC Stage 06 — Core API foundation

This is source code, **not yet a deployed service or enterprise production release**.

## Includes
- OIDC-signed JWT verification (configured issuer, audience, JWKS)
- Trusted organization claim `aegis_org_id` (UUID)
- PostgreSQL transaction-local `aegis.organization_id` setting for existing RLS policies
- Explicit role-assignment checks; projects list/create; audit on creation
- Liveness endpoint; container build recipe

## Security prerequisites
1. Configure approved OIDC IdP: `OIDC_ISSUER`, `OIDC_AUDIENCE`, `OIDC_JWKS_URL`.
2. Establish a trusted identity provider mapping for `aegis_org_id`, rather than a user-controlled claim/header.
3. Provision organization, users and role assignments using a separate protected admin workflow.
4. Run using a dedicated runtime DB role with no SUPERUSER/BYPASSRLS, no DDL grants and no table ownership. The Stage 05 migration credentials are NOT suitable for long-term runtime access.
5. Use a scoped Kubernetes Secret in `kalisec-core` for `DATABASE_URL`. Kubernetes Secrets cannot be referenced across namespaces directly. Do not store the URL or password in git.
6. Use internal CA verification (`sslmode=verify-full`) with trusted certificates in the PostgreSQL connection string. Do not use `sslmode=require` as final TLS posture.
7. Build, scan, sign and push an immutable digest-pinned OCI image into the approved internal registry before deployment.
8. Introduce authentication integration tests, authorization negative tests, tenant isolation tests, backup/DR, network policies, and structured metrics before production acceptance.

## Local build
```sh
docker build -t aegis-core:stage06 .
```

This stage deliberately does not include scanning/execution functionality or a Kubernetes Deployment referencing a non-existent image. Configure the approved IdP, runtime identity, internal registry, and sealed/external secrets first.

## Next stage
Runtime DB role, secure application credential provisioning, CI image publication and Kubernetes deployment with NetworkPolicy and probes.
