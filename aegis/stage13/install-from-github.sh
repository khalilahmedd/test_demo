#!/usr/bin/env bash
# Stage13: Python security scenario planner and PostgreSQL integration.
set -euo pipefail
DIR="${HOME}/kalil-stage13"
mkdir -p "$DIR/portal"
cd "$DIR"
BASE=https://raw.githubusercontent.com/khalilahmedd/test_demo/kali-sec-installers/aegis/stage13
for file in compat.py workflow.py api_planner.py kalil_planner.py V003__findings.sql V004__candidate_plans.sql deploy-stage13.sh sample-openapi.json test_planner.py; do
  curl -fsSL "$BASE/$file" -o "$file"
done
for file in index.html styles.css app.js sample-knowledge-bundle.json; do
  curl -fsSL "$BASE/portal/$file" -o "portal/$file"
done
chmod +x deploy-stage13.sh
exec ./deploy-stage13.sh
