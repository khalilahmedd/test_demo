#!/usr/bin/env bash
# KALIL/SEC Stage 13: deterministic Python API/web scenario planning + original portal.
# Execute on Master01 in extracted package directory; no SQLite and no Docker Hub.
set -euo pipefail
cd "$(dirname "$0")"
NS=kalisec-core
DATA_NS=kalisec-data
BUILDER=kalil-stage14-image-builder
BASE_IMAGE=localhost/aegis/core:stage11-delete-fix-v2
NEW_IMAGE=localhost/aegis/core:stage14-qwen3-reasoner-v1
REPO=https://raw.githubusercontent.com/khalilahmedd/test_demo/kali-sec-installers/aegis
BK="$HOME/kalil-stage14-rollback-$(date +%Y%m%d-%H%M%S)"
TMP=$(mktemp -d)
CREATED_BUILDER=0
cleanup(){
 if [[ "$CREATED_BUILDER" == 1 ]]; then
  kubectl -n "$NS" delete pod "$BUILDER" --ignore-not-found=true --wait=false >/dev/null 2>&1 || true
 fi
 rm -rf "$TMP"
}
trap cleanup EXIT
mkdir -p "$BK"
echo "Backing up currently running previous Core configuration: $BK"
kubectl -n "$NS" get cm kalisec-web-html -o yaml > "$BK/web-configmap.yaml"
kubectl -n "$NS" get deploy aegis-core -o yaml > "$BK/core-deployment.yaml"
kubectl -n "$NS" get ingress aegis-core -o yaml > "$BK/ingress.yaml"
OLD_IMAGE=$(kubectl -n "$NS" get deploy aegis-core -o jsonpath='{.spec.template.spec.containers[?(@.name=="core")].image}')
cat > "$BK/previous-image" <<< "$OLD_IMAGE"
echo "Checking Stage14 source files..."
case "$OLD_IMAGE" in
  localhost/aegis/core:stage11-delete-fix-v2|localhost/aegis/core:stage12-assessment-workflow-v1|localhost/aegis/core:stage13-python-planner-v1)
    BASE_IMAGE="$OLD_IMAGE"
    ;;
  *)
    echo "Expected Stage11, Stage12, or Stage13 Core image; found $OLD_IMAGE." >&2
    exit 1
    ;;
esac
test -s portal/index.html && test -s portal/styles.css && test -s portal/app.js && test -s compat.py && test -s workflow.py && test -s V003__findings.sql && test -s V004__candidate_plans.sql && test -s api_planner.py && test -s kalil_planner.py && test -s ai_reasoner.py
echo "Performing Python syntax checks before touching PostgreSQL..."
python3 -m py_compile compat.py workflow.py api_planner.py kalil_planner.py ai_reasoner.py
if command -v node >/dev/null 2>&1; then node --check portal/app.js; fi
if kubectl -n "$NS" get pod "$BUILDER" >/dev/null 2>&1; then
 echo "Pod $BUILDER already exists; inspect/delete it manually before running." >&2; exit 1
fi
# V004 stores draft scenario candidates only; active execution is not enabled.
PRIMARY=$(kubectl -n "$DATA_NS" get cluster kalisec-pg -o jsonpath='{.status.currentPrimary}')
test -n "$PRIMARY"
echo "Applying additive V003 findings schema (if not already installed)..."
kubectl -n "$DATA_NS" exec -i "$PRIMARY" -c postgres -- \
  psql -U postgres -d kalisec -X -v ON_ERROR_STOP=1 -1 < V003__findings.sql
echo "Applying V004 candidate-plan schema (no active scanning)..."
kubectl -n "$DATA_NS" exec -i "$PRIMARY" -c postgres -- \
  psql -U postgres -d kalisec -X -v ON_ERROR_STOP=1 -1 < V004__candidate_plans.sql
echo "V003/V004 applied; existing assessment data preserved."

curl -fsSL "$REPO/stage06/app.py" -o "$TMP/app.py"
printf '\nfrom compat import install as install_blueprint_compat\ninstall_blueprint_compat(app)\nfrom compat import install_import\ninstall_import(app)\nfrom workflow import install_workflow\ninstall_workflow(app)\nfrom api_planner import install_planner\ninstall_planner(app)\nfrom ai_reasoner import install_ai\ninstall_ai(app)\n' >> "$TMP/app.py"
cp compat.py "$TMP/compat.py"
cp workflow.py "$TMP/workflow.py"
cp api_planner.py "$TMP/api_planner.py"
cp kalil_planner.py "$TMP/kalil_planner.py"
cp ai_reasoner.py "$TMP/ai_reasoner.py"
cat > "$TMP/Dockerfile" <<EOF
FROM $BASE_IMAGE
COPY --chown=999:999 app.py /app/app.py
COPY --chown=999:999 compat.py /app/compat.py
COPY --chown=999:999 workflow.py /app/workflow.py
COPY --chown=999:999 api_planner.py /app/api_planner.py
COPY --chown=999:999 kalil_planner.py /app/kalil_planner.py
COPY --chown=999:999 ai_reasoner.py /app/ai_reasoner.py
USER 999:999
EOF
# Existing RKE2 builder manifest with a different Pod name, no external pull.
curl -fsSL "$REPO/stage06/local/builder-pod.yaml" -o "$TMP/builder-pod.yaml"
sed -i "s/name: aegis-image-builder/name: $BUILDER/g" "$TMP/builder-pod.yaml"
kubectl -n "$NS" apply -f "$TMP/builder-pod.yaml"
CREATED_BUILDER=1
kubectl -n "$NS" wait --for=condition=Ready "pod/$BUILDER" --timeout=240s
for i in $(seq 1 40); do
  if kubectl -n "$NS" exec "$BUILDER" -- docker info >/dev/null 2>&1; then break; fi
  sleep 3
