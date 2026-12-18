#!/usr/bin/env bash
# Add the missing private PDF library to an existing Stage19 deployment.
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
python3 -m compileall -q "$TASK_PACKAGE_DIR/pdf_library" "$TASK_PACKAGE_DIR/integration"
if command -v node >/dev/null 2>&1; then
  node --check "$TASK_PACKAGE_DIR/pdf_library/report_library.js"
fi
TASK_BACKUP_DIR="$HOME/kalil-stage19-private-pdf-v2-backup-$(date +%Y%m%d-%H%M%S)"
python3 "$TASK_PACKAGE_DIR/integration/deploy_private_pdf.py" "$TASK_PACKAGE_DIR" "$TASK_BACKUP_DIR"
echo "Verified package directory: $TASK_PACKAGE_DIR"
