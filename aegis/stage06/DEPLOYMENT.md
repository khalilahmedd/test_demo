# Stage 06 Deployment — AEGIS/SEC Core

Stage 05 migration is complete. Stage 06 source is not automatically built/deployed.

## 1. Provision the runtime database role (administrative operation)
Create `aegis_runtime` with strong, secret-managed credentials. Set `NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE`. Do not use the Stage 05 schema owner as the application's runtime account.
Apply `runtime-role.sql` to the `kalisec` database using a privileged administrator connection.
The runtime role must not own tables, and all tenant-scoped tables should have FORCE ROW LEVEL SECURITY (as in V001).

## 2. Build and publish image
From this folder on a host with Docker/BuildKit and access to an approved internal registry:
```bash
docker build -t REGISTRY/aegis/core:stage06 .
docker push REGISTRY/aegis/core:stage06
docker buildx imagetools inspect REGISTRY/aegis/core:stage06
```
Scan and approve the pushed image, and obtain its `REGISTRY/aegis/core@sha256:<digest>` reference. Ensure every cluster node can reach the registry and image pull credentials are configured.

## 3. Provision configuration
Configure a supported OIDC issuer with JWT access tokens, published JWKS, issuer/audience claims, and a trusted `aegis_org_id` claim. A frontend is not included.

Create the namespace-scoped `aegis-core-runtime` Kubernetes Secret through your approved secret provisioning system. It must contain `DATABASE_URL` with an authenticated connection to `kalisec-pg-rw.kalisec-data.svc.cluster.local:5432/kalisec` and verified CA (sslmode=verify-full); keep passwords out of git, terminal history and logs.

## 4. Deploy
```bash
export IMAGE_DIGEST='REGISTRY/aegis/core@sha256:...'
export OIDC_ISSUER='https://idp.example.internal/realms/aegis'
export OIDC_AUDIENCE='aegis-core'
export OIDC_JWKS_URL='https://idp.example.internal/realms/aegis/protocol/openid-connect/certs'
./deploy.sh
```
Replace placeholder values with actual infrastructure. This deploys a ClusterIP only; no public Ingress.

## 5. Review
```bash
kubectl -n kalisec-core get deploy,pods,svc
kubectl -n kalisec-core rollout status deploy/aegis-core
kubectl -n kalisec-core logs deploy/aegis-core --tail=80
```
The liveness endpoint does not validate database availability or OIDC.
Before production, add private-registry pull configuration, network policies, verified TLS to JWKS and database, external-secret rotation, CI tests, user/tenant provisioning, verified audit recording, monitoring, and backup/restore testing.
