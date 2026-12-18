#!/usr/bin/env bash
# Run on Master01. Downloads only pinned application sources and one pinned wheel.
# Application sources are pinned to the reviewed immutable source commit below.
set -Eeuo pipefail
umask 077
SOURCE_COMMIT=dccf8a5d19776e66448cd9ba4ac7007a4679e7b0
TASK_SOURCE_BASE="https://raw.githubusercontent.com/khalilahmedd/test_demo/$SOURCE_COMMIT/aegis/stage16/pdf_library"
TASK_TEMP_DIR=$(mktemp -d)
TASK_BACKUP_DIR="$HOME/kalil-private-pdf-v1-backup-$(date +%Y%m%d-%H%M%S)"
trap 'rm -rf "$TASK_TEMP_DIR"' EXIT
for task_tool in curl kubectl python3; do
  command -v "$task_tool" >/dev/null || {
    echo "Required command missing: $task_tool" >&2
    exit 1
  }
done
echo 'Preparing the private PDF report-library increment...'
for task_file in report_library.py pdf_worker.py report_library.js \
  V005__private_report_library.sql dependency-lock.json requirements-pdf.txt \
  deploy_pdf_library.py rollback_pdf_library.py patch_app.py \
  smoke_pdf_library.py wait_for_idle.py; do
  curl -fsSL --retry 2 --connect-timeout 20 --max-time 180 \
    "$TASK_SOURCE_BASE/$task_file" -o "$TASK_TEMP_DIR/$task_file"
done
python3 -m py_compile "$TASK_TEMP_DIR/report_library.py" "$TASK_TEMP_DIR/pdf_worker.py" \
  "$TASK_TEMP_DIR/deploy_pdf_library.py" "$TASK_TEMP_DIR/rollback_pdf_library.py" \
  "$TASK_TEMP_DIR/patch_app.py" "$TASK_TEMP_DIR/smoke_pdf_library.py"
if command -v node >/dev/null 2>&1; then
  node --check "$TASK_TEMP_DIR/report_library.js"
fi
python3 "$TASK_TEMP_DIR/deploy_pdf_library.py" "$TASK_TEMP_DIR" "$TASK_BACKUP_DIR"
