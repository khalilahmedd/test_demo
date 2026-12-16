# KALI/SEC Stage 07 Web Dashboard

Adds a browser login screen and project list/create interface to the working Stage 06 local authentication API.

Run on Master01:

```bash
mkdir -p ~/aegis-stage07 && cd ~/aegis-stage07
BASE=https://raw.githubusercontent.com/khalilahmedd/test_demo/kali-sec-installers/aegis/stage07
for file in index.html web.yaml ingress.yaml deploy.sh; do
  curl -fL "$BASE/$file" -o "$file" || exit 1
done
chmod +x deploy.sh
./deploy.sh
```

Then visit https://kalisec.ashalholding.com and sign in with the existing local username/password.

## Architecture
- NGINX unprivileged static frontend in `kalisec-core`
- Existing NGINX Ingress `aegis-core` updated to route /v1 and /health to Core API, / to dashboard
- Existing TLS Secret `ashal-cert` reused
- Single-node, single-replica development deployment; no private registry
- Bearer access token held in memory only, never localStorage or sessionStorage
- No scanning functionality yet; project management only

## Limitations
- nginxinc/nginx-unprivileged:1.27-alpine requires pull access; pin vetted image digest for production.
- Local-auth stage lacks distributed rate limiting, SSO/MFA, centralized JWT revocation.
- Use strict external access controls, Ingress rate limits, and verified TLS.
- Backend authenticated project operations are not covered by the health probe.
