# AEGIS/SEC registry-free RKE2 installation (initial single-node test)

This is a **temporary cluster-native build strategy**, not a production/high-availability
deployment. It uses a short-lived privileged Docker-in-Docker Pod pinned to
`lts-worker-02.ad.ashalholding.com`, builds the source files inside the cluster,
and imports the Docker archive through the RKE2 containerd socket. Image
`localhost/aegis/core:stage06-local` is available **only on Worker 02**.

## 1. Download from GitHub on Master01
```bash
mkdir -p ~/aegis-stage06/local && cd ~/aegis-stage06
BASE=https://raw.githubusercontent.com/khalilahmedd/test_demo/kali-sec-installers/aegis/stage06
for f in app.py requirements.txt Dockerfile; do curl -fL "$BASE/$f" -o "$f"; done
for f in builder-pod.yaml build-on-cluster.sh k8s-local.yaml deploy-local.sh ingress-template.yaml ingress-install.sh; do
  curl -fL "$BASE/local/$f" -o "local/$f"
done
chmod +x local/*.sh
```

## 2. Build inside RKE2, without a registry
```bash
./local/build-on-cluster.sh
```
Requires privileged Pod admission, outbound base-image/package access, enough
worker disk space, and the mounted RKE2 containerd socket. The builder Pod
is removed on success; if it fails, inspect it and delete it after fixing.
Do not expose the builder Pod outside the cluster.

## 3. Runtime PostgreSQL user and Secret
Stage 05's `kalisec-db-app-auth` is a migration/owner identity; do NOT
reuse it as runtime login. Create `aegis_runtime` with no BYPASSRLS,
no table ownership, and minimum grants using `runtime-role.sql`.
Provision a namespace-scoped Secret `aegis-core-runtime` whose
`DATABASE_URL` uses `aegis_runtime` and verify-full TLS.
Secret values and passwords must not be committed to GitHub.
Admin role creation, certificate provisioning and DNS configuration must
be performed against your existing environment.

## 4. Configure OIDC and start API
```bash
export OIDC_ISSUER='https://ACTUAL-IDP/realms/ACTUAL-REALM'
export OIDC_AUDIENCE='aegis-core'
export OIDC_JWKS_URL='https://ACTUAL-IDP/realms/ACTUAL-REALM/protocol/openid-connect/certs'
./local/deploy-local.sh
```
These are **examples only**, not working identity-provider settings.
The actual IdP needs a trusted `aegis_org_id` claim. Access without valid
OIDC tokens remains denied.

## 5. Ingress (proposed hostname, based on Ashal patterns)
```bash
kubectl get ingressclass
kubectl get ingress -A
kubectl get secret -A | grep ashal-cert
```
The old Ashal workloads used nginx and `ashal-cert`, but this new RKE2 cluster
may have Traefik. Create a DNS record for the **proposed**
`aegis.ashalholding.com` pointing to an existing reachable ingress entrypoint.
Create/copy `ashal-cert` into `kalisec-core` using authorized certificate
management and confirm the certificate SAN covers this host; Kubernetes TLS
Secrets are namespace-local. Reusing an existing secret from another namespace
requires secure key handling and is not automatic.

```bash
export INGRESS_CLASS=nginx   # or traefik, according to installed IngressClass
export HOST=aegis.ashalholding.com
export CERT_HOST_VERIFIED=yes  # only after manual SAN verification
./local/ingress-install.sh
```

Ingress template contains an NGINX-specific annotation; Traefik will ignore it.
Enforce HTTPS redirects at the actual ingress controller or load balancer.

## Inspect
```bash
kubectl -n kalisec-core get deploy,pods,svc,ingress -o wide
kubectl -n kalisec-core logs deploy/aegis-core --tail=80
kubectl -n kalisec-core port-forward svc/aegis-core 8080:8080
# in another terminal: curl -fsS http://localhost:8080/health/live
```

## Notes
- This image is only on Worker 02, so the Deployment has one replica, pinned to that node,
  and imagePullPolicy Never; high availability is not yet provided.
- The previous Worker 01 DNS failure is not fixed by this setup.
- Building code inside the production cluster via a privileged builder is a
  temporary exception; secure build infrastructure and image scanning/signing
  are required for production readiness.
- No actual Ashal TLS certificate, OIDC realm, or DNS record has been
  created by these GitHub files.
