#!/usr/bin/env bash
# Forward upgrade: complete the private PDF prerequisite, then add Settings and Report Knowledge.
set -Eeuo pipefail
umask 077
TASK_PACKAGE_DIR=$(cd -- "$(dirname -- "$0")" && pwd)
for task_tool in kubectl python3; do
  command -v "$task_tool" >/dev/null || {
    echo "Required command missing: $task_tool"
    exit 1
  }
done
python3 "$TASK_PACKAGE_DIR/verify-package.py" "$TASK_PACKAGE_DIR"
printf '%s\n' 'Installer revision: stage20-service-account-compat-v1'
python3 -m compileall -q "$TASK_PACKAGE_DIR/integrations" "$TASK_PACKAGE_DIR/integration" "$TASK_PACKAGE_DIR/context_bridge"
if command -v node >/dev/null 2>&1; then
  node --check "$TASK_PACKAGE_DIR/integrations/integrations.js"
  node --check "$TASK_PACKAGE_DIR/integrations/report_context.js"
fi
TASK_CORE_IMAGE=$(kubectl --request-timeout=30s -n kalisec-core get deployment aegis-core \
  -o jsonpath='{.spec.template.spec.containers[?(@.name=="core")].image}')
printf 'Current Core image: %s\n' "$TASK_CORE_IMAGE"
case "$TASK_CORE_IMAGE" in
  localhost/aegis/core:stage19-assessment-context-v1)
    echo "Installing the verified forward private PDF prerequisite first. Its separate rollback will be printed."
    bash "$TASK_PACKAGE_DIR/prerequisites/stage19-pdf/install-private-pdf-v2.sh"
    ;;
  localhost/aegis/core:stage19-private-pdf-v2)
    echo "Private PDF v2 prerequisite image found; the deployment will verify its runtime."
    ;;
  localhost/aegis/core:stage20-integrations-v1)
    echo "Stage20 is already present. Checking rollouts; UI acceptance is still required."
    kubectl -n kalisec-core rollout status deployment/aegis-core --timeout=300s
    kubectl -n kalisec-core rollout status deployment/kalisec-web --timeout=300s
    exit 0
    ;;
  *)
    printf 'Unsupported starting image: %s\n' "$TASK_CORE_IMAGE"
    echo "This package supports Stage19 assessment-context-v1 or Stage19 private-pdf-v2. It does not install old Stage15/16 over newer releases."
    exit 1
    ;;
esac
TASK_BACKUP_DIR="$HOME/kalil-stage20-integrations-v1-backup-$(date +%Y%m%d-%H%M%S)"
python3 "$TASK_PACKAGE_DIR/integration/deploy_integrations.py" "$TASK_PACKAGE_DIR" "$TASK_BACKUP_DIR"
echo "Verified package directory: $TASK_PACKAGE_DIR"
echo "Hard-refresh the portal. Open Settings > GitLab, and Knowledge Base > Private report library followed by Report Knowledge."
