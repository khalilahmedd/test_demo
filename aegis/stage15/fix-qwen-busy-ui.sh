#!/usr/bin/env bash
# KALIL/SEC Qwen3 concurrency and reverse-proxy timeout UI fix.
# Changes only frontend app.js and existing application Ingress timeouts.
# Does not touch the Core image, PostgreSQL or model deployment.
set -euo pipefail
NS=kalisec-core
INGRESS=aegis-core
BASE=https://raw.githubusercontent.com/khalilahmedd/test_demo/kali-sec-installers/aegis/stage14/app.js
BK="$HOME/kalil-qwen-busy-ui-backup-$(date +%Y%m%d-%H%M%S)"
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
mkdir -p "$BK"
kubectl -n "$NS" get cm kalisec-web-html -o yaml > "$BK/web-configmap.yaml"
kubectl -n "$NS" get ingress "$INGRESS" -o yaml > "$BK/ingress.yaml"
curl -fsSL "$BASE" -o "$TMP/app.js"
if command -v node >/dev/null 2>&1; then node --check "$TMP/app.js"; fi
grep -Fq 'Qwen3 busy: queueing operation' "$TMP/app.js" || {
  echo "Expected bounded busy retry handler not found" >&2; exit 1;
}
python3 - "$TMP/app.js" "$TMP/patch.json" <<'PY'
import json,pathlib,sys
src=pathlib.Path(sys.argv[1]).read_text()
pathlib.Path(sys.argv[2]).write_text(json.dumps({"data":{"app.js":src}}))
PY
cat > "$BK/ROLLBACK.sh" <<EOF
#!/usr/bin/env bash
set -euo pipefail
kubectl -n $NS apply -f "$BK/ingress.yaml"
kubectl -n $NS apply -f "$BK/web-configmap.yaml"
kubectl -n $NS rollout restart deployment/kalisec-web
kubectl -n $NS rollout status deployment/kalisec-web --timeout=180s
EOF
chmod +x "$BK/ROLLBACK.sh"
echo "Configuring bounded timeouts for CPU inference..."
kubectl -n "$NS" annotate ingress "$INGRESS" \
 nginx.ingress.kubernetes.io/proxy-read-timeout="420" \
 nginx.ingress.kubernetes.io/proxy-send-timeout="420" \
 --overwrite
echo "Publishing Qwen3 busy-retry UI..."
kubectl -n "$NS" patch cm kalisec-web-html --type merge --patch-file "$TMP/patch.json"
kubectl -n "$NS" rollout restart deployment/kalisec-web
kubectl -n "$NS" rollout status deployment/kalisec-web --timeout=180s
echo "Frontend busy retry and NGINX timeout settings applied."
echo "Rollback: $BK/ROLLBACK.sh"
echo "Verify with: kubectl -n $NS get ingress $INGRESS -o yaml | grep proxy-"
