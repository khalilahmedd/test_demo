# Stage 06 — Local authentication deployment

The current build exposes a REST API, **not yet an HTML admin login console**.

## Bootstrap
```sh
cd ~/aegis-stage06
BASE=https://raw.githubusercontent.com/khalilahmedd/test_demo/kali-sec-installers/aegis/stage06
curl -fL "$BASE/app.py" -o app.py
curl -fL "$BASE/Dockerfile" -o Dockerfile
curl -fL "$BASE/local/k8s-local.yaml" -o local/k8s-local.yaml
curl -fL "$BASE/local/deploy-local.sh" -o local/deploy-local.sh
curl -fL "$BASE/local/bootstrap-local-user.sh" -o local/bootstrap-local-user.sh
chmod +x local/*.sh
```

Provision the runtime DB account and CA if not already provisioned:
```sh
./local/bootstrap-runtime-db.sh
```
This script expects `aegis-core-runtime` to NOT yet exist. Do not rerun it to rotate credentials.

Provision local identity and password hash (prompts for a password; do NOT place plaintext in shell history):
```sh
./local/bootstrap-local-user.sh
```

Build updated image and load into RKE2 worker-02:
```sh
./local/build-on-cluster.sh
```

Deploy using the previously imported image:
```sh
./local/deploy-local.sh
```
This automatically restarts the single replica to pick up the new image and auth secret.

## Smoke test
```sh
kubectl -n kalisec-core port-forward svc/aegis-core 8080:8080
```
In a second terminal, send a JSON POST request to `http://127.0.0.1:8080/v1/auth/login` with the chosen username and password.
The response contains a bearer token. Use `Authorization: Bearer <token>` for
`GET /v1/projects` and `POST /v1/projects`.
Do not paste tokens or passwords into shared logs/chats.

## Security limitations
- Local single-admin mode is for initial private/development deployment, not enterprise production.
- Password storage uses PBKDF2-HMAC-SHA256 with 600,000 iterations, random salt.
- The running API performs a basic, process-local login lockout; this is not a distributed security control.
- Short-lived HS256 signed JWT tokens have no centralized revocation yet.
- Ingress must use valid TLS, network allowlists where possible, and controller-level rate limiting.
- DB RLS and SQL role checks still protect projects and audit records.
- Future production identity design remains enterprise SSO/MFA/RBAC.
- Rebuild image and restart Deployment when changing app.py.
