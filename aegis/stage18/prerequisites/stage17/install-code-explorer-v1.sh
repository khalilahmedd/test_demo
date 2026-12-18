#!/usr/bin/env bash
# Run from the unpacked, reviewed Stage17 package on Master01.
set -Eeuo pipefail
umask 077
TASK_PACKAGE_DIR=$(cd -- "$(dirname -- "$0")" && pwd)
TASK_SOURCE_DIR="$TASK_PACKAGE_DIR/code_explorer"
TASK_BACKUP_DIR="$HOME/kalil-code-explorer-v1-backup-$(date +%Y%m%d-%H%M%S)"
for task_tool in kubectl python3; do
  command -v "$task_tool" >/dev/null || {
    echo "Required command missing: $task_tool" >&2
    exit 1
  }
done
python3 "$TASK_PACKAGE_DIR/verify-package.py" "$TASK_PACKAGE_DIR"
python3 -m py_compile "$TASK_SOURCE_DIR/code_explorer.py" \
  "$TASK_SOURCE_DIR/architecture_qwen.py" "$TASK_SOURCE_DIR/deploy_code_explorer.py" \
  "$TASK_SOURCE_DIR/rollback_code_explorer.py" "$TASK_SOURCE_DIR/patch_app.py" \
  "$TASK_SOURCE_DIR/smoke_code_explorer.py"
if command -v node >/dev/null 2>&1; then
  node --check "$TASK_SOURCE_DIR/code_explorer.js"
fi
python3 "$TASK_SOURCE_DIR/deploy_code_explorer.py" "$TASK_SOURCE_DIR" "$TASK_BACKUP_DIR"
