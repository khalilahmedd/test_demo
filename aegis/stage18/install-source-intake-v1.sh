#!/usr/bin/env bash
# Run this reviewed package on Master01 using the existing kubectl context.
set -Eeuo pipefail
umask 077
TASK_PACKAGE_DIR=$(cd -- "$(dirname -- "$0")" && pwd)
for task_tool in kubectl python3; do
  command -v "$task_tool" >/dev/null || {
    echo "Required command missing: $task_tool" >&2
    exit 1
  }
done
python3 "$TASK_PACKAGE_DIR/verify-package.py" "$TASK_PACKAGE_DIR"
python3 -m compileall -q "$TASK_PACKAGE_DIR/source_intake" "$TASK_PACKAGE_DIR/integration"
if command -v node >/dev/null 2>&1; then
  node --check "$TASK_PACKAGE_DIR/source_intake/source_intake.js"
  node --check "$TASK_PACKAGE_DIR/integration/code_explorer.js"
fi
TASK_CORE_IMAGE=$(kubectl -n kalisec-core get deployment aegis-core \
  -o jsonpath='{.spec.template.spec.containers[?(@.name=="core")].image}')
case "$TASK_CORE_IMAGE" in
  localhost/aegis/core:stage17-code-explorer-v1)
    ;;
  localhost/aegis/core:stage14-qwen3-json-v5|localhost/aegis/core:stage16-private-pdf-v1)
    echo "Installing the packaged Stage17 Code Explorer prerequisite first."
    bash "$TASK_PACKAGE_DIR/prerequisites/stage17/install-code-explorer-v1.sh"
    ;;
  *)
    echo "Unsupported Core image: $TASK_CORE_IMAGE" >&2
    echo "This package requires json-v5, Stage16 PDF, or Stage17 Code Explorer. No application changes were made." >&2
    exit 1
    ;;
esac
TASK_BACKUP_DIR="$HOME/kalil-source-intake-v1-backup-$(date +%Y%m%d-%H%M%S)"
python3 "$TASK_PACKAGE_DIR/integration/deploy_source_intake.py" \
  "$TASK_PACKAGE_DIR/integration" "$TASK_BACKUP_DIR"
echo "Package directory: $TASK_PACKAGE_DIR"
echo "Configure an approved GitLab project with: python3 $TASK_PACKAGE_DIR/configure-gitlab.py --help"
