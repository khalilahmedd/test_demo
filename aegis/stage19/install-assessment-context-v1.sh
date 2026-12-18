#!/usr/bin/env bash
# Run this reviewed package on Master01 after Stage18 is healthy.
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
python3 -m compileall -q "$TASK_PACKAGE_DIR/assessment_context" "$TASK_PACKAGE_DIR/integration"
if command -v node >/dev/null 2>&1; then
  node --check "$TASK_PACKAGE_DIR/assessment_context/assessment_context.js"
fi
TASK_BACKUP_DIR="$HOME/kalil-assessment-context-v1-backup-$(date +%Y%m%d-%H%M%S)"
python3 "$TASK_PACKAGE_DIR/integration/deploy_assessment_context.py" \
  "$TASK_PACKAGE_DIR" "$TASK_BACKUP_DIR"
echo "Verified package directory: $TASK_PACKAGE_DIR"
