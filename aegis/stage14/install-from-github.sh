#!/usr/bin/env bash
# KALIL/SEC Stage14: private Qwen3 reasoning. Existing cluster remains unchanged
# until script validates and explicitly deploys the Core API + UI.
set -euo pipefail
ROOT="${HOME}/kalil-stage14"
mkdir -p "$ROOT/portal"
cd "$ROOT"
SRC=https://raw.githubusercontent.com/khalilahmedd/test_demo/kali-sec-installers/aegis
# Reuse the verified Stage13 planner and V003/V004 additive schemas.
for file in compat.py workflow.py api_planner.py kalil_planner.py V003__findings.sql V004__candidate_plans.sql; do
  curl -fsSL "$SRC/stage13/$file" -o "$file"
done
for file in index.html styles.css sample-knowledge-bundle.json; do
  curl -fsSL "$SRC/stage13/portal/$file" -o "portal/$file"
done
curl -fsSL "$SRC/stage14/ai_reasoner.py" -o ai_reasoner.py
curl -fsSL "$SRC/stage14/app.js" -o portal/app.js
curl -fsSL "$SRC/stage14/deploy-stage14.sh" -o deploy-stage14.sh
chmod +x deploy-stage14.sh
exec ./deploy-stage14.sh