done
kubectl -n "$NS" exec "$BUILDER" -- docker info >/dev/null
kubectl --request-timeout=10m -n "$NS" exec "$BUILDER" -- \
  ctr --address /host-containerd.sock -n k8s.io images export /tmp/kalil-base.tar "$BASE_IMAGE"
kubectl --request-timeout=10m -n "$NS" exec "$BUILDER" -- docker load -i /tmp/kalil-base.tar
kubectl -n "$NS" exec "$BUILDER" -- mkdir -p /workspace
kubectl -n "$NS" cp "$TMP/app.py" "$BUILDER:/workspace/app.py"
kubectl -n "$NS" cp "$TMP/compat.py" "$BUILDER:/workspace/compat.py"
kubectl -n "$NS" cp "$TMP/workflow.py" "$BUILDER:/workspace/workflow.py"
kubectl -n "$NS" cp "$TMP/api_planner.py" "$BUILDER:/workspace/api_planner.py"
kubectl -n "$NS" cp "$TMP/kalil_planner.py" "$BUILDER:/workspace/kalil_planner.py"
kubectl -n "$NS" cp "$TMP/ai_reasoner.py" "$BUILDER:/workspace/ai_reasoner.py"
kubectl -n "$NS" cp "$TMP/Dockerfile" "$BUILDER:/workspace/Dockerfile"
kubectl --request-timeout=30m -n "$NS" exec "$BUILDER" -- \
  docker build --network=none --pull=false -t "$NEW_IMAGE" /workspace
kubectl --request-timeout=10m -n "$NS" exec "$BUILDER" -- sh -ec \
  'docker save -o /tmp/kalil-stage14.tar localhost/aegis/core:stage14-qwen3-reasoner-v1 && ctr --address /host-containerd.sock -n k8s.io images import /tmp/kalil-stage14.tar'

# First deploy only backend, verify new routes before modifying user-facing interface.
kubectl -n "$NS" set image deployment/aegis-core core="$NEW_IMAGE"
kubectl -n "$NS" rollout status deployment/aegis-core --timeout=300s
kubectl -n "$NS" exec deployment/aegis-core -- python -c \
 'from app import app; req={"/api/overview","/api/assessments","/api/applications","/api/knowledge","/api/tests","/api/tests/{test_id}","/api/findings","/api/findings/{finding_id}","/api/report/{assessment_id}","/api/assessments/{assessment_id}/plan","/api/assessments/{assessment_id}/ai-plan","/api/ai/status"}; paths={r.path for r in app.routes}; assert req.issubset(paths),req-paths; print("Blueprint PostgreSQL API routes loaded")'

echo "Preserving existing /api Ingress routing and TLS..."
kubectl -n "$NS" get ingress aegis-core -o jsonpath='{range .spec.rules[*].http.paths[*]}{.path}{"\n"}{end}' | grep -qx /api || {
 echo "Expected /api Ingress route missing. Stage12 must be deployed first." >&2; exit 1
}
echo "Publishing exact original blueprint assets with KALIL/SEC + PostgreSQL adaptations..."
kubectl -n "$NS" create configmap kalisec-web-html \
 --from-file=index.html=portal/index.html \
 --from-file=styles.css=portal/styles.css \
 --from-file=app.js=portal/app.js \
 --from-file=sample-knowledge-bundle.json=portal/sample-knowledge-bundle.json \
 --dry-run=client -o yaml | kubectl apply -f -
kubectl -n "$NS" rollout restart deployment/kalisec-web
kubectl -n "$NS" rollout status deployment/kalisec-web --timeout=300s
cat > "$BK/ROLLBACK.sh" <<EOF
#!/usr/bin/env bash
set -euo pipefail
kubectl -n kalisec-core set image deployment/aegis-core core="$OLD_IMAGE"
kubectl -n kalisec-core rollout status deployment/aegis-core --timeout=300s
kubectl -n kalisec-core apply -f "$BK/web-configmap.yaml"
kubectl -n kalisec-core apply -f "$BK/ingress.yaml"
kubectl -n kalisec-core rollout restart deployment/kalisec-web
kubectl -n kalisec-core rollout status deployment/kalisec-web --timeout=300s
EOF
chmod +x "$BK/ROLLBACK.sh"
echo "Stage14 backend and original portal deployed: https://kalisec.ashalholding.com"
echo "Qwen3 is disabled by default. Configure the private inference Service and deployment env separately."
echo "Rollback: $BK/ROLLBACK.sh"