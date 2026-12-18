#!/usr/bin/env bash
set -Eeuo pipefail
TASK_PACKAGE_DIR=$(cd -- "$(dirname -- "$0")" && pwd)
export PYTHONPATH="$TASK_PACKAGE_DIR:$TASK_PACKAGE_DIR/integration:$TASK_PACKAGE_DIR/prerequisites/stage17/code_explorer"
export KALIL_SOURCE_RUNNER=false
python3 -m unittest discover -s "$TASK_PACKAGE_DIR/source_intake" -t "$TASK_PACKAGE_DIR" -p 'test_*.py' -q
python3 -m unittest discover -s "$TASK_PACKAGE_DIR/integration" -p 'test_*.py' -q
node "$TASK_PACKAGE_DIR/source_intake/test_source_intake.js"
node "$TASK_PACKAGE_DIR/integration/test_code_explorer.js"
node "$TASK_PACKAGE_DIR/source_intake/test_source_intake_rls.mjs"
python3 "$TASK_PACKAGE_DIR/integration/smoke_source_intake.py"
